from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.services.text2image.base import BaseImageProvider
from app.services.text2image.schemas import ImageOptions, ImageResult

logger = logging.getLogger(__name__)


class ComfyUIImageProvider(BaseImageProvider):
    """ComfyUI text-to-image provider via HTTP API.

    Uses an IO config file to define workflow file and node mappings.
    This allows using different workflows without code changes.

    Example IO config (image_z_image_turbo_io_config.json):
    {
        "name": "image_z_image_turbo",
        "workflow_file": "image_z_image_turbo.json",
        "node_mappings": {
            "prompt_node": "57:27",
            "size_node": "57:13",
            "seed_node": "57:3",
            "output_node": "9"
        }
    }
    """

    name = "comfyui"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        io_config_path: str = "configs/comfyui_workflows/image_z_image_turbo_io_config.json",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.io_config_path = Path(io_config_path)

        if not self.io_config_path.exists():
            raise FileNotFoundError(f"ComfyUI IO config not found: {self.io_config_path}")

        # Load IO configuration
        self.io_config = self._load_io_config()

        # Resolve workflow file path (relative to IO config directory)
        workflow_file = self.io_config.get("workflow_file", "")
        if workflow_file:
            self.workflow_path = self.io_config_path.parent / workflow_file
        else:
            # Fallback: use same name as IO config but with .json extension
            self.workflow_path = self.io_config_path.with_suffix(".json")

        if not self.workflow_path.exists():
            raise FileNotFoundError(f"ComfyUI workflow not found: {self.workflow_path}")

        # Get node mappings from config
        self.node_mappings = self.io_config.get("node_mappings", {})
        if not self.node_mappings:
            raise ValueError("No node_mappings defined in IO config")

        logger.info(
            "[ComfyUI] Initialized: workflow=%s, config=%s",
            self.workflow_path.name,
            self.io_config_path.name,
        )

    def _load_io_config(self) -> dict[str, Any]:
        """Load IO configuration from JSON file."""
        with open(self.io_config_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _load_workflow(self) -> dict[str, Any]:
        """Load workflow JSON from file."""
        with open(self.workflow_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _prepare_workflow(
        self,
        prompt: str,
        width: int,
        height: int,
        seed: int | None,
    ) -> dict[str, Any]:
        """Prepare workflow by injecting parameters into nodes."""
        workflow = self._load_workflow()
        nodes = self.node_mappings

        # Inject prompt into CLIPTextEncode node
        prompt_node = nodes.get("prompt_node")
        if prompt_node and prompt_node in workflow:
            workflow[prompt_node]["inputs"]["text"] = prompt
            logger.debug("[ComfyUI] Set prompt in node %s", prompt_node)

        # Inject size into EmptySD3LatentImage node
        size_node = nodes.get("size_node")
        if size_node and size_node in workflow:
            workflow[size_node]["inputs"]["width"] = width
            workflow[size_node]["inputs"]["height"] = height
            logger.debug("[ComfyUI] Set size %dx%d in node %s", width, height, size_node)

        # Inject seed into KSampler node
        if seed is not None:
            seed_node = nodes.get("seed_node")
            if seed_node and seed_node in workflow:
                workflow[seed_node]["inputs"]["seed"] = seed
                logger.debug("[ComfyUI] Set seed %d in node %s", seed, seed_node)

        return workflow

    async def generate(
        self,
        prompt: str,
        output_path: Path,
        options: ImageOptions | None = None,
    ) -> ImageResult:
        """Generate image using ComfyUI API."""
        opts = options or ImageOptions()
        timeout = opts.timeout
        retries = opts.retries

        # Prepare workflow with injected parameters
        workflow = self._prepare_workflow(
            prompt=prompt,
            width=opts.width,
            height=opts.height,
            seed=opts.seed,
        )

        client_id = str(uuid.uuid4())
        payload = {
            "prompt": workflow,
            "client_id": client_id,
        }

        logger.info(
            "[ComfyUI] Generating image: %dx%d (workflow: %s, timeout=%ds)",
            opts.width,
            opts.height,
            self.io_config.get("name", "unknown"),
            timeout,
        )

        last_error = "unknown"
        for attempt in range(retries):
            try:
                async with httpx.AsyncClient(timeout=float(timeout)) as client:
                    # Submit workflow
                    response = await client.post(
                        f"{self.base_url}/prompt",
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()
                    prompt_id = data.get("prompt_id")

                    if not prompt_id:
                        raise RuntimeError("No prompt_id in ComfyUI response")

                    logger.info("[ComfyUI] Workflow submitted, prompt_id=%s", prompt_id)

                    # Poll for completion
                    image_filename = await self._wait_for_completion(
                        client, prompt_id, opts.timeout
                    )

                    # Download image
                    await self._download_image(client, image_filename, output_path)

                logger.info(
                    "[ComfyUI] Success: saved to %s (%d bytes)",
                    output_path,
                    output_path.stat().st_size,
                )

                return ImageResult(
                    path=output_path,
                    provider=self.name,
                    model=self.io_config.get("name", "comfyui"),
                    prompt=prompt,
                    width=opts.width,
                    height=opts.height,
                    seed=opts.seed,
                    metadata={
                        "prompt_id": prompt_id,
                        "filename": image_filename,
                        "workflow": self.io_config.get("name"),
                    },
                )

            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning(
                    "[ComfyUI] Attempt %d/%d failed: %s",
                    attempt + 1,
                    retries,
                    last_error,
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(f"ComfyUI image generation failed after {retries} retries: {last_error}")

    async def _wait_for_completion(
        self,
        client: httpx.AsyncClient,
        prompt_id: str,
        timeout: int,
    ) -> str:
        """Poll ComfyUI history until prompt completes."""
        start_time = asyncio.get_event_loop().time()
        poll_interval = 1.0

        output_node = self.node_mappings.get("output_node")
        if not output_node:
            raise ValueError("No output_node defined in node_mappings")

        while True:
            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > timeout:
                raise TimeoutError(f"ComfyUI generation timed out after {timeout}s")

            response = await client.get(f"{self.base_url}/history/{prompt_id}")
            response.raise_for_status()
            history = response.json()

            if prompt_id in history:
                prompt_data = history[prompt_id]
                status = prompt_data.get("status", {})

                if status.get("status_str") == "success":
                    # Extract output filename
                    outputs = prompt_data.get("outputs", {})

                    if output_node in outputs:
                        images = outputs[output_node].get("images", [])
                        if images:
                            return images[0].get("filename")

                    raise RuntimeError("No output images found in ComfyUI response")

                elif status.get("status_str") == "error":
                    errors = status.get("messages", [])
                    error_msg = errors[0] if errors else "Unknown error"
                    raise RuntimeError(f"ComfyUI execution failed: {error_msg}")

            await asyncio.sleep(poll_interval)

    async def _download_image(
        self,
        client: httpx.AsyncClient,
        filename: str,
        output_path: Path,
    ) -> None:
        """Download generated image from ComfyUI."""
        output_path.parent.mkdir(parents=True, exist_ok=True)

        response = await client.get(
            f"{self.base_url}/view",
            params={"filename": filename, "type": "output"},
        )
        response.raise_for_status()

        output_path.write_bytes(response.content)

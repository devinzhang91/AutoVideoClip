from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx

from app.services.text2image.base import BaseImageProvider
from app.services.text2image.schemas import ImageOptions, ImageResult

logger = logging.getLogger(__name__)


class GRSImageProvider(BaseImageProvider):
    """GRS AI text-to-image provider via HTTP API.

    Uses polling (webHook="-1") to get task id, then polls /v1/draw/result
    every 5 seconds until status == "succeeded" or timeout (120s).

    Supports reference image via urls field (URL or Base64 data URL).
    """

    name = "grsai"

    def __init__(
        self,
        base_url: str = "https://grsai.dakka.com.cn",
        api_key: str = "",
        model: str = "nano-banana-fast",
        image_size: str = "1K",
        poll_interval: int = 5,
        poll_timeout: int = 120,
    ) -> None:
        if not api_key:
            raise ValueError("GRS API key is required")
        if poll_timeout <= 0:
            raise ValueError(f"poll_timeout must be positive, got {poll_timeout}")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.image_size = image_size
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        logger.info(
            "[GRS] Initialized: base_url=%s model=%s image_size=%s",
            self.base_url, self.model, self.image_size,
        )

    def _build_payload(
        self,
        prompt: str,
        aspect_ratio: str,
        reference_b64: str | None,
    ) -> dict[str, Any]:
        """Build request body for /v1/draw/nano-banana."""
        urls: list[str] = []
        if reference_b64:
            urls.append(f"data:image/png;base64,{reference_b64}")

        return {
            "model": self.model,
            "prompt": prompt,
            "aspectRatio": aspect_ratio,
            "imageSize": self.image_size,
            "urls": urls or None,
            "webHook": "-1",
            "shutProgress": True,
        }

    async def generate(
        self,
        prompt: str,
        output_path: Path,
        options: ImageOptions | None = None,
    ) -> ImageResult:
        """Generate image using GRS AI API with polling."""
        opts = options or ImageOptions()
        retries = opts.retries

        # Extract GRS-specific params from extra_params
        extra = opts.extra_params
        aspect_ratio = extra.get("aspect_ratio", "16:9")
        reference_b64 = extra.get("reference_b64", "")

        payload = self._build_payload(prompt, aspect_ratio, reference_b64)

        logger.info(
            "[GRS] Generating: aspect_ratio=%s image_size=%s has_ref=%s (timeout=%ds)",
            aspect_ratio, self.image_size, bool(reference_b64), self.poll_timeout,
        )

        last_error = "unknown"
        for attempt in range(retries):
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    task_id = await self._submit(client, payload)
                    image_url = await self._poll_result(client, task_id)
                await self._download_image(image_url, output_path)

                logger.info(
                    "[GRS] Success: %s (%d bytes)",
                    output_path, output_path.stat().st_size,
                )
                return ImageResult(
                    path=output_path,
                    provider=self.name,
                    model=self.model,
                    prompt=prompt,
                    width=opts.width,
                    height=opts.height,
                    metadata={"task_id": task_id, "image_url": image_url},
                )
            except httpx.HTTPStatusError as exc:
                if 400 <= exc.response.status_code < 500:
                    raise  # don't retry 4xx
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning(
                    "[GRS] Attempt %d/%d failed: %s",
                    attempt + 1, retries, last_error,
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(f"GRS image generation failed after {retries} retries: {last_error}")

    async def _submit(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> str:
        """POST /v1/draw/nano-banana, return task id."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        resp = await client.post(
            f"{self.base_url}/v1/draw/nano-banana",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

        task_id = data.get("id") or data.get("data", {}).get("id")
        if not task_id:
            raise RuntimeError(f"No task id in GRS response: {data}")
        logger.info("[GRS] Task submitted: id=%s", task_id)
        return str(task_id)

    async def _poll_result(self, client: httpx.AsyncClient, task_id: str) -> str:
        """Poll /v1/draw/result every 5s until succeeded or failed."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        start_time = asyncio.get_running_loop().time()

        while True:
            elapsed = asyncio.get_running_loop().time() - start_time
            if elapsed > self.poll_timeout:
                raise TimeoutError(f"GRS polling timed out after {self.poll_timeout}s (id={task_id})")

            resp = await client.post(
                f"{self.base_url}/v1/draw/result",
                headers=headers,
                json={"id": task_id},
            )
            resp.raise_for_status()
            data = resp.json()

            # Support both direct response and wrapped {code, data} format
            result = data.get("data", data)
            status = result.get("status", "")
            progress = result.get("progress", 0)

            if status == "succeeded":
                results = result.get("results", [])
                if not results:
                    raise RuntimeError(f"GRS succeeded but no results: {result}")
                image_url = results[0].get("url", "")
                if not image_url:
                    raise RuntimeError(f"GRS succeeded but no url in results: {result}")
                return image_url

            if status == "failed":
                failure_reason = result.get("failure_reason", "")
                error_msg = result.get("error", "")
                raise RuntimeError(
                    f"GRS task failed (id={task_id}): reason={failure_reason} error={error_msg}"
                )

            logger.debug("[GRS] Unknown status %r for id=%s, continuing poll", status, task_id)
            await asyncio.sleep(self.poll_interval)

    async def _download_image(self, url: str, output_path: Path) -> None:
        """Download generated image from URL to output_path."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            output_path.write_bytes(resp.content)

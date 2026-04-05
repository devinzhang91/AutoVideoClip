from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx

from app.services.text2video.base import BaseVideoProvider
from app.services.text2video.schemas import VideoOptions, VideoResult, VideoStatus

logger = logging.getLogger(__name__)


class VolcanoVideoProvider(BaseVideoProvider):
    """Volcano Engine (ByteDance) text-to-video provider.

    Supports doubao-seedance models.
    """

    name = "volcano"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://ark.cn-beijing.volces.com/api/v3",
        model: str = "doubao-seedance-1-5-pro-251215",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model

        if not self.api_key:
            logger.warning("[Text2Video] Volcano API key is empty!")

    def _get_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def submit(
        self,
        prompt: str,
        options: VideoOptions | None = None,
    ) -> VideoResult:
        """Submit video generation task."""
        opts = options or VideoOptions()

        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
        }

        # Add optional parameters based on Volcano API spec
        if opts.negative_prompt:
            payload["negative_prompt"] = opts.negative_prompt
        if opts.seed is not None:
            payload["seed"] = opts.seed
        if opts.width and opts.height:
            payload["size"] = f"{opts.width}x{opts.height}"
        if opts.duration:
            payload["duration"] = opts.duration

        # Image-to-video if image provided
        if opts.image_url:
            payload["image_url"] = opts.image_url
        elif opts.image_path:
            # Convert local image to base64 or URL
            image_data = opts.image_path.read_bytes()
            import base64

            base64_image = base64.b64encode(image_data).decode("utf-8")
            payload["image_base64"] = base64_image

        # Merge extra params
        if opts.extra_params:
            payload.update(opts.extra_params)

        logger.info(
            "[Text2Video] Volcano submit: model=%s prompt=%s...",
            self.model,
            prompt[:50],
        )

        timeout_config = httpx.Timeout(
            connect=10.0,
            read=float(opts.timeout),
            write=30.0,
            pool=5.0,
        )

        async with httpx.AsyncClient(timeout=timeout_config) as client:
            response = await client.post(
                f"{self.base_url}/contents/generations/tasks",
                headers=self._get_headers(),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        # Extract task ID
        task_id = self._extract_task_id(data)

        logger.info("[Text2Video] Volcano task submitted: %s", task_id)

        return VideoResult(
            task_id=task_id,
            prompt=prompt,
            provider=self.name,
            model=self.model,
            status="pending",
            metadata={
                "submit_response": data,
            },
        )

    def _extract_task_id(self, data: dict[str, Any]) -> str:
        """Extract task ID from submission response."""
        # Try different possible response formats
        if "id" in data:
            return str(data["id"])
        if "task_id" in data:
            return str(data["task_id"])
        if "data" in data and isinstance(data["data"], dict):
            return str(data["data"].get("id", data["data"].get("task_id", "")))
        raise ValueError(f"Cannot extract task ID from response: {data.keys()}")

    async def get_status(self, task_id: str) -> VideoStatus:
        """Check task status."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                f"{self.base_url}/contents/generations/tasks/{task_id}",
                headers=self._get_headers(),
            )
            response.raise_for_status()
            data = response.json()

        return self._parse_status(task_id, data)

    def _parse_status(self, task_id: str, data: dict[str, Any]) -> VideoStatus:
        """Parse status response into VideoStatus."""
        # Handle different response formats
        status_str = "pending"
        progress = 0.0
        video_url = None
        error_message = None

        # Try to extract from common response formats
        if "status" in data:
            raw_status = data["status"].lower()
            if raw_status in ("pending", "queued"):
                status_str = "pending"
            elif raw_status in ("processing", "running", "in_progress"):
                status_str = "processing"
            elif raw_status in ("completed", "done", "success"):
                status_str = "completed"
            elif raw_status in ("failed", "error"):
                status_str = "failed"

        if "progress" in data:
            progress = float(data["progress"])

        if "video_url" in data:
            video_url = data["video_url"]
        elif "output" in data and isinstance(data["output"], dict):
            video_url = data["output"].get("video_url")
        elif "data" in data and isinstance(data["data"], dict):
            video_url = data["data"].get("video_url")

        if "error" in data:
            error_message = str(data["error"])
        elif "error_message" in data:
            error_message = data["error_message"]

        return VideoStatus(
            task_id=task_id,
            status=status_str,
            progress=progress,
            video_url=video_url,
            error_message=error_message,
            metadata={"raw_response": data},
        )

    async def download(self, task_id: str, output_path: Path) -> Path:
        """Download the generated video."""
        # Get status first to get video URL
        status = await self.get_status(task_id)

        if status.status != "completed":
            raise RuntimeError(f"Video not ready for download. Status: {status.status}")

        if not status.video_url:
            raise RuntimeError("No video URL available in status response")

        logger.info("[Text2Video] Downloading video from %s", status.video_url)

        # Download video
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.get(status.video_url)
            response.raise_for_status()

        # Save to file
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(response.content)

        logger.info("[Text2Video] Video downloaded: %s (%d bytes)", output_path, len(response.content))

        return output_path

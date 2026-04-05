"""Video generation for clapperboard scenes."""

from __future__ import annotations

import asyncio
import base64
import logging
import math
from pathlib import Path
from typing import Any

import httpx

from app.core.model_config import ModelConfig
from app.services.clapperboard.constants import (
    MAX_VIDEO_DURATION_SEC,
    MIN_VIDEO_DURATION_SEC,
)
from app.services.clapperboard.ffmpeg_helper import FFmpegHelper

logger = logging.getLogger(__name__)


class VideoGenerator:
    """Generate videos for clapperboard scenes."""

    def __init__(self, model_config: ModelConfig) -> None:
        self.model_config = model_config

    def _get_credentials(self) -> tuple[str, str]:
        """Get API credentials from config."""
        cfg = self.model_config.get_video_config()
        api_key = str(cfg.get("api_key", "")).strip()
        base_url = str(cfg.get("base_url", "https://ark.cn-beijing.volces.com/api/v3")).rstrip("/")
        return api_key, base_url

    def _resolve_model(self, config: dict[str, Any]) -> str:
        """Resolve video model from config."""
        model = str(config.get("video_model", "")).strip()
        if model:
            return model
        vid_cfg = self.model_config.get_video_config()
        model = str(vid_cfg.get("model") or "").strip()
        if model:
            return model
        return "doubao-seedance-1-5-pro-251215"

    @staticmethod
    def duration_to_seconds(duration_sec: float) -> int:
        """Convert duration to valid video seconds."""
        return max(
            MIN_VIDEO_DURATION_SEC,
            min(MAX_VIDEO_DURATION_SEC, int(math.ceil(max(0.2, duration_sec)))),
        )

    @staticmethod
    def build_clip_plan(total_duration_sec: float) -> list[dict[str, Any]]:
        """Build video clip plan for long durations."""
        rounded_total = max(MIN_VIDEO_DURATION_SEC, int(math.ceil(max(0.2, total_duration_sec))))
        if rounded_total <= MAX_VIDEO_DURATION_SEC:
            return [{"mode": "sequential", "duration": rounded_total}]

        plan: list[dict[str, Any]] = []
        remaining = rounded_total
        while remaining > MAX_VIDEO_DURATION_SEC:
            plan.append({"mode": "dynamic", "duration": 5})
            remaining -= 5

        if remaining < 7 and plan:
            plan.pop()
            remaining += 5

        plan.append({"mode": "sequential", "duration": max(MIN_VIDEO_DURATION_SEC, remaining)})
        return plan

    async def generate(
        self,
        prompt: str,
        model: str,
        duration_sec: float,
        image_path: Path,
        output_path: Path,
    ) -> dict[str, Any]:
        """Generate a single scene video from image."""
        api_key, base_url = self._get_credentials()
        if not api_key:
            return {"success": False, "error": "missing volcengine api_key"}
        if not model:
            return {"success": False, "error": "missing video model"}
        if not image_path.exists() or image_path.stat().st_size <= 0:
            return {"success": False, "error": "image input missing"}

        # Encode image
        try:
            image_data = image_path.read_bytes()
            image_data_url = f"data:image/png;base64,{base64.b64encode(image_data).decode('utf-8')}"
        except Exception as exc:
            return {"success": False, "error": f"image encode failed: {exc}"}

        duration = self.duration_to_seconds(duration_sec)
        full_prompt = f"{prompt} --duration {duration} --resolution 720p --ratio 9:16 --watermark false --generate_audio false"

        payload = {
            "model": model,
            "content": [
                {"type": "text", "text": full_prompt},
                {"type": "image_url", "image_url": {"url": image_data_url}, "role": "first_frame"},
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            logger.info("[Clapperboard] video generation request: model=%s duration=%ss", model, duration)
            timeout = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                create_resp = await client.post(
                    f"{base_url}/contents/generations/tasks", headers=headers, json=payload
                )
                if create_resp.status_code >= 400:
                    logger.warning(
                        "[Clapperboard] video generation bad response: status=%s body=%s",
                        create_resp.status_code,
                        create_resp.text[:800],
                    )
                create_resp.raise_for_status()
                create_data = create_resp.json()

                task_id = create_data.get("id") or (create_data.get("data") or {}).get("id")
                if not task_id:
                    return {"success": False, "error": f"video task id missing: {create_data}"}

                logger.info("[Clapperboard] video generation task created: task_id=%s model=%s", task_id, model)

                # Poll for completion
                elapsed = 0
                while elapsed < 300:
                    await asyncio.sleep(3)
                    elapsed += 3

                    query_resp = await client.get(
                        f"{base_url}/contents/generations/tasks/{task_id}", headers=headers
                    )
                    query_resp.raise_for_status()
                    query_data = query_resp.json()

                    task_data = query_data.get("data", query_data)
                    status = task_data.get("status") or query_data.get("status")

                    if status == "succeeded":
                        status = "completed"
                    if status == "failed":
                        error = task_data.get("error") or query_data.get("error") or "unknown"
                        return {"success": False, "error": f"video task failed: {error}"}
                    if status != "completed":
                        continue

                    # Extract video URL
                    video_url = self._extract_video_url(task_data, query_data)
                    if not video_url:
                        return {"success": False, "error": f"video url missing: {query_data}"}

                    ok = await self._download(video_url, output_path)
                    if not ok:
                        return {"success": False, "error": "download video failed"}

                    logger.info(
                        "[Clapperboard] video generation done: task_id=%s model=%s path=%s",
                        task_id, model, output_path
                    )
                    return {"success": True, "video_path": str(output_path), "remote_url": video_url, "task_id": task_id}

            logger.warning("[Clapperboard] video generation timeout: model=%s", model)
            return {"success": False, "error": "video generation timeout"}

        except Exception as exc:
            logger.warning("[Clapperboard] video generation failed: model=%s error=%s", model, exc)
            return {"success": False, "error": str(exc)}

    def _extract_video_url(self, task_data: dict, query_data: dict) -> str:
        """Extract video URL from task data."""
        content = task_data.get("content") or query_data.get("content") or {}
        video_url = content.get("video_url") if isinstance(content, dict) else ""

        if not video_url:
            results = task_data.get("results", []) or query_data.get("results", [])
            if results:
                video_url = (results[0] or {}).get("url", "")

        if not video_url:
            video_url = task_data.get("output_resource_url") or query_data.get("output_resource_url") or ""

        if not video_url:
            output = task_data.get("output") or query_data.get("output") or ""
            if isinstance(output, str):
                video_url = output
            elif isinstance(output, dict):
                video_url = output.get("url") or output.get("resource_url") or ""

        return video_url

    async def _download(self, url: str, target_path: Path) -> bool:
        """Download file from URL."""
        if not url:
            return False
        try:
            timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_bytes(resp.content)
            return True
        except Exception as exc:
            logger.warning("[Clapperboard] download failed: %s", exc)
            return False

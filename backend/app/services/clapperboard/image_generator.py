"""Image generation for clapperboard scenes."""

from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
from typing import Any

import httpx

from app.services.clapperboard.constants import (
    MAX_IMAGE_GENERATION_CONCURRENCY,
    MAX_IMAGE_GENERATION_RETRIES,
)
from app.core.model_config import ModelConfig
from app.services.text2image.service import Text2ImageService
from app.services.text2image.schemas import ImageOptions

logger = logging.getLogger(__name__)


class ImageGenerator:
    """Generate images for clapperboard scenes.

    Uses unified Text2ImageService which supports both Volcano (cloud) and ComfyUI (local).
    Provider selection is based on configs/model_state.json image_provider setting.
    """

    def __init__(self, model_config: ModelConfig) -> None:
        self.model_config = model_config
        self._text2image_service = Text2ImageService(model_config)

    def _resolve_model(self, config: dict[str, Any]) -> str:
        """Resolve image model from config."""
        model = str(config.get("image_model", "")).strip()
        if model:
            return model
        img_cfg = self.model_config.get_image_config()
        model = str(img_cfg.get("model") or "").strip()
        if model:
            return model
        # Return provider-specific default
        provider = img_cfg.get("provider", "volcano")
        if provider == "comfyui":
            return "comfyui_workflow"
        return "doubao-seedream-4-5-251128"

    def _resolve_size(self, config: dict[str, Any]) -> str:
        """Resolve image size string.

        Priority:
        1. config["image_size"] from API request
        2. IMAGE_SIZE from .env (via model_config)
        3. Default "2K" (1536x2730)
        """
        # Check API config first
        api_size = config.get("image_size")
        if api_size:
            image_size = str(api_size).strip().lower()
        else:
            # Fall back to model_config (from .env)
            img_cfg = self.model_config.get_image_config()
            image_size = img_cfg.get("image_size", "2K").strip().lower()

        if image_size == "2k":
            return "1536x2730"
        if "x" in image_size:
            return image_size
        return "1536x2730"  # Default to 2K

    async def generate(
        self, prompt: str, model: str, size: str, output_path: Path, task_info: str = ""
    ) -> dict[str, Any]:
        """Generate a single scene image using unified Text2ImageService."""
        try:
            # Parse size string to width x height
            if size == "1080x1920":
                width, height = 1080, 1920
            elif size == "1536x2730":
                width, height = 1536, 2730
                width, height = 1080, 1920
            elif "x" in size.lower():
                parts = size.lower().split("x")
                width, height = int(parts[0]), int(parts[1])
            else:
                width, height = 1080, 1920

            options = ImageOptions(
                width=width,
                height=height,
                seed=None,  # Random seed
            )

            logger.info("[Clapperboard] image generation request: size=%dx%d path=%s", width, height, output_path)

            result = await self._text2image_service.generate(
                prompt=prompt,
                output_path=output_path,
                options=options,
                task_info=task_info or f"clapperboard_{output_path.stem}",
            )

            logger.info("[Clapperboard] image generation done: path=%s", output_path)
            return {"success": True, "image_path": str(result.path)}

        except Exception as exc:
            logger.warning("[Clapperboard] image generation failed: error=%s", exc)
            return {"success": False, "error": str(exc)}

    async def translate(
        self,
        image_path: Path,
        segment_text: str,
        model: str,
        size: str,
        output_path: Path,
        prompts_config: dict[str, Any],
    ) -> dict[str, Any]:
        """Translate image using image-to-image generation.

        Note: Image-to-image translation is only supported by Volcano provider.
        If using ComfyUI, this will return an error (consider using generate instead).
        """
        # Check if we're using Volcano provider
        image_config = self.model_config.get_image_config()
        provider = image_config.get("provider", "volcano")

        if provider != "volcano":
            logger.warning(
                "[Clapperboard] Image translation not supported for provider '%s'. "
                "Only Volcano supports image-to-image generation.",
                provider,
            )
            return {
                "success": False,
                "error": f"image-to-image translation not supported for provider: {provider}",
            }

        # Get Volcano credentials
        api_key = str(image_config.get("api_key", "")).strip()
        base_url = str(
            image_config.get("base_url", "https://ark.cn-beijing.volces.com/api/v3")
        ).rstrip("/")

        if not api_key:
            return {"success": False, "error": "missing volcengine api_key"}
        if not model:
            return {"success": False, "error": "missing image model"}
        if not image_path.exists() or image_path.stat().st_size <= 0:
            return {"success": False, "error": "image input missing"}

        # Build translation prompt
        translator_template = prompts_config.get("image_translator", {}).get("template", "")
        translation_prompt = translator_template.format(segment_text=segment_text)

        # Encode image as base64
        try:
            image_data = image_path.read_bytes()
            image_data_url = f"data:image/png;base64,{base64.b64encode(image_data).decode('utf-8')}"
        except Exception as exc:
            return {"success": False, "error": f"image encode failed: {exc}"}

        payload = {
            "model": model,
            "prompt": translation_prompt,
            "size": size,
            "image": image_data_url,
            "watermark": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            logger.info("[Clapperboard] image translation request: model=%s size=%s", model, size)
            timeout = httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{base_url}/images/generations", headers=headers, json=payload
                )
                resp.raise_for_status()
                data = resp.json()

            image_url = ((data.get("data") or [{}])[0] or {}).get("url", "")
            if not image_url:
                return {"success": False, "error": f"image url missing: {data}"}

            ok = await self._download(image_url, output_path)
            if not ok:
                return {"success": False, "error": "download translated image failed"}

            logger.info("[Clapperboard] image translation done: model=%s path=%s", model, output_path)
            return {"success": True, "image_path": str(output_path), "remote_url": image_url}
        except Exception as exc:
            logger.warning("[Clapperboard] image translation failed: model=%s error=%s", model, exc)
            return {"success": False, "error": str(exc)}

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

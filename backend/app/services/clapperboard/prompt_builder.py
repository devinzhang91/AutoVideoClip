"""Prompt builder for clapperboard image/video generation."""

from __future__ import annotations

import logging
from typing import Any

from app.config import load_prompt_template

logger = logging.getLogger(__name__)


class PromptBuilder:
    """Build prompts for scene image and video generation."""

    def __init__(self, prompts_config: dict[str, Any] | None = None) -> None:
        self.prompts = prompts_config or load_prompt_template("clapperboard_prompts.json")

    def _get_prompt(self, *keys: str, default: Any = "") -> Any:
        """Get nested prompt value."""
        node: Any = self.prompts
        for key in keys:
            if not isinstance(node, dict):
                return default
            node = node.get(key)
        return node if node is not None else default

    def resolve_style_description(self, style: str) -> str:
        """Resolve style name to description."""
        prompt_styles = self._get_prompt("prompt_generator", "styles", default={})
        style_alias = {
            "8-bit风格化": "8bit像素",
            "8-bit像素": "8bit像素",
            "8bit": "8bit像素",
            "8-bit": "8bit像素",
        }
        key = style_alias.get(style, style)
        return str(
            prompt_styles.get(key)
            or prompt_styles.get("8bit像素")
            or prompt_styles.get("扁平矢量")
            or "flat design illustration"
        )

    def build_image_prompts(self, scenes: list[dict[str, Any]], style: str) -> list[dict[str, Any]]:
        """Build image prompts for scenes."""
        return [
            {
                "scene_id": scene.get("scene_id"),
                "status": "completed",
                "source_text": scene.get("text", ""),
                "image_prompt": f"cinematic storyboard frame, {style}, clear subject, vertical 9:16, no text, scene: {scene.get('text', '')}",
            }
            for scene in scenes
        ]

    def build_video_prompts(self, image_prompts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Build video prompts from image prompts."""
        out: list[dict[str, Any]] = []
        for item in image_prompts:
            scene_id = item.get("scene_id")
            image_prompt = str(item.get("image_prompt", "")).strip()
            if not image_prompt:
                continue
            out.append({
                "scene_id": scene_id,
                "status": "completed",
                "source_image_prompt": image_prompt,
                "video_prompt": (
                    "Animate this storyboard shot into a cinematic short clip. Keep composition and subject consistent. "
                    "Smooth camera motion, natural lighting, vertical 9:16. Base scene: {image_prompt}"
                ),
            })
        return out

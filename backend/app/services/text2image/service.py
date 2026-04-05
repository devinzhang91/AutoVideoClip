from __future__ import annotations

import logging
from pathlib import Path

from app.core.model_config import ModelConfig
from app.services.text2image.base import BaseImageProvider
from app.services.text2image.schemas import ImageOptions, ImageResult

logger = logging.getLogger(__name__)


class Text2ImageService:
    """Unified text-to-image service supporting multiple providers.

    Automatically selects provider based on ModelConfig.
    Supports: volcano
    """

    def __init__(self, model_config: ModelConfig | None = None) -> None:
        """Initialize Text2ImageService.

        Args:
            model_config: ModelConfig instance. If None, creates default.
        """
        self._model_config = model_config or ModelConfig()
        self._provider: BaseImageProvider | None = None

    def _get_provider(self) -> BaseImageProvider:
        """Get or initialize the image generation provider."""
        if self._provider is not None:
            return self._provider

        config = self._model_config.get_image_config()
        provider_name = "volcano"  # Currently only volcano is supported

        if provider_name == "volcano":
            from app.services.text2image.volcano_provider import VolcanoImageProvider

            self._provider = VolcanoImageProvider(
                api_key=config.get("api_key", ""),
                base_url=config.get("base_url", "https://ark.cn-beijing.volces.com/api/v3"),
                model=config.get("model", "doubao-seedream-4-5-251128"),
            )
        else:
            raise ValueError(f"Unknown image provider: {provider_name}")

        logger.info("[Text2Image] Initialized provider: %s", provider_name)
        return self._provider

    async def generate(
        self,
        prompt: str,
        output_path: Path | str,
        options: ImageOptions | None = None,
    ) -> ImageResult:
        """Generate an image from text prompt.

        Args:
            prompt: Text description of the desired image
            output_path: Path to save the generated image
            options: Optional generation options

        Returns:
            ImageResult containing the path and metadata
        """
        if isinstance(output_path, str):
            output_path = Path(output_path)

        provider = self._get_provider()
        return await provider.generate(prompt, output_path, options)

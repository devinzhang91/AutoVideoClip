from __future__ import annotations

import logging
from pathlib import Path

from app.core.concurrency_control import ModelType, get_concurrency_controller
from app.core.model_config import ModelConfig
from app.services.text2image.base import BaseImageProvider
from app.services.text2image.schemas import ImageOptions, ImageResult

logger = logging.getLogger(__name__)


class Text2ImageService:
    """Unified text-to-image service supporting multiple providers.

    Automatically selects provider based on ModelConfig.
    Supports: volcano, comfyui

    For local providers (comfyui), requests are serialized through
    concurrency control to prevent timeout due to resource contention.
    """

    def __init__(self, model_config: ModelConfig | None = None) -> None:
        """Initialize Text2ImageService.

        Args:
            model_config: ModelConfig instance. If None, creates default.
        """
        self._model_config = model_config or ModelConfig()
        self._provider: BaseImageProvider | None = None
        # Initialize concurrency controller
        concurrency_config = self._model_config.get_concurrency_config()
        self._concurrency_controller = get_concurrency_controller(
            cross_type_sequential=concurrency_config.get("cross_type_sequential", False)
        )

    def _get_provider(self) -> BaseImageProvider:
        """Get or initialize the image generation provider."""
        if self._provider is not None:
            return self._provider

        config = self._model_config.get_image_config()
        provider_name = config.get("provider", "volcano")

        if provider_name == "comfyui":
            from app.services.text2image.comfyui_provider import ComfyUIImageProvider

            self._provider = ComfyUIImageProvider(
                base_url=config.get("base_url", "http://127.0.0.1:8000"),
                io_config_path=config.get("io_config_path", "configs/comfyui_workflows/image_z_image_turbo_io_config.json"),
            )
        elif provider_name == "volcano":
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
        task_info: str = "",
    ) -> ImageResult:
        """Generate an image from text prompt.

        Args:
            prompt: Text description of the desired image
            output_path: Path to save the generated image
            options: Optional generation options
            task_info: Task info for logging

        Returns:
            ImageResult containing the path and metadata
        """
        if isinstance(output_path, str):
            output_path = Path(output_path)

        provider = self._get_provider()
        config = self._model_config.get_image_config()
        provider_name = config.get("provider", "volcano")

        # Use concurrency control for local models
        async with await self._concurrency_controller.acquire(
            ModelType.IMAGE,
            provider_name,
            task_info=task_info or f"generate_{output_path.name}",
        ):
            return await provider.generate(prompt, output_path, options)

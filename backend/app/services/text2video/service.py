from __future__ import annotations

import logging
from pathlib import Path

from app.core.model_config import ModelConfig
from app.services.text2video.base import BaseVideoProvider
from app.services.text2video.schemas import VideoOptions, VideoResult, VideoStatus

logger = logging.getLogger(__name__)


class Text2VideoService:
    """Unified text-to-video service supporting multiple providers.

    Automatically selects provider based on ModelConfig.
    Supports: volcano
    """

    def __init__(self, model_config: ModelConfig | None = None) -> None:
        """Initialize Text2VideoService.

        Args:
            model_config: ModelConfig instance. If None, creates default.
        """
        self._model_config = model_config or ModelConfig()
        self._provider: BaseVideoProvider | None = None

    def _get_provider(self) -> BaseVideoProvider:
        """Get or initialize the video generation provider."""
        if self._provider is not None:
            return self._provider

        config = self._model_config.get_video_config()
        provider_name = "volcano"  # Currently only volcano is supported

        if provider_name == "volcano":
            from app.services.text2video.volcano_provider import VolcanoVideoProvider

            self._provider = VolcanoVideoProvider(
                api_key=config.get("api_key", ""),
                base_url=config.get("base_url", "https://ark.cn-beijing.volces.com/api/v3"),
                model=config.get("model", "doubao-seedance-1-5-pro-251215"),
            )
        else:
            raise ValueError(f"Unknown video provider: {provider_name}")

        logger.info("[Text2Video] Initialized provider: %s", provider_name)
        return self._provider

    async def submit(
        self,
        prompt: str,
        options: VideoOptions | None = None,
    ) -> VideoResult:
        """Submit a video generation task.

        Args:
            prompt: Text description of the desired video
            options: Optional generation options

        Returns:
            VideoResult containing the task ID for status tracking
        """
        provider = self._get_provider()
        return await provider.submit(prompt, options)

    async def get_status(self, task_id: str) -> VideoStatus:
        """Check the status of a video generation task.

        Args:
            task_id: The task ID returned by submit()

        Returns:
            VideoStatus containing current status
        """
        provider = self._get_provider()
        return await provider.get_status(task_id)

    async def download(self, task_id: str, output_path: Path | str) -> Path:
        """Download the generated video.

        Args:
            task_id: The task ID
            output_path: Path to save the video

        Returns:
            Path to the downloaded video
        """
        if isinstance(output_path, str):
            output_path = Path(output_path)

        provider = self._get_provider()
        return await provider.download(task_id, output_path)

    async def generate(
        self,
        prompt: str,
        output_path: Path | str,
        options: VideoOptions | None = None,
        poll_interval: int = 10,
        max_wait_time: int = 600,
    ) -> VideoResult:
        """Generate a video and wait for completion (blocking).

        Args:
            prompt: Text description of the desired video
            output_path: Path to save the generated video
            options: Optional generation options
            poll_interval: Seconds between status checks
            max_wait_time: Maximum seconds to wait

        Returns:
            VideoResult with the completed video path
        """
        if isinstance(output_path, str):
            output_path = Path(output_path)

        provider = self._get_provider()
        return await provider.generate(
            prompt,
            output_path,
            options,
            poll_interval=poll_interval,
            max_wait_time=max_wait_time,
        )

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.services.text2video.schemas import VideoOptions, VideoResult, VideoStatus


class BaseVideoProvider(ABC):
    """Base class for text-to-video providers."""

    name: str = "base"

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
    async def get_status(
        self,
        task_id: str,
    ) -> VideoStatus:
        """Check the status of a video generation task.

        Args:
            task_id: The task ID returned by submit()

        Returns:
            VideoStatus containing current status and result if completed
        """
        raise NotImplementedError

    @abstractmethod
    async def download(
        self,
        task_id: str,
        output_path: Path,
    ) -> Path:
        """Download the generated video.

        Args:
            task_id: The task ID
            output_path: Path to save the video

        Returns:
            Path to the downloaded video
        """
        raise NotImplementedError

    async def generate(
        self,
        prompt: str,
        output_path: Path,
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
        import asyncio

        # Submit task
        result = await self.submit(prompt, options)

        # Poll for completion
        elapsed = 0
        while elapsed < max_wait_time:
            status = await self.get_status(result.task_id)

            if status.status == "completed":
                # Download video
                await self.download(result.task_id, output_path)
                result.path = output_path
                result.metadata["final_status"] = status
                return result

            elif status.status == "failed":
                raise RuntimeError(f"Video generation failed: {status.error_message}")

            await asyncio.sleep(poll_interval)
            elapsed += poll_interval

        raise TimeoutError(f"Video generation timed out after {max_wait_time}s")

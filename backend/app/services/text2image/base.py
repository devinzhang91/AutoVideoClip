from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.services.text2image.schemas import ImageOptions, ImageResult


class BaseImageProvider(ABC):
    """Base class for text-to-image providers."""

    name: str = "base"

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        output_path: Path,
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
        raise NotImplementedError

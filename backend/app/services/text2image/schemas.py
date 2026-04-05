from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ImageOptions:
    """Options for image generation."""

    width: int = 1024
    height: int = 1024
    num_inference_steps: int = 20
    guidance_scale: float = 7.5
    negative_prompt: str = ""
    seed: int | None = None
    timeout: int = 120
    retries: int = 3
    extra_params: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImageResult:
    """Result from image generation."""

    path: Path
    provider: str
    model: str
    prompt: str
    width: int
    height: int
    seed: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

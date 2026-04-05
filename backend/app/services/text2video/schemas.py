from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class VideoOptions:
    """Options for video generation."""

    width: int = 1024
    height: int = 576  # 16:9 aspect ratio
    duration: int = 5  # seconds
    fps: int = 24
    negative_prompt: str = ""
    seed: int | None = None
    # For image-to-video
    image_url: str | None = None
    image_path: Path | None = None
    # Generation parameters
    guidance_scale: float = 7.5
    num_inference_steps: int = 20
    # API options
    timeout: int = 60  # For initial request
    poll_interval: int = 10
    max_wait_time: int = 600
    extra_params: dict[str, Any] = field(default_factory=dict)


@dataclass
class VideoResult:
    """Result from video generation submission."""

    task_id: str
    prompt: str
    provider: str
    model: str
    path: Path | None = None  # Filled after download
    status: str = "pending"  # pending, processing, completed, failed
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class VideoStatus:
    """Status of a video generation task."""

    task_id: str
    status: str  # pending, processing, completed, failed
    progress: float = 0.0  # 0.0 - 1.0
    video_url: str | None = None  # URL when completed
    error_message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

"""Remotion-related models."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Composition:
    """Remotion composition settings."""

    width: int = 1920
    height: int = 1080
    fps: int = 30
    duration_in_frames: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "duration_in_frames": self.duration_in_frames,
        }


@dataclass
class VideoTrack:
    """Video track for Remotion."""

    id: str
    type: str  # "video" | "image"
    src: str
    start_frame: int
    duration_frames: int
    chapter_index: int = 0
    video_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "src": self.src,
            "start_frame": self.start_frame,
            "duration_frames": self.duration_frames,
            "chapter_index": self.chapter_index,
            "video_index": self.video_index,
        }


@dataclass
class PipTrack:
    """Picture-in-picture track for Remotion."""

    id: str
    type: str  # "image_pip" | "video_pip"
    src: str
    start_frame: int
    duration_frames: int
    scene_id: str
    pip_mode: str = "pip"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "src": self.src,
            "start_frame": self.start_frame,
            "duration_frames": self.duration_frames,
            "scene_id": self.scene_id,
            "pip_mode": self.pip_mode,
        }


@dataclass
class LayoutConfig:
    """Layout configuration for Remotion."""

    pip_enabled: bool = False
    pip_position: str = "bottom-right"
    pip_width_ratio: float = 0.24
    pip_margin_right: int = 48
    pip_margin_bottom: int = 48

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.pip_enabled,
            "position": self.pip_position,
            "width_ratio": self.pip_width_ratio,
            "margin_right": self.pip_margin_right,
            "margin_bottom": self.pip_margin_bottom,
        }


@dataclass
class CoverConfig:
    """Cover configuration."""

    enabled: bool = False
    inserted: bool = False
    duration_frames: int = 0
    cover_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "inserted": self.inserted,
            "duration_frames": self.duration_frames,
            "cover_path": self.cover_path,
        }


@dataclass
class RemotionInput:
    """Complete Remotion input data."""

    task_id: str
    composition: Composition = field(default_factory=Composition)
    video_tracks: list[VideoTrack] = field(default_factory=list)
    pip_tracks: list[PipTrack] = field(default_factory=list)
    subtitle_tracks: list[dict[str, Any]] = field(default_factory=list)
    chapters: list[dict[str, Any]] = field(default_factory=list)
    layout: LayoutConfig = field(default_factory=LayoutConfig)
    cover: CoverConfig = field(default_factory=CoverConfig)
    sentence_timing_map: dict[str, Any] = field(default_factory=dict)
    subtitle_style: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "composition": self.composition.to_dict(),
            "tracks": {
                "video_main": [t.to_dict() for t in self.video_tracks],
                "video_pip": [t.to_dict() for t in self.pip_tracks],
                "video": [t.to_dict() for t in self.video_tracks],
                "subtitles": self.subtitle_tracks,
                "chapters": self.chapters,
            },
            "layout": {"pip": self.layout.to_dict()},
            "cover": self.cover.to_dict(),
            "sentence_timing_map": self.sentence_timing_map,
            "styles": {"subtitle": self.subtitle_style},
        }

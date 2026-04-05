"""Clip and chapter related models."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Clip:
    """Video clip model."""

    id: str
    video_index: int
    start_time: float
    end_time: float
    text: str
    chapter_index: int = 0
    source_segments: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "video_index": self.video_index,
            "time_range": {"start": self.start_time, "end": self.end_time},
            "text": self.text,
            "chapter_index": self.chapter_index,
            "source_segments": self.source_segments,
        }


@dataclass
class Chapter:
    """Chapter model."""

    index: int
    title: str
    subtitle: str = ""
    sentence_id: str = ""
    transition_type: str = "none"
    transition_duration_ms: int = 500

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "title": self.title,
            "subtitle": self.subtitle,
            "sentence_id": self.sentence_id,
            "transition_type": self.transition_type,
            "transition_duration_ms": self.transition_duration_ms,
        }


@dataclass
class SubtitleTrack:
    """Subtitle track model."""

    clip_id: str
    video_index: int
    subtitle_path: str
    text: str
    start_frame: int = 0
    duration_frames: int = 0
    end_frame: int = 0
    chapter_index: int = 0
    segments: list[dict[str, Any]] = field(default_factory=list)
    clip_start_time: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "video_index": self.video_index,
            "subtitle_path": self.subtitle_path,
            "text": self.text,
            "start_frame": self.start_frame,
            "duration_frames": self.duration_frames,
            "end_frame": self.end_frame,
            "chapter_index": self.chapter_index,
            "segments": self.segments,
            "clip_start_time": self.clip_start_time,
        }


@dataclass
class TimeRange:
    """Time range model."""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end}

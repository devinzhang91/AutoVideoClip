from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class WordInfo:
    """Word-level timestamp information. Time fields are in milliseconds (ms)."""
    text: str
    start_time: float  # milliseconds
    end_time: float    # milliseconds
    blank_duration: int = 0


@dataclass
class ASRSegment:
    """ASR segment with timestamps. Time fields are in milliseconds (ms)."""
    id: str
    start_time: float  # milliseconds
    end_time: float    # milliseconds
    text: str
    confidence: float = 1.0
    words: list[WordInfo] = field(default_factory=list)
    definite: bool = True


@dataclass
class ASRResult:
    video_index: int
    provider: str
    segments: list[ASRSegment]
    raw_response: dict[str, Any]


@dataclass
class ASROptions:
    audio_url: str | None = None
    language: str = "zh-CN"

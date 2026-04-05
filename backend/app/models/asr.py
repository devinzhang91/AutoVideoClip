"""ASR-related models."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ASRSegment:
    """ASR segment model."""

    id: str
    video_index: int
    start_time: float
    end_time: float
    text: str
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "video_index": self.video_index,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "text": self.text,
            "confidence": self.confidence,
        }


@dataclass
class ASROptions:
    """ASR options model."""

    language: str = "zh-CN"
    enable_punctuation: bool = True
    enable_itn: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "enable_punctuation": self.enable_punctuation,
            "enable_itn": self.enable_itn,
        }


@dataclass
class ASRResult:
    """ASR result model."""

    provider: str
    segments: list[ASRSegment] = field(default_factory=list)
    raw_response: dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "segments": [s.to_dict() for s in self.segments],
            "raw_response": self.raw_response,
            "duration_ms": self.duration_ms,
        }

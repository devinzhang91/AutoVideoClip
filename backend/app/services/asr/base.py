from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.services.asr.schemas import ASROptions, ASRResult


class BaseASRProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def recognize(self, audio_path: Path, video_index: int, options: ASROptions | None = None) -> ASRResult:
        raise NotImplementedError

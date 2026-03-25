from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.services.asr.base import BaseASRProvider
from app.services.asr.schemas import ASROptions, ASRResult, ASRSegment


logger = logging.getLogger(__name__)


class FunASRProvider(BaseASRProvider):
    name = "funasr"

    def __init__(self, model_name: str = "paraformer-zh", punc_model: str = "ct-punc") -> None:
        self.model_name = model_name
        self.punc_model = punc_model
        self._model = None

    def _get_model(self):
        if self._model is not None:
            return self._model
        try:
            from funasr import AutoModel  # type: ignore
            logger.info("[ASR] Loading FunASR model...")
            self._model = AutoModel(model=self.model_name, punc_model=self.punc_model)
            logger.info("[ASR] FunASR model loaded")
            return self._model
        except Exception as exc:
            logger.exception("failed to load funasr model: model=%s punc_model=%s", self.model_name, self.punc_model)
            raise

    def _parse_output(self, output: Any, video_index: int) -> list[ASRSegment]:
        segments: list[ASRSegment] = []
        if isinstance(output, dict):
            output = [output]

        for idx, item in enumerate(output or []):
            text = item.get("text", "").strip()
            if not text:
                continue
            # FunASR returns seconds, convert to milliseconds
            start_ms = float(item.get("start", 0.0)) * 1000.0
            end_ms = float(item.get("end", start_ms / 1000.0 + 1.0)) * 1000.0
            segments.append(
                ASRSegment(
                    id=f"seg_{video_index}_{idx}",
                    start_time=start_ms,
                    end_time=end_ms,
                    text=text,
                    confidence=float(item.get("confidence", 1.0)),
                )
            )
        return segments

    async def recognize(self, audio_path: Path, video_index: int, options: ASROptions | None = None) -> ASRResult:
        try:
            logger.info("[ASR] Start: video=%d", video_index)
            model = self._get_model()
            result = model.generate(input=str(audio_path), sentence_timestamp=True)
            segments = self._parse_output(result, video_index)
            logger.info("[ASR] Completed: segments=%d", len(segments))
            return ASRResult(video_index=video_index, provider=self.name, segments=segments, raw_response={"result": result})
        except Exception as exc:
            logger.exception("funasr recognize failed: audio_path=%s video_index=%d", audio_path, video_index)
            raise

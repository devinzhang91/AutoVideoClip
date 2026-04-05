"""Scene splitting logic for clapperboard."""

from __future__ import annotations

import logging
import math
import re
from typing import Any

from app.services.clapperboard.constants import (
    DEFAULT_MAX_SCENES,
    FALLBACK_CHUNK_SIZE,
    MAX_MAX_SCENES,
    MIN_MAX_SCENES,
    SCRIPT_CHARS_PER_SCENE,
    SCRIPT_SENTENCES_PER_SCENE,
    VIDEO_SECONDS_PER_SCENE,
)
from app.utils.text_utils import normalize_text

logger = logging.getLogger(__name__)


class SceneSplitter:
    """Split script into scenes."""

    def __init__(self, system_config: dict[str, Any] | None = None) -> None:
        self.system_config = system_config or {}

    def _is_meaningful_text(self, text: str) -> bool:
        return bool(normalize_text(text))

    def clamp_max_scenes(self, value: Any, default: int | None = None) -> int:
        """Clamp max scenes to valid range."""
        fallback = DEFAULT_MAX_SCENES if default is None else int(default)
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = fallback
        return max(MIN_MAX_SCENES, min(MAX_MAX_SCENES, parsed))

    def default_max_scenes(self) -> int:
        """Get default max scenes from config."""
        clapper_config = self.system_config.get("clapperboard", {})
        return self.clamp_max_scenes(clapper_config.get("max_scenes", DEFAULT_MAX_SCENES), DEFAULT_MAX_SCENES)

    def estimate_from_script(self, script: str) -> int:
        """Estimate max scenes from script length."""
        normalized = normalize_text(script)
        if not normalized:
            return self.default_max_scenes()

        raw_sentence_count = 0
        for part in re.split(r"[\n\r]+", script or ""):
            part = part.strip()
            if not part:
                continue
            raw_sentence_count += len([
                seg for seg in re.split(r"(?<=[。！？.!?])", part)
                if self._is_meaningful_text(seg)
            ])

        char_estimate = math.ceil(len(normalized) / SCRIPT_CHARS_PER_SCENE)
        sentence_estimate = math.ceil(max(1, raw_sentence_count) / SCRIPT_SENTENCES_PER_SCENE)
        return self.clamp_max_scenes(max(char_estimate, sentence_estimate), self.default_max_scenes())

    def estimate_from_duration(self, total_duration_sec: float) -> int:
        """Estimate max scenes from video duration."""
        if total_duration_sec <= 0:
            return self.default_max_scenes()
        return self.clamp_max_scenes(math.ceil(total_duration_sec / VIDEO_SECONDS_PER_SCENE), self.default_max_scenes())

    def resolve_max_scenes(
        self, script: str, config: dict[str, Any] | None = None, *, total_duration_sec: float = 0.0
    ) -> dict[str, Any]:
        """Resolve max scenes based on mode and inputs."""
        cfg = dict(config or {})
        mode = str(cfg.get("max_scenes_mode", "auto") or "auto").strip().lower()
        if mode not in {"auto", "manual"}:
            mode = "auto"

        default_max_scenes = self.default_max_scenes()
        manual_value = self.clamp_max_scenes(cfg.get("max_scenes", default_max_scenes), default_max_scenes)

        if mode == "manual":
            return {
                "mode": "manual",
                "value": manual_value,
                "source": "manual",
                "script_estimate": manual_value,
                "video_duration_sec": round(max(0.0, total_duration_sec), 3),
            }

        script_estimate = self.estimate_from_script(script)
        if total_duration_sec > 0:
            return {
                "mode": "auto",
                "value": self.estimate_from_duration(total_duration_sec),
                "source": "video_duration",
                "script_estimate": script_estimate,
                "video_duration_sec": round(total_duration_sec, 3),
            }

        return {
            "mode": "auto",
            "value": script_estimate,
            "source": "script_length",
            "script_estimate": script_estimate,
            "video_duration_sec": 0.0,
        }

    def cap_segments_to_max_scenes(self, segments: list[str], max_scenes: int) -> list[str]:
        """Cap segments to max scenes by merging."""
        capped = [str(seg).strip() for seg in segments if self._is_meaningful_text(str(seg))]
        limit = max(1, self.clamp_max_scenes(max_scenes, self.default_max_scenes()))

        while len(capped) > limit:
            merged: list[str] = []
            i = 0
            while i < len(capped):
                if i + 1 < len(capped):
                    merged.append(f"{capped[i]} {capped[i + 1]}")
                    i += 2
                else:
                    merged.append(capped[i])
                    i += 1
            capped = merged

        return capped

    def split_script(self, script: str, max_scenes: int | None = None) -> list[dict[str, Any]]:
        """Split script into scenes using punctuation."""
        chunks: list[str] = []
        for part in re.split(r"[\n\r]+", script or ""):
            part = part.strip()
            if not part:
                continue
            for sentence in re.split(r"(?<=[。！？.!?])", part):
                sentence = sentence.strip()
                if self._is_meaningful_text(sentence):
                    chunks.append(sentence)

        # Fallback split if punctuation is sparse
        if len(chunks) <= 1 and script:
            raw = script.strip()
            step = FALLBACK_CHUNK_SIZE
            chunks = [
                chunk for chunk in (raw[i:i + step] for i in range(0, len(raw), step))
                if self._is_meaningful_text(chunk)
            ]

        if not chunks and self._is_meaningful_text(script):
            chunks = [script.strip()]

        if max_scenes is not None:
            chunks = self.cap_segments_to_max_scenes(chunks, max_scenes)

        scenes: list[dict[str, Any]] = []
        for i, text in enumerate(chunks, start=1):
            scenes.append({
                "scene_id": f"scene_{i:03d}",
                "index": i,
                "text": text,
                "editable": False,
                "reserved_for_manual_edit": True,
            })

        return scenes

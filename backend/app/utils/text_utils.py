from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

# Punctuation regex for text normalization
PUNCT_RE = re.compile(r"[\s\u3000，。！？；：、,.!?;:'\"\"''()（）\[\]{}<>《》/\\\-—_~`|+*=^%$#@&]")

# Shared editing thresholds
MIN_CORRECTION_SENTENCE_COVERAGE = 0.6


def normalize_text(text: str) -> str:
    """Normalize text by removing punctuation and lowercasing."""
    text = (text or "").lower()
    text = PUNCT_RE.sub("", text)
    return text.strip()


def safe_float(value: Any, default: float = 0.0) -> float:
    """Safely convert value to float with default fallback."""
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def safe_int(value: Any, default: int = 0) -> int:
    """Safely convert value to int with default fallback."""
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def utc_now_iso() -> str:
    """Return current UTC time in ISO format."""
    return datetime.now(tz=timezone.utc).isoformat()


def split_script_paragraphs(script: str) -> list[str]:
    """Split script into paragraphs, falling back to sentence punctuation for single-line scripts."""
    paragraphs = [p.strip() for p in script.splitlines() if p.strip()]
    if paragraphs:
        return paragraphs
    tmp = script.replace("！", "！\n").replace("？", "？\n").replace("。", "。\n")
    return [p.strip() for p in tmp.splitlines() if p.strip()]


def is_low_sentence_coverage(expected_count: int, actual_count: int) -> bool:
    """Check if actual sentence count falls below minimum coverage threshold."""
    if expected_count <= 0:
        return False
    min_required = max(1, int(expected_count * MIN_CORRECTION_SENTENCE_COVERAGE))
    return actual_count < min_required

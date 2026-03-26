from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

# Punctuation regex for text normalization
PUNCT_RE = re.compile(r"[\s\u3000，。！？；：、,.!?;:'\"\"''()（）\[\]{}<>《》/\\\-—_~`|+*=^%$#@&]")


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

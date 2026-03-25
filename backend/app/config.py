from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "configs"
PROMPT_DIR = REPO_ROOT / "prompts"
DATA_DIR = REPO_ROOT / "data"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_system_config() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "system.json")


@lru_cache(maxsize=1)
def load_llm_config() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "llm_config.json")


@lru_cache(maxsize=1)
def load_transition_config() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "transition_config.json")


@lru_cache(maxsize=1)
def load_subtitle_style_config() -> dict[str, Any]:
    return _load_json(CONFIG_DIR / "subtitle_style.json")


def load_prompt_template(name: str) -> dict[str, Any]:
    return _load_json(PROMPT_DIR / name)

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ChatMessage:
    """A single chat message."""

    role: str  # "system", "user", "assistant"
    content: str


@dataclass
class ChatOptions:
    """Options for chat completion requests."""

    temperature: float | None = None
    max_tokens: int | None = None
    timeout: int = 120
    retries: int = 3
    response_format: dict[str, Any] | None = None
    extra_body: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatResult:
    """Result from a chat completion request."""

    content: dict[str, Any]  # Parsed JSON content
    raw_response: str  # Raw text response
    provider: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)  # token usage info
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TextResult:
    """Result from a text completion request."""

    content: str
    provider: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)

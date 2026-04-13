from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any, Callable, TypeVar

import httpx

from app.services.llm.schemas import ChatOptions, ChatResult

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Shared timeout configuration for all providers
DEFAULT_TIMEOUT_CONFIG = httpx.Timeout(
    connect=10.0,
    read=600.0,
    write=30.0,
    pool=5.0,
)


class BaseLLMProvider(ABC):
    """Base class for LLM providers."""

    name: str = "base"

    @abstractmethod
    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> ChatResult:
        """Send a chat request and return JSON parsed response.

        Args:
            system_prompt: System prompt content
            user_prompt: User prompt content
            options: Optional chat options

        Returns:
            ChatResult containing parsed JSON response
        """
        raise NotImplementedError

    @abstractmethod
    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> str:
        """Send a chat request and return plain text response.

        Args:
            system_prompt: System prompt content
            user_prompt: User prompt content
            options: Optional chat options

        Returns:
            Plain text response string
        """
        raise NotImplementedError

    def _extract_json(self, text: str) -> dict[str, Any]:
        """Extract JSON from LLM response text.

        Handles various formats including markdown code blocks.
        """
        import json
        import re

        text = text.strip()

        # Try to extract from markdown code block
        code_block_match = re.search(r'```(?:json)?\s*([\s\S]*?)```', text)
        if code_block_match:
            text = code_block_match.group(1).strip()

        # Try direct parse
        if text.startswith("{"):
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                pass

        # Try to find JSON object
        json_match = re.search(r'\{[\s\S]*\}', text)
        if json_match:
            try:
                return json.loads(json_match.group(0))
            except json.JSONDecodeError:
                pass

        raise ValueError(f"Cannot extract valid JSON from response: {text[:200]}...")

    def _fix_truncated_json(self, text: str) -> str | None:
        """Attempt to fix truncated JSON by adding missing brackets."""
        open_braces = text.count("{") - text.count("}")
        open_brackets = text.count("[") - text.count("]")

        fixed = text
        # Complete string quotes (simple handling)
        if fixed.count('"') % 2 == 1:
            fixed = fixed.rsplit('"', 1)[0] + '"'

        # Add missing brackets
        fixed += "}" * open_braces
        fixed += "]" * open_brackets

        import json

        try:
            json.loads(fixed)
            return fixed
        except json.JSONDecodeError:
            return None

    async def _execute_with_retry(
        self,
        operation: Callable[[], T],
        retries: int,
        operation_name: str = "operation",
    ) -> T:
        """Execute an async operation with exponential backoff retry.

        Args:
            operation: Async callable to execute
            retries: Maximum number of retry attempts
            operation_name: Name of the operation for logging

        Returns:
            Result of the operation

        Raises:
            RuntimeError: If all retries are exhausted
        """
        last_error = "unknown"
        for attempt in range(retries):
            try:
                return await operation()
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning(
                    "[%s] %s attempt %d/%d failed: %s",
                    self.name.upper(),
                    operation_name,
                    attempt + 1,
                    retries,
                    last_error,
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(
            f"{self.name} {operation_name} failed after {retries} retries: {last_error}"
        )

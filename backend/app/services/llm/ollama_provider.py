from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.services.llm.base import BaseLLMProvider
from app.services.llm.schemas import ChatOptions, ChatResult

logger = logging.getLogger(__name__)


class OllamaProvider(BaseLLMProvider):
    """Ollama local LLM provider."""

    name = "ollama"

    def __init__(
        self,
        base_url: str = "http://localhost:11434/v1",
        api_key: str = "ollama",
        model: str = "qwen2.5:14b",
        timeout: int = 600,
        max_tokens: int = 4096,
        temperature: float = 0.3,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperature = temperature

    def _get_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> ChatResult:
        opts = options or ChatOptions()
        temperature = opts.temperature if opts.temperature is not None else self.temperature
        max_tokens = opts.max_tokens or self.max_tokens
        timeout = opts.timeout or self.timeout
        retries = opts.retries

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        if opts.response_format:
            payload["response_format"] = opts.response_format

        logger.info("[LLM] Ollama request: model=%s", self.model)

        last_error = "unknown"
        for attempt in range(retries):
            try:
                timeout_config = httpx.Timeout(
                    connect=10.0,
                    read=float(timeout),
                    write=30.0,
                    pool=5.0,
                )
                async with httpx.AsyncClient(timeout=timeout_config) as client:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=self._get_headers(),
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()

                content = data["choices"][0]["message"]["content"]
                result = self._extract_json(content)

                usage = data.get("usage", {})
                logger.info(
                    "[LLM] Ollama success: tokens=%s",
                    usage.get("total_tokens", "unknown"),
                )

                return ChatResult(
                    content=result,
                    raw_response=content,
                    provider=self.name,
                    model=self.model,
                    usage=usage,
                )

            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning("[LLM] Ollama attempt %d/%d failed: %s", attempt + 1, retries, last_error)
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(f"Ollama LLM failed after {retries} retries: {last_error}")

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> str:
        opts = options or ChatOptions()
        temperature = opts.temperature if opts.temperature is not None else self.temperature
        max_tokens = opts.max_tokens or 256
        timeout = opts.timeout or self.timeout
        retries = opts.retries

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        last_error = "unknown"
        for attempt in range(retries):
            try:
                timeout_config = httpx.Timeout(
                    connect=10.0,
                    read=float(timeout),
                    write=30.0,
                    pool=5.0,
                )
                async with httpx.AsyncClient(timeout=timeout_config) as client:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=self._get_headers(),
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()

                content = data["choices"][0]["message"]["content"]
                return content.strip()

            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempt < retries - 1:
                    await asyncio.sleep(min(2 ** attempt, 30))

        raise RuntimeError(f"Ollama LLM text chat failed after {retries} retries: {last_error}")

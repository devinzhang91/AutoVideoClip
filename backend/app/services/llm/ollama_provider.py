from __future__ import annotations

import logging
from typing import Any

import httpx

from app.services.llm.base import BaseLLMProvider, DEFAULT_TIMEOUT_CONFIG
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
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _build_payload(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
        response_format: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build request payload."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_format:
            payload["response_format"] = response_format
        return payload

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> ChatResult:
        opts = options or ChatOptions()
        payload = self._build_payload(
            system_prompt,
            user_prompt,
            opts.max_tokens or self.max_tokens,
            opts.temperature if opts.temperature is not None else self.temperature,
            opts.response_format,
        )

        logger.info("[LLM] Ollama request: model=%s", self.model)

        async def _call() -> ChatResult:
            timeout_config = httpx.Timeout(
                connect=10.0,
                read=float(opts.timeout or self.timeout),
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
            usage = data.get("usage", {})
            logger.info("[LLM] Ollama success: tokens=%s", usage.get("total_tokens", "unknown"))

            return ChatResult(
                content=self._extract_json(content),
                raw_response=content,
                provider=self.name,
                model=self.model,
                usage=usage,
            )

        return await self._execute_with_retry(_call, opts.retries, "chat_json")

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> str:
        opts = options or ChatOptions()
        payload = self._build_payload(
            system_prompt,
            user_prompt,
            opts.max_tokens or 256,
            opts.temperature if opts.temperature is not None else self.temperature,
        )

        async def _call() -> str:
            timeout_config = httpx.Timeout(
                connect=10.0,
                read=float(opts.timeout or self.timeout),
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
                return data["choices"][0]["message"]["content"].strip()

        return await self._execute_with_retry(_call, opts.retries, "chat_text")

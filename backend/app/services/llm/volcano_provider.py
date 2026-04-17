from __future__ import annotations

import logging
from typing import Any

import httpx

from app.services.llm.base import BaseLLMProvider
from app.services.llm.schemas import ChatOptions, ChatResult

logger = logging.getLogger(__name__)

# Shared timeout configuration
TIMEOUT_CONFIG = httpx.Timeout(connect=10.0, read=1200.0, write=30.0, pool=5.0)


class VolcanoProvider(BaseLLMProvider):
    """Volcano Engine (ByteDance) LLM provider.

    Supports both chat completions and responses API styles.
    """

    name = "volcano"

    def __init__(
        self,
        base_url: str = "https://ark.cn-beijing.volces.com/api/v3",
        api_key: str = "",
        model: str = "",
        timeout: int = 1200,
        max_tokens: int = 131072,
        api_style: str = "chat_completions",
        supports_response_format: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.api_style = api_style
        self.supports_response_format = supports_response_format

        if not self.api_key:
            logger.warning("[LLM] Volcano API key is empty!")

    def _get_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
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
        max_tokens = opts.max_tokens or self.max_tokens
        timeout = opts.timeout or self.timeout

        logger.info("[LLM] Volcano request: model=%s api_style=%s", self.model, self.api_style)

        async def _call() -> ChatResult:
            if self.api_style == "responses":
                return await self._call_responses_api(system_prompt, user_prompt, max_tokens, opts)
            return await self._call_chat_completions_api(system_prompt, user_prompt, max_tokens, opts)

        return await self._execute_with_retry(_call, opts.retries, "chat_json")

    async def _call_chat_completions_api(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        opts: ChatOptions,
    ) -> ChatResult:
        """Call chat completions API."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
        }
        if self.supports_response_format and opts.response_format:
            payload["response_format"] = opts.response_format

        timeout_config = httpx.Timeout(connect=10.0, read=float(self.timeout), write=30.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout_config) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        content = data["choices"][0]["message"]["content"]
        return ChatResult(
            content=self._extract_json(content),
            raw_response=content,
            provider=self.name,
            model=self.model,
            usage=data.get("usage", {}),
        )

    async def _call_responses_api(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        opts: ChatOptions,
    ) -> ChatResult:
        """Call responses API (Volcano specific format)."""
        payload: dict[str, Any] = {
            "model": self.model,
            "input": [
                {
                    "role": "system",
                    "content": [{"type": "input_text", "text": system_prompt}],
                },
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": user_prompt}],
                },
            ],
            "max_output_tokens": max_tokens,
        }
        if opts.response_format:
            logger.warning(
                "[LLM] response_format not supported by responses API: model=%s", self.model
            )
        if opts.extra_body:
            payload["extra_body"] = opts.extra_body

        timeout_config = httpx.Timeout(connect=10.0, read=float(self.timeout), write=30.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout_config) as client:
            response = await client.post(
                f"{self.base_url}/responses",
                headers=self._get_headers(),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        content = self._extract_responses_content(data)
        return ChatResult(
            content=self._extract_json(content),
            raw_response=content,
            provider=self.name,
            model=self.model,
            usage=data.get("usage", {}),
        )

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
    ) -> str:
        opts = options or ChatOptions()
        max_tokens = opts.max_tokens or 256

        async def _call() -> str:
            if self.api_style == "responses":
                return await self._call_responses_text(system_prompt, user_prompt, max_tokens, opts)
            return await self._call_chat_completions_text(system_prompt, user_prompt, max_tokens, opts)

        return await self._execute_with_retry(_call, opts.retries, "chat_text")

    async def _call_chat_completions_text(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        opts: ChatOptions,
    ) -> str:
        """Call chat completions API for text response."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
        }
        timeout_config = httpx.Timeout(connect=10.0, read=float(self.timeout), write=30.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout_config) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"].strip()

    async def _call_responses_text(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        opts: ChatOptions,
    ) -> str:
        """Call responses API for text response."""
        payload: dict[str, Any] = {
            "model": self.model,
            "input": [
                {
                    "role": "system",
                    "content": [{"type": "input_text", "text": system_prompt}],
                },
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": user_prompt}],
                },
            ],
            "max_output_tokens": min(max_tokens, 2048),
        }
        if opts.extra_body:
            payload["extra_body"] = opts.extra_body

        timeout_config = httpx.Timeout(connect=10.0, read=float(self.timeout), write=30.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout_config) as client:
            response = await client.post(
                f"{self.base_url}/responses",
                headers=self._get_headers(),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            content = self._extract_responses_content(data).strip()
            if content:
                return content

            # 实测某些模型在 responses API 会返回空文本，回退到 chat/completions 提升稳定性。
            logger.warning(
                "[LLM] Volcano responses returned empty text, fallback to chat/completions: model=%s response_id=%s status=%s",
                self.model,
                data.get("id", ""),
                data.get("status", ""),
            )
            return await self._call_chat_completions_text(system_prompt, user_prompt, max_tokens, opts)

    @staticmethod
    def _text_value(value: Any) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            # 兼容 {"value": "..."} 这类结构。
            nested = value.get("value")
            return nested if isinstance(nested, str) else ""
        return ""

    @staticmethod
    def _extract_responses_content(data: dict[str, Any]) -> str:
        """Extract plain text content from Volcano responses API payload."""
        output_text = VolcanoProvider._text_value(data.get("output_text"))
        if output_text:
            return output_text
        chunks: list[str] = []
        for item in data.get("output", []):
            for part in item.get("content", []):
                part_type = part.get("type")
                text = VolcanoProvider._text_value(part.get("text"))
                if text and part_type in {"output_text", "text"}:
                    chunks.append(text)
        return "".join(chunks)

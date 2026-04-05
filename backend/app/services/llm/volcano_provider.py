from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from app.services.llm.base import BaseLLMProvider
from app.services.llm.schemas import ChatOptions, ChatResult

logger = logging.getLogger(__name__)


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
        api_style: str = "chat_completions",  # or "responses"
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
        max_tokens = opts.max_tokens or self.max_tokens
        timeout = opts.timeout or self.timeout
        retries = opts.retries

        logger.info(
            "[LLM] Volcano request: model=%s api_style=%s",
            self.model,
            self.api_style,
        )

        last_error = "unknown"
        for attempt in range(retries):
            try:
                if self.api_style == "responses":
                    result = await self._call_responses_api(
                        system_prompt, user_prompt, max_tokens, timeout, opts
                    )
                else:
                    result = await self._call_chat_completions_api(
                        system_prompt, user_prompt, max_tokens, timeout, opts
                    )

                logger.info("[LLM] Volcano success")
                return result

            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning(
                    "[LLM] Volcano attempt %d/%d failed: %s",
                    attempt + 1,
                    retries,
                    last_error,
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(f"Volcano LLM failed after {retries} retries: {last_error}")

    async def _call_chat_completions_api(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        timeout: int,
        opts: ChatOptions,
    ) -> ChatResult:
        """Call chat completions API."""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
        }

        if self.supports_response_format:
            payload["response_format"] = opts.response_format or {"type": "json_object"}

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

        return ChatResult(
            content=result,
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
        timeout: int,
        opts: ChatOptions,
    ) -> ChatResult:
        """Call responses API (Volcano specific format)."""
        payload: dict[str, Any] = {
            "model": self.model,
            "input": f"[SYSTEM]\n{system_prompt}\n\n[USER]\n{user_prompt}",
            "max_output_tokens": max_tokens,
        }

        if opts.response_format and self.supports_response_format:
            payload["response_format"] = opts.response_format

        if opts.extra_body:
            payload["extra_body"] = opts.extra_body

        timeout_config = httpx.Timeout(
            connect=10.0,
            read=float(timeout),
            write=30.0,
            pool=5.0,
        )

        async with httpx.AsyncClient(timeout=timeout_config) as client:
            response = await client.post(
                f"{self.base_url}/responses",
                headers=self._get_headers(),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        # Extract content from responses API format
        content = ""
        if "output_text" in data:
            content = data["output_text"]
        else:
            output_items = data.get("output", [])
            for item in output_items:
                for part in item.get("content", []):
                    if part.get("type") in {"output_text", "text"} and part.get("text"):
                        content += part["text"]

        result = self._extract_json(content)

        return ChatResult(
            content=result,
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
        timeout = opts.timeout or self.timeout
        retries = opts.retries

        last_error = "unknown"
        for attempt in range(retries):
            try:
                if self.api_style == "responses":
                    payload: dict[str, Any] = {
                        "model": self.model,
                        "input": f"[SYSTEM]\n{system_prompt}\n\n[USER]\n{user_prompt}",
                        "max_output_tokens": min(max_tokens, 2048),
                    }
                    if opts.extra_body:
                        payload["extra_body"] = opts.extra_body
                    url = f"{self.base_url}/responses"
                else:
                    payload = {
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "max_tokens": max_tokens,
                    }
                    url = f"{self.base_url}/chat/completions"

                timeout_config = httpx.Timeout(
                    connect=10.0,
                    read=float(timeout),
                    write=30.0,
                    pool=5.0,
                )

                async with httpx.AsyncClient(timeout=timeout_config) as client:
                    response = await client.post(
                        url,
                        headers=self._get_headers(),
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()

                if self.api_style == "responses":
                    content = data.get("output_text", "")
                    if not content:
                        for item in data.get("output", []):
                            for part in item.get("content", []):
                                if part.get("type") in {"output_text", "text"} and part.get("text"):
                                    content += part["text"]
                else:
                    content = data["choices"][0]["message"]["content"]

                return content.strip()

            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempt < retries - 1:
                    await asyncio.sleep(min(2 ** attempt, 30))

        raise RuntimeError(f"Volcano LLM text chat failed after {retries} retries: {last_error}")

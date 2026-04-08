from __future__ import annotations

import logging
from typing import Any

from app.core.concurrency_control import ModelType, get_concurrency_controller
from app.core.model_config import ModelConfig
from app.services.llm.base import BaseLLMProvider
from app.services.llm.schemas import ChatOptions, ChatResult

logger = logging.getLogger(__name__)


class LLMService:
    """Unified LLM service supporting multiple providers.

    Automatically selects provider based on ModelConfig.
    Supports: ollama, volcano

    For local providers (ollama), requests are serialized through
    concurrency control to prevent timeout due to resource contention.
    """

    def __init__(self, model_config: ModelConfig | None = None) -> None:
        """Initialize LLMService.

        Args:
            model_config: ModelConfig instance. If None, creates default.
        """
        self._model_config = model_config or ModelConfig()
        self._provider: BaseLLMProvider | None = None
        # Initialize concurrency controller
        concurrency_config = self._model_config.get_concurrency_config()
        self._concurrency_controller = get_concurrency_controller(
            cross_type_sequential=concurrency_config.get("cross_type_sequential", False)
        )

    def _get_provider(self) -> BaseLLMProvider:
        """Get or initialize the LLM provider."""
        if self._provider is not None:
            return self._provider

        provider_name = self._model_config.get_llm_provider()
        config = self._model_config.get_llm_config()

        if provider_name == "ollama":
            from app.services.llm.ollama_provider import OllamaProvider

            self._provider = OllamaProvider(
                base_url=config.get("base_url", "http://localhost:11434/v1"),
                api_key=config.get("api_key", "ollama"),
                model=config.get("model", "qwen2.5:14b"),
                timeout=config.get("timeout", 600),
                max_tokens=config.get("max_tokens", 4096),
                temperature=config.get("temperature", 0.3),
            )
        elif provider_name == "volcano":
            from app.services.llm.volcano_provider import VolcanoProvider

            self._provider = VolcanoProvider(
                base_url=config.get("base_url", "https://ark.cn-beijing.volces.com/api/v3"),
                api_key=config.get("api_key", ""),
                model=config.get("model", ""),
                timeout=config.get("timeout", 1200),
                max_tokens=config.get("max_tokens", 131072),
                api_style=config.get("api_style", "chat_completions"),
                supports_response_format=config.get("supports_response_format", False),
            )
        else:
            raise ValueError(f"Unknown LLM provider: {provider_name}")

        logger.info("[LLM] Initialized provider: %s", provider_name)
        return self._provider

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
        retries: int | None = None,
        response_format: dict | None = None,
        task_info: str = "",
    ) -> dict[str, Any]:
        """Send a chat request and return JSON parsed response.

        Args:
            system_prompt: System prompt content
            user_prompt: User prompt content
            options: Optional chat options
            retries: Number of retries (legacy compatibility)
            response_format: Optional JSON schema for response (legacy compatibility)
            task_info: Task info for logging

        Returns:
            Parsed JSON response as dict
        """
        # Build options from legacy parameters if not provided
        if options is None and (retries is not None or response_format is not None):
            options = ChatOptions(
                retries=retries or 3,
                response_format=response_format,
            )

        provider = self._get_provider()
        provider_name = self._model_config.get_llm_provider()

        # Use concurrency control for local models
        async with await self._concurrency_controller.acquire(
            ModelType.LLM,
            provider_name,
            task_info=task_info or f"chat_json_{user_prompt[:30]}...",
        ):
            result = await provider.chat_json(system_prompt, user_prompt, options)
            return result.content

    async def chat_text(
        self,
        system_prompt: str,
        user_prompt: str,
        options: ChatOptions | None = None,
        retries: int | None = None,
        task_info: str = "",
    ) -> str:
        """Send a chat request and return plain text response.

        Args:
            system_prompt: System prompt content
            user_prompt: User prompt content
            options: Optional chat options
            retries: Number of retries (legacy compatibility)
            task_info: Task info for logging

        Returns:
            Plain text response string
        """
        # Build options from legacy parameters if not provided
        if options is None and retries is not None:
            options = ChatOptions(retries=retries)

        provider = self._get_provider()
        provider_name = self._model_config.get_llm_provider()

        # Use concurrency control for local models
        async with await self._concurrency_controller.acquire(
            ModelType.LLM,
            provider_name,
            task_info=task_info or f"chat_text_{user_prompt[:30]}...",
        ):
            return await provider.chat_text(system_prompt, user_prompt, options)

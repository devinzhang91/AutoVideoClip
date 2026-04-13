from __future__ import annotations

import logging
from typing import Any

from app.core.concurrency_control import ModelType, get_concurrency_controller
from app.core.model_config import ModelConfig
from app.services.llm.base import BaseLLMProvider
from app.services.llm.schemas import ChatOptions, ChatResult

logger = logging.getLogger(__name__)


class StructuredOutputError(RuntimeError):
    """Raised when structured LLM output fails validation."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        provider: str,
        model: str,
        task_info: str,
        excerpt: str = "",
    ) -> None:
        super().__init__(
            f"{message} [code={code} provider={provider} model={model} task={task_info}]"
        )
        self.code = code
        self.provider = provider
        self.model = model
        self.task_info = task_info
        self.excerpt = excerpt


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
        required_fields: list[str] | None = None,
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
            validated = self._validate_structured_output(
                result.content,
                required_fields=required_fields or [],
                provider=result.provider,
                model=result.model,
                task_info=task_info,
                raw_response=result.raw_response,
            )
            return validated

    @staticmethod
    def _is_schema_echo(payload: dict[str, Any]) -> bool:
        """Detect schema-shaped payloads returned instead of pure instance JSON."""
        if not isinstance(payload, dict):
            return False
        return isinstance(payload.get("properties"), dict) and "type" in payload and "required" in payload

    @staticmethod
    def _excerpt(raw_response: str, limit: int = 200) -> str:
        text = (raw_response or "").replace("\n", " ").strip()
        return text[:limit]

    @staticmethod
    def _recover_field_from_schema_payload(payload: dict[str, Any], field: str) -> str | None:
        """Best-effort recovery when model returns schema-like payload with embedded values."""
        direct = payload.get(field)
        if isinstance(direct, str) and direct.strip():
            return direct.strip()

        props = payload.get("properties")
        if not isinstance(props, dict):
            return None

        field_meta = props.get(field)
        if not isinstance(field_meta, dict):
            return None

        for key in ("value", "default", "example", "text"):
            val = field_meta.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()

        # Some schema-echo responses put generated text in description.
        desc = field_meta.get("description")
        if isinstance(desc, str):
            candidate = desc.strip()
            if (
                candidate
                and len(candidate) >= 20
                and "prompt" not in candidate.lower()
                and "输出" not in candidate
                and "生成的" not in candidate
            ):
                return candidate

        return None

    def _normalize_schema_echo_payload(
        self,
        payload: dict[str, Any],
        *,
        required_fields: list[str],
    ) -> dict[str, Any] | None:
        """Recover instance payload from schema echo when required fields can be extracted."""
        if not required_fields:
            return None

        recovered: dict[str, Any] = {}
        for field in required_fields:
            value = self._recover_field_from_schema_payload(payload, field)
            if value is None:
                return None
            recovered[field] = value

        merged = dict(payload)
        merged.update(recovered)
        return merged

    def _validate_structured_output(
        self,
        payload: Any,
        *,
        required_fields: list[str],
        provider: str,
        model: str,
        task_info: str,
        raw_response: str,
    ) -> dict[str, Any]:
        """Validate structured output and raise diagnostic errors on mismatch."""
        excerpt = self._excerpt(raw_response)

        def _raise(code: str, message: str) -> None:
            logger.warning(
                "[LLM] structured output invalid: code=%s provider=%s model=%s task=%s excerpt=%s",
                code,
                provider,
                model,
                task_info,
                excerpt,
            )
            raise StructuredOutputError(
                code=code,
                message=message,
                provider=provider,
                model=model,
                task_info=task_info,
                excerpt=excerpt,
            )

        if not isinstance(payload, dict):
            _raise("invalid_output_shape", f"LLM structured output must be dict, got {type(payload).__name__}")

        if self._is_schema_echo(payload):
            normalized = self._normalize_schema_echo_payload(payload, required_fields=required_fields)
            if normalized is None:
                _raise("schema_echo_detected", "LLM returned JSON schema shape instead of instance payload")
            logger.warning(
                "[LLM] recovered required fields from schema-echo payload: provider=%s model=%s task=%s",
                provider,
                model,
                task_info,
            )
            payload = normalized

        for field in required_fields:
            value = payload.get(field)
            if isinstance(value, str):
                if not value.strip():
                    _raise("empty_required_field", f"LLM required field '{field}' is empty")
            elif value is None:
                _raise("missing_required_field", f"LLM required field '{field}' is missing")

        return payload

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

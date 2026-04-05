from __future__ import annotations

import asyncio
import logging
import warnings
from pathlib import Path
from typing import Any

from app.core.model_config import ModelConfig
from app.services.asr.schemas import ASROptions, ASRResult
from app.services.asr.volcano_provider import VolcanoASRProvider, VolcanoAsrError

logger = logging.getLogger(__name__)


class ASRService:
    def __init__(
        self,
        model_config: ModelConfig | None = None,
        llm_config: dict[str, Any] | None = None,
        system_config: dict[str, Any] | None = None,
    ) -> None:
        """Initialize ASRService with ModelConfig or legacy config parameters.

        Args:
            model_config: ModelConfig instance (preferred). If provided, uses new configuration system.
            llm_config: Legacy dict config for LLM/ASR providers (deprecated, for backward compatibility).
            system_config: Legacy dict config for system settings (deprecated, for backward compatibility).

        Raises:
            ValueError: If neither model_config nor legacy configs are provided.
        """
        # Determine initialization method
        if model_config is not None:
            self._init_from_model_config(model_config)
        elif llm_config is not None or system_config is not None:
            self._init_from_legacy_configs(llm_config or {}, system_config or {})
        else:
            # Create default ModelConfig
            self._init_from_model_config(ModelConfig())

    def _init_from_model_config(self, model_config: ModelConfig) -> None:
        """Initialize ASRService from ModelConfig.

        Args:
            model_config: ModelConfig instance containing ASR configuration.
        """
        self._model_config = model_config
        self._asr_config = model_config.get_asr_config()
        self._asr_section = model_config.get_full_config().get("asr", {})

        # Get active provider
        self.provider = model_config.get_asr_provider()

        # Get provider-specific configurations
        providers = self._asr_section.get("providers", {})

        # Qwen configuration (for local ASR)
        self._qwen_config = providers.get("qwen", {})

        # Volcano configuration
        volcano_cfg = providers.get("volcano", {})
        self.volcano = VolcanoASRProvider(volcano_cfg)
        self.volcano_enabled = bool(volcano_cfg.get("enabled", False))

        # Fallback settings
        self.fallback_to_local = bool(self._qwen_config.get("fallback_to_local", False))

        # Legacy compatibility attributes
        self.asr_cfg = self._asr_config

        # Initialize lazy-loaded providers
        self._funasr = None
        self._qwen = None

    def _init_from_legacy_configs(
        self, llm_config: dict[str, Any], system_config: dict[str, Any]
    ) -> None:
        """Initialize ASRService from legacy config dictionaries (backward compatibility).

        Args:
            llm_config: Legacy dict containing provider configurations.
            system_config: Legacy dict containing system/ASR settings.

        Deprecated:
            This method is deprecated. Use model_config parameter instead.
        """
        warnings.warn(
            "Using legacy llm_config and system_config parameters is deprecated. "
            "Use model_config parameter with ModelConfig instead.",
            DeprecationWarning,
            stacklevel=2,
        )

        asr_cfg = system_config.get("asr", {})
        self.asr_cfg = asr_cfg
        self.provider = str(asr_cfg.get("provider", "funasr")).lower()
        self.fallback_to_local = bool(asr_cfg.get("fallback_to_local", False))

        # Initialize lazy-loaded providers
        self._funasr = None
        self._qwen = None

        # Volcano configuration from legacy llm_config
        volcano_cfg = llm_config.get("providers", {}).get("volcano_asr", {})
        self.volcano = VolcanoASRProvider(volcano_cfg)
        self.volcano_enabled = bool(volcano_cfg.get("enabled", False))

        # Set up qwen config from legacy asr config
        self._qwen_config = {
            "model": asr_cfg.get("model", "paraformer-zh"),
            "punc_model": asr_cfg.get("punc_model", "ct-punc"),
            "language": asr_cfg.get("language", "zh-CN"),
            "fallback_to_local": self.fallback_to_local,
            "max_concurrency": asr_cfg.get("max_concurrency", 5),
        }

        # Store legacy configs for potential future reference
        self._legacy_llm_config = llm_config
        self._legacy_system_config = system_config

    def _get_funasr(self):
        """Get or initialize FunASR provider."""
        if self._funasr is not None:
            return self._funasr
        # Lazy import avoids requiring local ASR dependencies when not used.
        from app.services.asr.funasr_provider import FunASRProvider

        self._funasr = FunASRProvider(
            model_name=self.asr_cfg.get("model", "paraformer-zh"),
            punc_model=self.asr_cfg.get("punc_model", "ct-punc"),
        )
        return self._funasr

    def _get_qwen(self):
        """Get or initialize Qwen local ASR provider.

        Returns:
            QwenASRProvider instance configured from ModelConfig.

        Raises:
            ImportError: If Qwen ASR dependencies are not installed.
            RuntimeError: If Qwen ASR initialization fails.
        """
        if self._qwen is not None:
            return self._qwen

        # Lazy import to avoid requiring local ASR dependencies when not used
        try:
            from app.services.asr.qwen_asr_provider import QwenASRProvider
        except ImportError as exc:
            raise ImportError(
                "Qwen ASR provider requires additional dependencies. "
                "Install with: pip install 'funasr[qwen]'"
            ) from exc

        # Get configuration from ModelConfig
        model_path = self._qwen_config.get("model_path")
        forced_aligner_path = self._qwen_config.get("forced_aligner_path")
        device = self._qwen_config.get("device", "auto")
        batch_size = int(self._qwen_config.get("batch_size", 1))

        self._qwen = QwenASRProvider(
            model_path=model_path,
            forced_aligner_path=forced_aligner_path,
            device=device,
            batch_size=batch_size,
        )
        return self._qwen

    async def recognize(
        self,
        audio_path: Path,
        video_index: int,
        options: ASROptions | None = None,
        max_retries: int = 3,
    ) -> ASRResult:
        use_volcano = self.volcano_enabled and self.provider in {
            "volcano",
            "volcano_asr",
            "auto",
        }

        if use_volcano:
            last_error = None
            for attempt in range(max_retries):
                try:
                    return await self.volcano.recognize(
                        audio_path=audio_path, video_index=video_index, options=options
                    )
                except VolcanoAsrError as exc:
                    last_error = exc
                    error_msg = str(exc).lower()
                    # 检查是否为并发配额错误
                    is_quota_error = "quota exceeded" in error_msg or "concurrency" in error_msg

                    if is_quota_error and attempt < max_retries - 1:
                        # 并发配额错误，等待后重试
                        wait_time = 2 * (attempt + 1)  # 指数退避: 2s, 4s, 6s
                        logger.warning(
                            "[ASR] Quota exceeded (attempt %d/%d), waiting %ds before retry...",
                            attempt + 1,
                            max_retries,
                            wait_time,
                        )
                        await asyncio.sleep(wait_time)
                    else:
                        # 其他错误或最后一次重试失败
                        raise
                except Exception as exc:
                    # 非VolcanoAsrError，直接抛出或降级
                    if self.fallback_to_local:
                        logger.warning(
                            "[ASR] Volcano failed, falling back to local ASR: %s", exc
                        )
                        return await self._get_funasr().recognize(
                            audio_path=audio_path,
                            video_index=video_index,
                            options=options,
                        )
                    raise RuntimeError(f"volcano asr failed: {exc}") from exc

            # 所有重试都失败了
            if self.fallback_to_local and last_error:
                logger.warning("[ASR] All retries failed, falling back to local ASR")
                return await self._get_funasr().recognize(
                    audio_path=audio_path, video_index=video_index, options=options
                )
            raise RuntimeError(
                f"volcano asr failed after {max_retries} retries: {last_error}"
            ) from last_error

        if self.provider in {"funasr", "local"}:
            return await self._get_funasr().recognize(
                audio_path=audio_path, video_index=video_index, options=options
            )

        if self.provider == "qwen":
            return await self._get_qwen().recognize(
                audio_path=audio_path, video_index=video_index, options=options
            )

        raise RuntimeError(
            "no valid asr provider available; set system.asr.provider to 'volcano', 'funasr', or 'qwen'"
        )

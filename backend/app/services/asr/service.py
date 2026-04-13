from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.core.concurrency_control import ModelType, get_concurrency_controller
from app.core.model_config import ModelConfig
from app.services.asr.base import BaseASRProvider
from app.services.asr.schemas import ASROptions, ASRResult
from app.services.asr.volcano_provider import VolcanoASRProvider, VolcanoAsrError

logger = logging.getLogger(__name__)


class ASRService:
    """Unified ASR service supporting multiple providers.

    Automatically selects provider based on ModelConfig.
    Supports: volcano, qwen, funasr

    For local providers (qwen, funasr), requests are serialized through
    concurrency control to prevent timeout due to resource contention.
    """

    def __init__(self, model_config: ModelConfig | None = None) -> None:
        """Initialize ASRService.

        Args:
            model_config: ModelConfig instance. If None, creates default.
        """
        self._model_config = model_config or ModelConfig()
        self._config = self._model_config.get_asr_config()
        self._provider_name = self._model_config.get_asr_provider()

        # Provider instances (lazy loaded)
        self._volcano: VolcanoASRProvider | None = None
        self._funasr: BaseASRProvider | None = None
        self._qwen: BaseASRProvider | None = None

        # Get provider configurations
        providers = self._model_config.get_full_config().get("asr", {}).get("providers", {})
        self._qwen_config = providers.get("qwen", {})
        self._volcano_enabled = bool(providers.get("volcano", {}).get("enabled", False))

        # Initialize concurrency controller
        concurrency_config = self._model_config.get_concurrency_config()
        self._concurrency_controller = get_concurrency_controller(
            cross_type_sequential=concurrency_config.get("cross_type_sequential", False)
        )

    def _get_volcano(self) -> VolcanoASRProvider:
        """Get or initialize Volcano ASR provider."""
        if self._volcano is not None:
            return self._volcano

        volcano_cfg = self._model_config.get_full_config().get("asr", {}).get("providers", {}).get("volcano", {})
        self._volcano = VolcanoASRProvider(volcano_cfg)
        return self._volcano

    def _get_funasr(self) -> BaseASRProvider:
        """Get or initialize FunASR provider."""
        if self._funasr is not None:
            return self._funasr

        # Lazy import avoids requiring local ASR dependencies when not used.
        from app.services.asr.funasr_provider import FunASRProvider

        self._funasr = FunASRProvider(
            model_name=self._config.get("model", "paraformer-zh"),
            punc_model=self._config.get("punc_model", "ct-punc"),
        )
        return self._funasr

    def _get_qwen(self) -> BaseASRProvider:
        """Get or initialize Qwen local ASR provider."""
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
        """Recognize speech from audio file.

        Args:
            audio_path: Path to the audio file
            video_index: Index of the video being processed
            options: Optional ASR options
            max_retries: Maximum number of retries for failed attempts

        Returns:
            ASRResult containing the recognition results
        """
        use_volcano = self._volcano_enabled and self._provider_name in {
            "volcano",
            "volcano_asr",
            "auto",
        }

        if use_volcano:
            return await self._recognize_with_volcano(
                audio_path, video_index, options, max_retries
            )

        if self._provider_name in {"funasr", "local"}:
            # Use concurrency control for local providers
            async with await self._concurrency_controller.acquire(
                ModelType.ASR,
                "funasr",
                task_info=f"recognize_video_{video_index}",
            ):
                return await self._get_funasr().recognize(
                    audio_path=audio_path, video_index=video_index, options=options
                )

        if self._provider_name == "qwen":
            # Use concurrency control for local providers
            async with await self._concurrency_controller.acquire(
                ModelType.ASR,
                "qwen",
                task_info=f"recognize_video_{video_index}",
            ):
                return await self._get_qwen().recognize(
                    audio_path=audio_path, video_index=video_index, options=options
                )

        raise RuntimeError(
            "no valid asr provider available; set system.asr.provider to 'volcano', 'funasr', or 'qwen'"
        )

    async def _recognize_with_volcano(
        self,
        audio_path: Path,
        video_index: int,
        options: ASROptions | None,
        max_retries: int,
    ) -> ASRResult:
        """Recognize using Volcano provider with fallback support."""
        last_error = None
        fallback_to_local = bool(self._qwen_config.get("fallback_to_local", False))

        for attempt in range(max_retries):
            try:
                return await self._get_volcano().recognize(
                    audio_path=audio_path, video_index=video_index, options=options
                )
            except VolcanoAsrError as exc:
                last_error = exc
                error_msg = str(exc).lower()
                is_quota_error = "quota exceeded" in error_msg or "concurrency" in error_msg

                if is_quota_error and attempt < max_retries - 1:
                    wait_time = 2 * (attempt + 1)
                    logger.warning(
                        "[ASR] Quota exceeded (attempt %d/%d), waiting %ds before retry...",
                        attempt + 1,
                        max_retries,
                        wait_time,
                    )
                    await asyncio.sleep(wait_time)
                else:
                    raise
            except (ConnectionError, ConnectionResetError, ConnectionAbortedError, ConnectionRefusedError) as exc:
                # Network errors should be retried
                last_error = exc
                if attempt < max_retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    logger.warning(
                        "[ASR] Connection error (attempt %d/%d), retrying in %ds: %s",
                        attempt + 1,
                        max_retries,
                        wait_time,
                        exc,
                    )
                    await asyncio.sleep(wait_time)
                else:
                    # All retries exhausted, try fallback
                    if fallback_to_local:
                        logger.warning("[ASR] Connection failed, falling back to local ASR: %s", exc)
                        return await self._get_funasr().recognize(
                            audio_path=audio_path,
                            video_index=video_index,
                            options=options,
                        )
                    raise RuntimeError(f"volcano asr connection failed: {exc}") from exc
            except Exception as exc:
                if fallback_to_local:
                    logger.warning(
                        "[ASR] Volcano failed, falling back to local ASR: %s", exc
                    )
                    return await self._get_funasr().recognize(
                        audio_path=audio_path,
                        video_index=video_index,
                        options=options,
                    )
                raise RuntimeError(f"volcano asr failed: {exc}") from exc

        # All retries failed
        if fallback_to_local and last_error:
            logger.warning("[ASR] All retries failed, falling back to local ASR")
            return await self._get_funasr().recognize(
                audio_path=audio_path, video_index=video_index, options=options
            )

        raise RuntimeError(
            f"volcano asr failed after {max_retries} retries: {last_error}"
        )

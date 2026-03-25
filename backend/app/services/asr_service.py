from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app.services.asr.schemas import ASROptions, ASRResult
from app.services.asr.volcano_provider import VolcanoASRProvider, VolcanoAsrError

logger = logging.getLogger(__name__)


class ASRService:
    def __init__(self, llm_config: dict[str, Any], system_config: dict[str, Any]) -> None:
        asr_cfg = system_config.get("asr", {})
        self.asr_cfg = asr_cfg
        self.provider = str(asr_cfg.get("provider", "funasr")).lower()
        self.fallback_to_local = bool(asr_cfg.get("fallback_to_local", False))

        self._funasr = None
        volcano_cfg = llm_config.get("providers", {}).get("volcano_asr", {})
        self.volcano = VolcanoASRProvider(volcano_cfg)
        self.volcano_enabled = bool(volcano_cfg.get("enabled", False))

    def _get_funasr(self):
        if self._funasr is not None:
            return self._funasr
        # Lazy import avoids requiring local ASR dependencies when not used.
        from app.services.asr.funasr_provider import FunASRProvider

        self._funasr = FunASRProvider(
            model_name=self.asr_cfg.get("model", "paraformer-zh"),
            punc_model=self.asr_cfg.get("punc_model", "ct-punc"),
        )
        return self._funasr

    async def recognize(
        self,
        audio_path: Path,
        video_index: int,
        options: ASROptions | None = None,
        max_retries: int = 3,
    ) -> ASRResult:
        use_volcano = self.volcano_enabled and self.provider in {"volcano", "volcano_asr", "auto"}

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
                            attempt + 1, max_retries, wait_time
                        )
                        await asyncio.sleep(wait_time)
                    else:
                        # 其他错误或最后一次重试失败
                        raise
                except Exception as exc:
                    # 非VolcanoAsrError，直接抛出或降级
                    if self.fallback_to_local:
                        logger.warning("[ASR] Volcano failed, falling back to local ASR: %s", exc)
                        return await self._get_funasr().recognize(
                            audio_path=audio_path, video_index=video_index, options=options
                        )
                    raise RuntimeError(f"volcano asr failed: {exc}") from exc
            
            # 所有重试都失败了
            if self.fallback_to_local and last_error:
                logger.warning("[ASR] All retries failed, falling back to local ASR")
                return await self._get_funasr().recognize(
                    audio_path=audio_path, video_index=video_index, options=options
                )
            raise RuntimeError(f"volcano asr failed after {max_retries} retries: {last_error}") from last_error

        if self.provider in {"funasr", "local"}:
            return await self._get_funasr().recognize(audio_path=audio_path, video_index=video_index, options=options)

        raise RuntimeError(
            "no valid asr provider available; set system.asr.provider to 'volcano' or 'funasr'"
        )

"""Vibe processor - single LLM call for sorting, correction, and chapters."""

from __future__ import annotations

import logging
from typing import Any

from app.config import load_prompt_template, load_transition_config
from app.services.llm import LLMService
from app.services.vibe.post_processor import PostProcessor
from app.services.vibe.fallback import FallbackBuilder
from app.utils.llm_json_compressor_v2 import compress_for_llm
from app.utils.prompt_builder import build_prompt
from app.utils.text_utils import split_script_paragraphs

logger = logging.getLogger(__name__)


class VibeProcessor:
    """Vibe mode: single LLM request for sorting + correction + chapters."""

    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service
        self.post_processor = PostProcessor()
        self.fallback = FallbackBuilder()

    async def process(
        self,
        script: str,
        utterances_by_video: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute vibe mode processing.

        Args:
            script: Reference script
            utterances_by_video: ASR utterances grouped by video

        Returns:
            Dict with segment_sorting, correction, chapters
        """
        paragraphs = split_script_paragraphs(script)

        if not utterances_by_video:
            return self.fallback.create_empty_result(paragraphs)

        # Build ASR segments data
        asr_segments = [
            {"video_index": item.get("video_index"), "merged_text": item.get("merged_text", "")}
            for item in utterances_by_video
        ]

        # Load vibe prompt
        vibe_prompt = load_prompt_template("vibe_prompt.json")
        transition_config = load_transition_config()

        # Compress data to reduce token usage
        compressed_asr = compress_for_llm(asr_segments, context="vibe_asr")

        # Build prompt
        system_prompt, user_prompt, response_format = build_prompt(
            vibe_prompt,
            script_paragraphs=paragraphs,
            asr_segments=compressed_asr,
            json_schema=vibe_prompt.get("json_schema", {}),
        )

        logger.info("[VibeProcessor] Starting single LLM call for sorting+correction+chapters")

        try:
            # Single LLM call
            llm_result = await self.llm_service.chat_json(
                system_prompt,
                user_prompt,
                response_format=response_format,
            )

            # Parse results
            segment_sorting = llm_result.get("segment_sorting", {})
            correction = llm_result.get("correction", {})
            chapters = llm_result.get("chapters", {})

            # Post-process to ensure data format
            processed_result = self.post_processor.process(
                segment_sorting, correction, chapters, utterances_by_video, paragraphs, script
            )

            logger.info(
                "[VibeProcessor] Completed: mappings=%d, sentences=%d, chapters=%d",
                len(processed_result.get("segment_sorting", {}).get("mappings", [])),
                sum(len(v.get("sentences", [])) for v in processed_result.get("correction", {}).get("utterances_by_video", [])),
                processed_result.get("chapters", {}).get("total_chapters", 0),
            )

            return processed_result

        except Exception as e:
            logger.exception("[VibeProcessor] LLM processing failed: %s", e)
            return self.fallback.create_fallback_result(utterances_by_video, paragraphs, script)

from __future__ import annotations

import logging
from difflib import SequenceMatcher
from typing import Any

from app.config import load_prompt_template
from app.services.llm_service import LLMService
from app.utils.prompt_builder import build_prompt
from app.utils.text_utils import split_script_paragraphs


logger = logging.getLogger(__name__)


class SegmentSortingService:
    """Sort ASR video chunks to script paragraph order using LLM with local fallback."""

    MIN_ACCEPTED_LLM_SCORE = 0.35

    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service

    @staticmethod
    def _local_match_index_unused(text: str, paragraphs: list[str], used_indexes: set[int]) -> int:
        """Find best local paragraph index while preferring unused indexes."""
        if not paragraphs:
            return 0

        scored = [
            (i, SequenceMatcher(None, text, paragraph).ratio())
            for i, paragraph in enumerate(paragraphs)
        ]
        scored.sort(key=lambda x: x[1], reverse=True)

        for i, _ in scored:
            if i not in used_indexes:
                return i

        return scored[0][0]

    @staticmethod
    def _local_match_index(text: str, paragraphs: list[str]) -> int:
        if not paragraphs:
            return 0
        best_index = 0
        best_score = -1.0
        for i, paragraph in enumerate(paragraphs):
            score = SequenceMatcher(None, text, paragraph).ratio()
            if score > best_score:
                best_score = score
                best_index = i
        return best_index

    async def sort_segments(
        self,
        script: str,
        utterances_by_video: list[dict[str, Any]],
    ) -> dict[str, Any]:
        paragraphs = split_script_paragraphs(script)
        if not utterances_by_video:
            return {
                "paragraphs": paragraphs,
                "mappings": [],
                "sorted_utterances_by_video": [],
            }

        # Identity fallback seed.
        fallback_items: list[dict[str, Any]] = []
        for idx, item in enumerate(utterances_by_video):
            paragraph_index = idx if idx < len(paragraphs) else self._local_match_index(item.get("merged_text", ""), paragraphs)
            fallback_items.append(
                {
                    **item,
                    "paragraph_index": paragraph_index,
                    "matched_script_paragraph": paragraphs[paragraph_index] if paragraphs and paragraph_index < len(paragraphs) else "",
                    "sorting_source": "fallback",
                    "input_order": idx,
                }
            )

        if not paragraphs:
            fallback_items.sort(key=lambda x: x.get("input_order", 0))
            return {
                "paragraphs": paragraphs,
                "mappings": [
                    {
                        "video_index": item.get("video_index"),
                        "paragraph_index": item.get("paragraph_index", 0),
                        "matched_paragraph": item.get("matched_script_paragraph", ""),
                        "score": 0.0,
                        "source": "fallback",
                        "asr_text": item.get("merged_text", ""),
                    }
                    for item in fallback_items
                ],
                "sorted_utterances_by_video": fallback_items,
            }

        try:
            prompt = load_prompt_template("segment_sorting_prompt.json")
            llm_segments = [
                {
                    "video_index": item.get("video_index"),
                    "merged_text": item.get("merged_text", ""),
                }
                for item in utterances_by_video
            ]
            system_prompt, user_prompt, response_format = build_prompt(
                prompt,
                script_paragraphs=paragraphs,
                asr_segments=llm_segments,
                json_schema=prompt.get("json_schema", {}),
            )
            llm_data = await self.llm_service.chat_json(
                system_prompt,
                user_prompt,
                response_format=response_format,
            )
            mappings = llm_data.get("mappings", []) or []
        except Exception:
            logger.exception("segment sorting by llm failed, fallback to local ordering")
            mappings = []

        mapping_by_video: dict[int, dict[str, Any]] = {}
        for m in mappings:
            try:
                v_idx = int(m.get("video_index"))
                p_idx = int(m.get("paragraph_index"))
            except (TypeError, ValueError):
                continue
            if v_idx < 0:
                continue
            if p_idx < 0 or p_idx >= len(paragraphs):
                continue
            mapping_by_video[v_idx] = {
                "paragraph_index": p_idx,
                "matched_paragraph": m.get("matched_paragraph") or paragraphs[p_idx],
                "score": float(m.get("score", 0.0) or 0.0),
                "source": "llm",
            }

        sorted_items: list[dict[str, Any]] = []
        output_mappings: list[dict[str, Any]] = []
        used_paragraph_indexes: set[int] = set()
        multi_video_mode = len(utterances_by_video) > 1

        for idx, item in enumerate(utterances_by_video):
            video_index = int(item.get("video_index", idx))
            llm_match = mapping_by_video.get(video_index)
            llm_accepted = False

            if llm_match:
                paragraph_index = llm_match["paragraph_index"]
                matched_paragraph = llm_match["matched_paragraph"]
                score = llm_match["score"]
                source = llm_match["source"]

                if score < self.MIN_ACCEPTED_LLM_SCORE:
                    llm_accepted = False
                elif multi_video_mode and paragraph_index in used_paragraph_indexes:
                    llm_accepted = False
                else:
                    llm_accepted = True
            else:
                paragraph_index = 0
                matched_paragraph = ""
                score = 0.0
                source = "local_fallback"

            if not llm_accepted:
                if multi_video_mode:
                    paragraph_index = self._local_match_index_unused(
                        item.get("merged_text", ""),
                        paragraphs,
                        used_paragraph_indexes,
                    )
                else:
                    paragraph_index = self._local_match_index(item.get("merged_text", ""), paragraphs)
                matched_paragraph = paragraphs[paragraph_index]
                score = 0.0
                source = "local_fallback"

            used_paragraph_indexes.add(paragraph_index)

            sorted_items.append(
                {
                    **item,
                    "paragraph_index": paragraph_index,
                    "matched_script_paragraph": matched_paragraph,
                    "sorting_source": source,
                    "input_order": idx,
                }
            )
            output_mappings.append(
                {
                    "video_index": video_index,
                    "paragraph_index": paragraph_index,
                    "matched_paragraph": matched_paragraph,
                    "score": score,
                    "source": source,
                    "asr_text": item.get("merged_text", ""),
                }
            )

        sorted_items.sort(key=lambda x: (x.get("paragraph_index", 0), x.get("input_order", 0)))

        return {
            "paragraphs": paragraphs,
            "mappings": output_mappings,
            "sorted_utterances_by_video": sorted_items,
        }

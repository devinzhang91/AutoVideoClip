"""Post-processor for vibe mode results."""

from __future__ import annotations

import logging
import re
from typing import Any

from app.utils.text_utils import is_low_sentence_coverage

logger = logging.getLogger(__name__)

MIN_CORRECTION_TEXT_COVERAGE = 0.6


class PostProcessor:
    """Post-process LLM results to ensure data integrity."""

    def process(
        self,
        segment_sorting: dict,
        correction: dict,
        chapters: dict,
        original_utterances: list[dict],
        paragraphs: list[str],
        script: str,
    ) -> dict[str, Any]:
        """Post-process all results."""
        # Process segment sorting
        mappings = segment_sorting.get("mappings", [])
        if not mappings:
            mappings = self._create_default_mappings(original_utterances, paragraphs)

        # Build video index to paragraph mapping
        mapping_by_video = self._build_mapping_by_video(mappings, paragraphs)

        # Process correction
        utterances_by_video = correction.get("utterances_by_video", [])
        if not utterances_by_video:
            utterances_by_video = self._create_basic_utterances(original_utterances)

        # Guard against low coverage
        utterances_by_video = self._guard_coverage(utterances_by_video, original_utterances)

        # Ensure sentence fields
        utterances_by_video = self._ensure_sentence_fields(utterances_by_video)

        # Build sorted utterances
        sorted_utterances = self._build_sorted_utterances(
            original_utterances, utterances_by_video, mapping_by_video
        )

        # Build corrected script
        corrected_script = self._build_corrected_script(sorted_utterances, script)

        # Process chapters
        chapters = self._ensure_chapters(chapters, utterances_by_video)

        return {
            "segment_sorting": {
                "paragraphs": paragraphs,
                "mappings": mappings,
                "sorted_utterances_by_video": sorted_utterances,
            },
            "correction": {
                "corrected_script": corrected_script,
                "utterances_by_video": utterances_by_video,
            },
            "chapters": chapters,
        }

    def _create_default_mappings(
        self, original_utterances: list[dict], paragraphs: list[str]
    ) -> list[dict]:
        """Create default mappings when LLM returns none."""
        return [
            {
                "video_index": item.get("video_index", i),
                "paragraph_index": min(i, len(paragraphs) - 1) if paragraphs else 0,
                "matched_paragraph": paragraphs[min(i, len(paragraphs) - 1)] if paragraphs else "",
                "score": 0.5,
            }
            for i, item in enumerate(original_utterances)
        ]

    def _build_mapping_by_video(
        self, mappings: list[dict], paragraphs: list[str]
    ) -> dict[int, dict]:
        """Build mapping lookup by video index."""
        mapping_by_video = {}
        for m in mappings:
            try:
                v_idx = int(m.get("video_index"))
                p_idx = int(m.get("paragraph_index", 0))
                mapping_by_video[v_idx] = {
                    "paragraph_index": p_idx,
                    "matched_paragraph": m.get("matched_paragraph")
                    or (paragraphs[p_idx] if p_idx < len(paragraphs) else ""),
                    "score": float(m.get("score", 0.5)),
                }
            except (TypeError, ValueError):
                continue
        return mapping_by_video

    def _create_basic_utterances(self, original_utterances: list[dict]) -> list[dict]:
        """Create basic utterances structure."""
        result = []
        for item in original_utterances:
            video_index = item.get("video_index", 0)
            merged_text = str(item.get("merged_text", ""))

            if not merged_text.strip():
                result.append({
                    "video_index": video_index,
                    "merged_text": merged_text,
                    "corrected_merged_text": merged_text,
                    "sentences": [],
                })
                continue

            # Smart sentence splitting
            split_pattern = r'(?<=[。！？；\n])'
            parts = [p.strip() for p in re.split(split_pattern, merged_text) if p.strip()]

            sentences = []
            for sentence_index, part in enumerate(parts):
                sentences.append({
                    "id": f"{video_index}-{sentence_index}",
                    "video_index": video_index,
                    "sentence_index": sentence_index,
                    "original_text": part,
                    "corrected_text": part,
                    "marks": [],
                })

            if not sentences:
                sentences.append({
                    "id": f"{video_index}-0",
                    "video_index": video_index,
                    "sentence_index": 0,
                    "original_text": merged_text,
                    "corrected_text": merged_text,
                    "marks": [],
                })

            result.append({
                "video_index": video_index,
                "merged_text": merged_text,
                "corrected_merged_text": merged_text,
                "sentences": sentences,
            })

        return result

    def _guard_coverage(
        self, utterances_by_video: list[dict], original_utterances: list[dict]
    ) -> list[dict]:
        """Guard against low sentence coverage."""
        from app.services.vibe.fallback import build_passthrough_correction_item

        source_by_video = {}
        for i, item in enumerate(original_utterances):
            raw_video_index = item.get("video_index", i)
            try:
                source_by_video[int(raw_video_index)] = item
            except (TypeError, ValueError):
                continue

        guarded = []
        for video_item in utterances_by_video:
            raw_video_index = video_item.get("video_index", 0)
            try:
                video_index = int(raw_video_index)
            except (TypeError, ValueError):
                video_index = 0

            source_item = source_by_video.get(video_index, {})
            expected_count = len(source_item.get("utterances", []) or []) if isinstance(source_item, dict) else 0
            actual_count = len(video_item.get("sentences", []) or [])

            if is_low_sentence_coverage(expected_count, actual_count) or self._has_low_text_coverage(video_item):
                guarded.append(
                    build_passthrough_correction_item(
                        source_item=source_item,
                        corrected_merged_text=str(video_item.get("corrected_merged_text", "") or ""),
                    )
                )
                logger.warning(
                    "[PostProcessor] Low correction coverage, fallback to ASR passthrough: video=%s expected=%d actual=%d",
                    video_index, expected_count, actual_count
                )
            else:
                guarded.append(video_item)

        return guarded

    def _has_low_text_coverage(self, video_item: dict) -> bool:
        """Check if sentence text coverage is too low."""
        reference_text = str(
            video_item.get("corrected_merged_text", "")
            or video_item.get("merged_text", "")
            or ""
        )
        normalized_reference = "".join(reference_text.split())
        if not normalized_reference:
            return False

        sentence_text = "".join(
            str(sentence.get("corrected_text", "") or sentence.get("original_text", "") or "")
            for sentence in (video_item.get("sentences", []) or [])
            if isinstance(sentence, dict)
        )
        normalized_sentence_text = "".join(sentence_text.split())
        if not normalized_sentence_text:
            return True

        coverage = len(normalized_sentence_text) / max(1, len(normalized_reference))
        return coverage < MIN_CORRECTION_TEXT_COVERAGE

    def _ensure_sentence_fields(self, utterances_by_video: list[dict]) -> list[dict]:
        """Ensure all sentence fields are present."""
        for video_item in utterances_by_video:
            video_index = int(video_item.get("video_index", -1))

            if "corrected_merged_text" not in video_item:
                video_item["corrected_merged_text"] = video_item.get("merged_text", "")

            for sentence_index, sentence in enumerate(video_item.get("sentences", [])):
                sentence["video_index"] = video_index
                sentence["sentence_index"] = sentence_index

                if not sentence.get("id") or "-" not in str(sentence.get("id", "")):
                    sentence["id"] = f"{video_index}-{sentence_index}"

                if "marks" not in sentence:
                    sentence["marks"] = []

                if "corrected_text" not in sentence:
                    sentence["corrected_text"] = sentence.get("original_text", "")

        return utterances_by_video

    def _build_sorted_utterances(
        self,
        original_utterances: list[dict],
        utterances_by_video: list[dict],
        mapping_by_video: dict[int, dict],
    ) -> list[dict]:
        """Build sorted utterances list."""
        sorted_utterances = []
        for i, item in enumerate(original_utterances):
            video_index = int(item.get("video_index", i))
            mapping = mapping_by_video.get(video_index, {})

            corrected_item = next(
                (u for u in utterances_by_video if u.get("video_index") == video_index),
                None
            )

            sorted_utterances.append({
                **item,
                "paragraph_index": mapping.get("paragraph_index", 0),
                "matched_script_paragraph": mapping.get("matched_paragraph", ""),
                "corrected_merged_text": corrected_item.get("corrected_merged_text", item.get("merged_text", "")) if corrected_item else item.get("merged_text", ""),
                "sentences": corrected_item.get("sentences", []) if corrected_item else [],
                "sorting_source": "vibe_llm",
                "input_order": i,
            })

        sorted_utterances.sort(key=lambda x: (x.get("paragraph_index", 0), x.get("input_order", 0)))
        return sorted_utterances

    def _build_corrected_script(self, sorted_utterances: list[dict], fallback_script: str) -> str:
        """Build corrected script from utterances."""
        corrected_parts = []
        for item in sorted_utterances:
            corrected_text = item.get("corrected_merged_text", "")
            if corrected_text:
                corrected_parts.append(corrected_text)
        return "\n".join(corrected_parts) if corrected_parts else fallback_script

    def _ensure_chapters(self, chapters: dict, utterances_by_video: list[dict]) -> dict:
        """Ensure chapters data is complete."""
        from app.services.vibe.fallback import create_default_chapters, create_default_sentence_marks

        if not chapters.get("chapters"):
            chapters = create_default_chapters(utterances_by_video)

        if not chapters.get("sentence_marks"):
            chapters["sentence_marks"] = create_default_sentence_marks(
                utterances_by_video, chapters.get("chapters", [])
            )

        # Add transition config defaults
        for chapter in chapters.get("chapters", []):
            if "transition_type" not in chapter:
                chapter["transition_type"] = "none"
            if "transition_duration_ms" not in chapter:
                chapter["transition_duration_ms"] = 500

        return chapters

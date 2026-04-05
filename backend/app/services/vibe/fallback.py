"""Fallback builders for vibe mode."""

from __future__ import annotations

from typing import Any


def build_passthrough_correction_item(
    source_item: dict[str, Any],
    corrected_merged_text: str = "",
) -> dict[str, Any]:
    """Build a passthrough correction item when LLM fails."""
    raw_video_index = source_item.get("video_index", -1)
    try:
        video_index = int(raw_video_index)
    except (TypeError, ValueError):
        video_index = -1

    merged_text = str(source_item.get("merged_text", "") or "")
    utterances = source_item.get("utterances", []) or []

    sentences: list[dict[str, Any]] = []
    for utterance in utterances:
        text = str(utterance.get("text", "") or "").strip()
        if not text:
            continue
        sentence_index = len(sentences)
        sentences.append({
            "id": f"{video_index}-{sentence_index}",
            "video_index": video_index,
            "sentence_index": sentence_index,
            "original_text": text,
            "corrected_text": text,
            "marks": [{"type": "fallback_passthrough", "suggestion": "correct"}],
        })

    if not sentences and merged_text.strip():
        sentences.append({
            "id": f"{video_index}-0",
            "video_index": video_index,
            "sentence_index": 0,
            "original_text": merged_text.strip(),
            "corrected_text": merged_text.strip(),
            "marks": [{"type": "fallback_passthrough", "suggestion": "correct"}],
        })

    return {
        "video_index": video_index,
        "merged_text": merged_text,
        "corrected_merged_text": corrected_merged_text or merged_text,
        "sentences": sentences,
    }


def create_default_chapters(utterances_by_video: list[dict]) -> dict:
    """Create default chapters when LLM returns none."""
    all_sentences = []
    for video_item in utterances_by_video:
        for sentence in video_item.get("sentences", []):
            all_sentences.append(sentence)

    if not all_sentences:
        return {
            "total_chapters": 1,
            "chapters": [{
                "index": 0,
                "title": "完整视频",
                "subtitle": "",
                "sentence_id": "",
                "transition_type": "none",
                "transition_duration_ms": 0,
            }],
            "sentence_marks": [],
        }

    first_id = all_sentences[0].get("id", "")

    return {
        "total_chapters": 1,
        "chapters": [{
            "index": 0,
            "title": "完整视频",
            "subtitle": "",
            "text": "",
            "sentence_id": first_id,
            "transition_type": "none",
            "transition_duration_ms": 0,
        }],
        "sentence_marks": [
            {
                "sentence_id": s.get("id"),
                "chapter_index": 0,
                "is_chapter_start": i == 0,
            }
            for i, s in enumerate(all_sentences)
        ],
    }


def create_default_sentence_marks(
    utterances_by_video: list[dict], chapters: list[dict]
) -> list[dict]:
    """Create default sentence marks."""
    all_sentences = []
    for video_item in utterances_by_video:
        for sentence in video_item.get("sentences", []):
            all_sentences.append(sentence)

    if not chapters:
        return [
            {
                "sentence_id": s.get("id"),
                "chapter_index": 0,
                "is_chapter_start": i == 0,
            }
            for i, s in enumerate(all_sentences)
        ]

    marks = []
    current_chapter = 0
    chapter_start_ids = {ch.get("sentence_id"): ch.get("index", i) for i, ch in enumerate(chapters)}

    for i, sentence in enumerate(all_sentences):
        sentence_id = sentence.get("id")
        if sentence_id in chapter_start_ids and i > 0:
            current_chapter = chapter_start_ids[sentence_id]

        marks.append({
            "sentence_id": sentence_id,
            "chapter_index": current_chapter,
            "is_chapter_start": sentence_id == chapters[current_chapter].get("sentence_id")
            if current_chapter < len(chapters) else i == 0,
        })

    return marks


class FallbackBuilder:
    """Build fallback results when LLM fails."""

    @staticmethod
    def create_empty_result(paragraphs: list[str]) -> dict[str, Any]:
        """Create empty result."""
        return {
            "segment_sorting": {
                "paragraphs": paragraphs,
                "mappings": [],
                "sorted_utterances_by_video": [],
            },
            "correction": {
                "corrected_script": "",
                "utterances_by_video": [],
            },
            "chapters": {
                "total_chapters": 0,
                "chapters": [],
                "sentence_marks": [],
            },
        }

    @staticmethod
    def create_fallback_result(
        utterances_by_video: list[dict],
        paragraphs: list[str],
        script: str,
    ) -> dict[str, Any]:
        """Create fallback result when LLM fails."""
        from app.services.vibe.post_processor import PostProcessor

        post_processor = PostProcessor()
        basic_utterances = post_processor._create_basic_utterances(utterances_by_video)

        mappings = [
            {
                "video_index": item.get("video_index", i),
                "paragraph_index": min(i, len(paragraphs) - 1) if paragraphs else 0,
                "matched_paragraph": paragraphs[min(i, len(paragraphs) - 1)] if paragraphs else "",
                "score": 0.5,
            }
            for i, item in enumerate(utterances_by_video)
        ]

        chapters = create_default_chapters(basic_utterances)

        return {
            "segment_sorting": {
                "paragraphs": paragraphs,
                "mappings": mappings,
                "sorted_utterances_by_video": [
                    {
                        **item,
                        "paragraph_index": min(i, len(paragraphs) - 1) if paragraphs else 0,
                        "matched_script_paragraph": paragraphs[min(i, len(paragraphs) - 1)] if paragraphs else "",
                        "corrected_merged_text": item.get("merged_text", ""),
                        "sentences": u.get("sentences", []),
                        "sorting_source": "fallback",
                        "input_order": i,
                    }
                    for i, (item, u) in enumerate(zip(utterances_by_video, basic_utterances))
                ],
            },
            "correction": {
                "corrected_script": script,
                "utterances_by_video": basic_utterances,
            },
            "chapters": chapters,
            "fallback": True,
        }

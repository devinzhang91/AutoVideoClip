"""Scene alignment algorithms for clapperboard."""

from __future__ import annotations

import difflib
import logging
from typing import Any

from app.services.clapperboard.constants import MAX_SCENES_FOR_LLM, MAX_SEGMENTS_FOR_LLM, SCENE_TEXT_TRUNCATE_LEN
from app.utils.text_utils import normalize_text, safe_float

logger = logging.getLogger(__name__)


class SceneAligner:
    """Align scenes with ASR segments."""

    def __init__(self, llm_service: Any | None = None) -> None:
        self.llm_service = llm_service

    def align_fallback(
        self,
        scenes: list[dict[str, Any]],
        ordered_segments: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Fallback alignment using difflib."""
        out: list[dict[str, Any]] = []

        if not ordered_segments:
            # Even split fallback
            total_end = max((safe_float(s.get("end_time", 0.0)) for s in ordered_segments), default=0.0)
            per = total_end / max(1, len(scenes))
            for i, scene in enumerate(scenes):
                start = i * per
                end = (i + 1) * per
                out.append({
                    "scene_id": scene.get("scene_id"),
                    "index": scene.get("index", i + 1),
                    "text": scene.get("text", ""),
                    "start_time": round(start, 3),
                    "end_time": round(end, 3),
                    "duration_ms": round(max(200.0, end - start), 3),
                    "match_score": 0.0,
                    "alignment_source": "fallback_even_split",
                    "aligned_asr_subtitles": [],
                    "aligned_asr_text": "",
                })
            return out

        cursor = 0
        total = len(ordered_segments)

        for i, scene in enumerate(scenes):
            scene_text = str(scene.get("text", ""))
            scene_norm = normalize_text(scene_text)
            remaining_scenes = len(scenes) - i

            if cursor >= total:
                last_end = safe_float(out[-1].get("end_time", 0.0), 0.0) if out else 0.0
                start_time = last_end
                end_time = last_end + 200.0
                score = 0.0
                assigned = []
                source = "segment_exhausted"
            else:
                if i == len(scenes) - 1:
                    end_idx = total - 1
                    score = 1.0
                else:
                    max_end = max(cursor, total - remaining_scenes)
                    best_end = cursor
                    best_score = -1.0
                    agg = ""
                    target = scene_norm[:SCENE_TEXT_TRUNCATE_LEN]

                    for end_idx in range(cursor, min(total - 1, cursor + 14, max_end) + 1):
                        seg_norm = normalize_text(
                            str(
                                ordered_segments[end_idx].get("corrected_text", "")
                                or ordered_segments[end_idx].get("original_text", "")
                                or ordered_segments[end_idx].get("text", "")
                            )
                        )
                        if seg_norm:
                            agg += seg_norm
                        comp = agg[:SCENE_TEXT_TRUNCATE_LEN]

                        if not target or not comp:
                            combined = 0.0
                        else:
                            ratio = difflib.SequenceMatcher(None, target, comp).ratio()
                            coverage = min(1.0, len(comp) / max(1, len(target)))
                            combined = ratio * 0.78 + coverage * 0.22

                        if combined > best_score:
                            best_score = combined
                            best_end = end_idx

                    end_idx = best_end
                    score = max(0.0, best_score)

                assigned = ordered_segments[cursor:end_idx + 1]
                first = assigned[0]
                last = assigned[-1]
                start_time = safe_float(first.get("start_time", 0.0), 0.0)
                end_time = safe_float(last.get("end_time", start_time), start_time)
                if end_time < start_time:
                    end_time = start_time
                cursor = end_idx + 1
                source = "segment_window"

            asr_subtitles = [
                {
                    "id": seg.get("id", ""),
                    "video_index": seg.get("video_index", 0),
                    "start_time": round(safe_float(seg.get("start_time", 0.0), 0.0), 3),
                    "end_time": round(safe_float(seg.get("end_time", 0.0), 0.0), 3),
                    "text": str(seg.get("corrected_text", "") or seg.get("original_text", "") or seg.get("text", "")),
                }
                for seg in assigned
            ]
            aligned_text = " ".join([
                str(x.get("text", "")).strip() for x in asr_subtitles
                if str(x.get("text", "")).strip()
            ])
            duration_ms = max(200.0, end_time - start_time)

            out.append({
                "scene_id": scene.get("scene_id"),
                "text": scene_text,
                "start_time": round(start_time, 3),
                "end_time": round(end_time, 3),
                "duration_ms": round(duration_ms, 3),
                "match_score": round(score, 4),
                "alignment_source": source,
                "aligned_asr_subtitles": asr_subtitles,
                "aligned_asr_text": aligned_text,
            })

        return out

    async def align_with_llm(
        self,
        scenes: list[dict[str, Any]],
        segments: list[dict[str, Any]],
    ) -> list[dict[str, Any]] | None:
        """Align scenes using LLM semantic matching."""
        if not self.llm_service:
            return None

        if len(scenes) > MAX_SCENES_FOR_LLM or len(segments) > MAX_SEGMENTS_FOR_LLM:
            return None

        try:
            from app.config import load_prompt_template
            import json

            alignment_prompt = load_prompt_template("scene_alignment_prompt.json")

            # Prepare compact scene data
            scenes_data = [
                {"index": i + 1, "id": scene.get("scene_id", ""), "text": str(scene.get("text", ""))[:200]}
                for i, scene in enumerate(scenes)
            ]

            # Prepare compact segment data
            segments_data = []
            for seg in segments:
                seg_text = str(
                    seg.get("corrected_text", "")
                    or seg.get("original_text", "")
                    or seg.get("text", "")
                )
                segments_data.append({
                    "id": str(seg.get("id", "")),
                    "start_time": round(safe_float(seg.get("start_time", 0.0)), 3),
                    "end_time": round(safe_float(seg.get("end_time", 0.0)), 3),
                    "text": seg_text[:150],
                })

            system_prompt = alignment_prompt.get("system_prompt", "")
            user_prompt_template = alignment_prompt.get("user_prompt_template", "")
            user_prompt = user_prompt_template.format(
                scene_count=len(scenes_data),
                scenes=json.dumps(scenes_data, ensure_ascii=False, indent=2),
                segment_count=len(segments_data),
                segments=json.dumps(segments_data, ensure_ascii=False, indent=2),
                json_schema=json.dumps(alignment_prompt.get("json_schema", {}), ensure_ascii=False, indent=2),
            )

            response_format = alignment_prompt.get("response_format")

            logger.info(f"Calling LLM for scene alignment: {len(scenes_data)} scenes, {len(segments_data)} segments")
            llm_result = await self.llm_service.chat_json(system_prompt, user_prompt, response_format=response_format)

            alignments = llm_result.get("alignments", [])
            if not alignments:
                logger.warning("LLM returned no alignments")
                return None

            return self._build_from_llm_alignments(scenes, alignments, segments)

        except Exception as e:
            logger.warning(f"LLM alignment failed: {e}")
            return None

    def _build_from_llm_alignments(
        self,
        scenes: list[dict[str, Any]],
        llm_alignments: list[dict],
        all_segments: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Build alignment items from LLM results."""
        out = []
        segment_map = {str(seg.get("id", "")): seg for seg in all_segments}

        for scene in scenes:
            scene_id = str(scene.get("scene_id", ""))
            scene_text = str(scene.get("text", ""))

            # Find matching LLM alignment
            llm_item = next(
                (item for item in llm_alignments if str(item.get("scene_id", "")) == scene_id),
                None
            )

            if llm_item:
                start_time = safe_float(llm_item.get("start_time", 0.0), 0.0)
                end_time = safe_float(llm_item.get("end_time", start_time), start_time)
                if end_time < start_time:
                    end_time = start_time
                score = 1.0
                source = "llm_semantic"
                matched_ids = llm_item.get("matched_segment_ids", [])
                assigned = [segment_map.get(mid) for mid in matched_ids if mid in segment_map]
                assigned = [seg for seg in assigned if seg]
            else:
                start_time = 0.0
                end_time = 1.0
                score = 0.0
                source = "llm_unmatched"
                assigned = []

            asr_subtitles = [
                {
                    "id": seg.get("id", ""),
                    "video_index": seg.get("video_index", 0),
                    "start_time": round(safe_float(seg.get("start_time", 0.0), 0.0), 3),
                    "end_time": round(safe_float(seg.get("end_time", 0.0), 0.0), 3),
                    "text": str(seg.get("corrected_text", "") or seg.get("original_text", "") or seg.get("text", "")),
                }
                for seg in assigned
            ]
            aligned_text = " ".join([
                str(x.get("text", "")).strip() for x in asr_subtitles
                if str(x.get("text", "")).strip()
            ])

            out.append({
                "scene_id": scene_id,
                "text": scene_text,
                "start_time": round(start_time, 3),
                "end_time": round(end_time, 3),
                "duration_ms": round(max(200.0, end_time - start_time), 3),
                "match_score": round(score, 4),
                "alignment_source": source,
                "aligned_asr_subtitles": asr_subtitles,
                "aligned_asr_text": aligned_text,
            })

        return out

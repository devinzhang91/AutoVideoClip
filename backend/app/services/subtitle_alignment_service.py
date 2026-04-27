from __future__ import annotations

import difflib
import json
import logging
from typing import Any

from app.config import load_prompt_template
from app.services.llm import LLMService
from app.utils.llm_json_compressor_v2 import compress_for_llm
from app.utils.prompt_builder import build_prompt
from app.utils.text_utils import normalize_text, safe_float


logger = logging.getLogger(__name__)


class SubtitleAlignmentService:
    def __init__(self, llm_service: LLMService, llm_config: dict[str, Any]) -> None:
        self.llm_service = llm_service
        align_cfg = llm_config.get("subtitle_alignment", {}) if isinstance(llm_config, dict) else {}
        self.strategy = str(align_cfg.get("strategy", "C")).upper()
        self.compare_all = bool(align_cfg.get("compare_all", False))
        self.low_conf_threshold = float(align_cfg.get("low_conf_threshold", 0.72))

    MIN_SEGMENT_DURATION_MS = 100.0
    FALLBACK_SEGMENT_DURATION_MS = 200.0

    def _to_ms(self, value: Any, default: float = 0.0) -> float:
        """Ensure value is in milliseconds (input should already be in ms from ASR)."""
        return safe_float(value, default)

    def _build_timeline(self, utterances: list[dict[str, Any]]) -> list[dict[str, Any]]:
        timeline: list[dict[str, Any]] = []
        for utt in utterances:
            text = str(utt.get("text", ""))
            if not text:
                continue
            utt_start = self._to_ms(utt.get("start_time", 0.0))
            utt_end = self._to_ms(utt.get("end_time", utt_start))
            words = utt.get("words") or []
            if isinstance(words, list) and words:
                for word in words:
                    word_text = str(word.get("text", "") or word.get("word", ""))
                    if not word_text:
                        continue
                    w_start = self._to_ms(word.get("start_time", utt_start))
                    w_end = self._to_ms(word.get("end_time", w_start))
                    if w_end < w_start:
                        w_end = w_start
                    dur = max(1e-6, w_end - w_start)
                    step = dur / max(1, len(word_text))
                    for idx, ch in enumerate(word_text):
                        timeline.append(
                            {
                                "char": ch,
                                "start": w_start + idx * step,
                                "end": w_start + (idx + 1) * step,
                            }
                        )
            else:
                dur = max(1e-6, utt_end - utt_start)
                step = dur / max(1, len(text))
                for idx, ch in enumerate(text):
                    timeline.append(
                        {
                            "char": ch,
                            "start": utt_start + idx * step,
                            "end": utt_start + (idx + 1) * step,
                        }
                    )
        return timeline

    def _build_normalized_stream(self, timeline: list[dict[str, Any]]) -> tuple[str, list[int]]:
        norm_chars: list[str] = []
        norm_to_timeline: list[int] = []
        for idx, item in enumerate(timeline):
            ch = item.get("char", "")
            norm_ch = normalize_text(ch)
            if not norm_ch:
                continue
            norm_chars.append(norm_ch)
            norm_to_timeline.append(idx)
        return "".join(norm_chars), norm_to_timeline

    def _best_fuzzy_window(self, source: str, target: str, min_index: int) -> tuple[int, int, float]:
        if not source or not target or min_index >= len(source):
            return -1, -1, 0.0

        t_len = len(target)
        min_len = max(1, t_len - max(2, t_len // 3))
        max_len = min(len(source) - min_index, t_len + max(3, t_len // 2))

        best_start = -1
        best_end = -1
        best_score = 0.0

        # Limit search span for runtime safety.
        search_limit = min(len(source), min_index + 1500)
        for start in range(min_index, search_limit):
            local_max_len = min(max_len, len(source) - start)
            for w_len in range(min_len, local_max_len + 1):
                end = start + w_len
                cand = source[start:end]
                score = difflib.SequenceMatcher(None, target, cand).ratio()
                if score > best_score:
                    best_score = score
                    best_start = start
                    best_end = end
        return best_start, best_end, best_score

    def _locate_text_window(
        self,
        norm_stream: str,
        norm_target: str,
        cursor: int,
    ) -> tuple[int, int, float]:
        """Locate target in normalized stream, preferring exact match then fuzzy match."""
        if not norm_target:
            return -1, -1, 0.0

        exact_pos = norm_stream.find(norm_target, cursor)
        if exact_pos >= 0:
            return exact_pos, exact_pos + len(norm_target), 1.0

        return self._best_fuzzy_window(norm_stream, norm_target, cursor)

    def _enforce_monotonic_timestamps(self, segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Ensure subtitle timestamps are monotonic within each source video."""
        repaired: list[dict[str, Any]] = []
        prev_end_by_video: dict[int, float] = {}

        for seg in segments:
            current = dict(seg)
            video_index = int(current.get("video_index", 0) or 0)
            prev_end = prev_end_by_video.get(video_index)

            start_time = safe_float(current.get("start_time", 0.0), 0.0)
            end_time = safe_float(current.get("end_time", start_time), start_time)

            if end_time < start_time:
                end_time = start_time

            if prev_end is not None and start_time < prev_end:
                start_time = prev_end

            if end_time - start_time < self.MIN_SEGMENT_DURATION_MS:
                end_time = start_time + self.FALLBACK_SEGMENT_DURATION_MS

            current["start_time"] = round(float(start_time), 3)
            current["end_time"] = round(float(end_time), 3)
            repaired.append(current)
            prev_end_by_video[video_index] = end_time

        return repaired

    def _sanitize_result(self, result: dict[str, Any]) -> dict[str, Any]:
        segments = result.get("segments")
        if isinstance(segments, list):
            result["segments"] = self._enforce_monotonic_timestamps(segments)

        variants = result.get("variants")
        if isinstance(variants, dict):
            for key, variant_segments in list(variants.items()):
                if isinstance(variant_segments, list):
                    variants[key] = self._enforce_monotonic_timestamps(variant_segments)

        return result

    def _align_local_video(
        self,
        video_index: int,
        utterances: list[dict[str, Any]],
        sentences: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        timeline = self._build_timeline(utterances)
        if not timeline:
            return []

        norm_stream, norm_to_timeline = self._build_normalized_stream(timeline)
        if not norm_stream:
            return []

        cursor = 0
        output: list[dict[str, Any]] = []
        prev_end = timeline[0]["start"]
        video_end_time = timeline[-1]["end"] if timeline else prev_end

        for idx, sentence in enumerate(sentences):
            original_text = str(sentence.get("original_text", ""))
            corrected_text = str(sentence.get("corrected_text", ""))
            norm_original = normalize_text(original_text)
            norm_corrected = normalize_text(corrected_text)

            candidate_targets: list[str] = []
            if norm_original:
                candidate_targets.append(norm_original)
            if norm_corrected and norm_corrected != norm_original:
                candidate_targets.append(norm_corrected)

            # 默认使用前一个句子的结束时间作为开始
            start_time = prev_end
            end_time = prev_end
            score = 0.0

            chosen_window: tuple[int, int, float, float, float] | None = None
            fallback_window: tuple[int, int, float, float, float] | None = None

            for norm_target in candidate_targets:
                s_norm, e_norm, cand_score = self._locate_text_window(norm_stream, norm_target, cursor)
                if s_norm < 0 or e_norm <= s_norm:
                    continue

                t_start_idx = norm_to_timeline[s_norm]
                t_end_idx = norm_to_timeline[min(e_norm - 1, len(norm_to_timeline) - 1)]
                cand_start = safe_float(timeline[t_start_idx]["start"], prev_end)
                cand_end = safe_float(timeline[t_end_idx]["end"], cand_start)
                if cand_end < cand_start:
                    cand_end = cand_start

                candidate = (s_norm, e_norm, cand_score, cand_start, cand_end)
                if cand_start >= prev_end:
                    chosen_window = candidate
                    break
                if fallback_window is None:
                    fallback_window = candidate

            active_window = chosen_window or fallback_window
            if active_window is not None:
                _, e_norm, score, start_time, end_time = active_window
                cursor = e_norm
            else:
                # 未找到匹配，分配最小时间片
                end_time = min(start_time + 500, video_end_time)

            # 确保结束时间 >= 开始时间
            if end_time < start_time:
                end_time = start_time + self.FALLBACK_SEGMENT_DURATION_MS

            # 防止时间回退
            if start_time < prev_end:
                start_time = prev_end
                if end_time < start_time:
                    end_time = start_time
            
            # 确保最小持续时间（避免零长度字幕）
            if end_time - start_time < self.MIN_SEGMENT_DURATION_MS:
                end_time = min(start_time + self.FALLBACK_SEGMENT_DURATION_MS, video_end_time)

            prev_end = end_time
            # Ensure id is in format {video_index}-{sentence_index}
            expected_id = f"{video_index}-{idx}"
            sentence_id = sentence.get("id")
            if not sentence_id or sentence_id != expected_id:
                sentence_id = expected_id
            output.append(
                {
                    "id": sentence_id,
                    "video_index": video_index,
                    "sentence_index": idx,
                    "original_text": original_text,
                    "corrected_text": corrected_text,
                    "start_time": round(float(start_time), 3),
                    "end_time": round(float(end_time), 3),
                    "marks": sentence.get("marks", []) or [],
                    "alignment_score": round(float(score), 4),
                    "alignment_source": "local",
                }
            )
        return output

    def align_local(
        self,
        correction_data: dict[str, Any],
        asr_utterances_by_video: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        utt_by_video = {int(v.get("video_index", -1)): v for v in asr_utterances_by_video}
        aligned: list[dict[str, Any]] = []

        for video_item in correction_data.get("utterances_by_video", []) or []:
            video_index = int(video_item.get("video_index", -1))
            sentence_items = video_item.get("sentences", []) or []
            source_utterances = (utt_by_video.get(video_index) or {}).get("utterances", []) or []
            aligned.extend(self._align_local_video(video_index, source_utterances, sentence_items))

        return aligned

    async def align_with_llm(
        self,
        correction_data: dict[str, Any],
        asr_segments: list[dict[str, Any]],
        only_sentence_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        import asyncio
        prompt_cfg = load_prompt_template("alignment_prompt.json")

        seg_by_video: dict[int, list[dict[str, Any]]] = {}
        for seg in asr_segments:
            video_index = int(seg.get("video_index", -1))
            seg_by_video.setdefault(video_index, []).append(
                {
                    "id": seg.get("id", ""),
                    "start_time": safe_float(seg.get("start_time", 0.0)),
                    "end_time": safe_float(seg.get("end_time", 0.0)),
                    "text": seg.get("text", ""),
                }
            )

        async def align_one_video(video_item: dict[str, Any]) -> list[dict[str, Any]]:
            video_index = int(video_item.get("video_index", -1))
            sentences = video_item.get("sentences", []) or []
            if only_sentence_ids is not None:
                sentences = [s for s in sentences if str(s.get("id", "")) in only_sentence_ids]
            if not sentences:
                return []

            lightweight_sentences = [
                {
                    "id": s.get("id", ""),
                    "video_index": video_index,
                    "original_text": s.get("original_text", ""),
                    "corrected_text": s.get("corrected_text", ""),
                    "marks": s.get("marks", []) or [],
                }
                for s in sentences
            ]

            # 压缩数据（移除冗余，不改键名）
            compressed_sentences = compress_for_llm(lightweight_sentences, context="alignment")
            compressed_asr = compress_for_llm(seg_by_video.get(video_index, []), context="alignment")

            system_prompt, user_prompt, response_format = build_prompt(
                prompt_cfg,
                video_index=video_index,
                asr_segments=compressed_asr,
                sentences=compressed_sentences,
                json_schema=prompt_cfg.get("json_schema", {}),
            )
            llm_data = await self.llm_service.chat_json(system_prompt, user_prompt, response_format=response_format)
            results: list[dict[str, Any]] = []
            for item in llm_data.get("segments", []) or []:
                item_id = item.get("id", "")
                # Parse sentence_index from id (format: video_index-sentence_index)
                sentence_index = 0
                try:
                    if "-" in str(item_id):
                        sentence_index = int(str(item_id).split("-")[1])
                except (ValueError, IndexError):
                    pass
                results.append(
                    {
                        "id": item_id,
                        "video_index": int(item.get("video_index", video_index)),
                        "sentence_index": item.get("sentence_index", sentence_index),
                        "original_text": item.get("original_text", ""),
                        "corrected_text": item.get("corrected_text", ""),
                        "start_time": safe_float(item.get("start_time", 0.0)),
                        "end_time": safe_float(item.get("end_time", 0.0)),
                        "marks": item.get("marks", []) or [],
                        "alignment_score": 1.0,
                        "alignment_source": "llm",
                    }
                )
            return results

        # 多视频并行 LLM alignment（在线 API 无并发限制，视频数通常 ≤5）
        video_items = correction_data.get("utterances_by_video", []) or []
        all_results = await asyncio.gather(*(align_one_video(vi) for vi in video_items))
        out: list[dict[str, Any]] = []
        for results in all_results:
            out.extend(results)
        return out

    def merge_hybrid(
        self,
        local_segments: list[dict[str, Any]],
        llm_segments: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        def normalize_llm_time_unit(local_seg: dict[str, Any], llm_seg: dict[str, Any]) -> tuple[float, float]:
            """Normalize LLM time unit to ms when LLM accidentally returns seconds.

            Local alignment operates in milliseconds. If LLM values are roughly 1/1000
            of local values, treat them as seconds and convert to ms.
            """
            local_start = safe_float(local_seg.get("start_time", 0.0))
            local_end = safe_float(local_seg.get("end_time", local_start))
            llm_start = safe_float(llm_seg.get("start_time", 0.0))
            llm_end = safe_float(llm_seg.get("end_time", llm_start))

            if llm_end < llm_start:
                llm_end = llm_start

            # Heuristic: seconds-vs-ms mismatch usually appears near x1000 ratio.
            if local_end > 0 and llm_end > 0:
                ratio = local_end / llm_end
                if 500 <= ratio <= 1500:
                    llm_start *= 1000.0
                    llm_end *= 1000.0
                    logger.debug(
                        "normalize llm time unit for %s: ratio=%.2f, converted sec->ms",
                        str(local_seg.get("id", "")),
                        ratio,
                    )

            return llm_start, llm_end

        llm_by_id = {str(s.get("id", "")): s for s in llm_segments}
        merged: list[dict[str, Any]] = []

        for seg in local_segments:
            seg_id = str(seg.get("id", ""))
            score = float(seg.get("alignment_score", 0.0))
            if score < self.low_conf_threshold and seg_id in llm_by_id:
                llm_seg = llm_by_id[seg_id]
                llm_start, llm_end = normalize_llm_time_unit(seg, llm_seg)
                merged.append(
                    {
                        **seg,
                        "start_time": llm_start,
                        "end_time": llm_end,
                        "alignment_source": "hybrid_llm_override",
                    }
                )
            else:
                merged.append({**seg, "alignment_source": "hybrid_local"})
        return merged

    async def align(
        self,
        correction_data: dict[str, Any],
        asr_utterances_by_video: list[dict[str, Any]],
        asr_segments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Align subtitles using local and/or LLM methods.
        
        Strategy:
        - A: Local alignment only (fastest, no LLM calls)
        - B: LLM alignment only (slow, high accuracy)
        - C: Hybrid - Local first, then LLM only for low-confidence segments (recommended)
        """
        # Step 1: Always perform local alignment first (fast)
        local_segments = self.align_local(correction_data, asr_utterances_by_video)
        result: dict[str, Any] = {
            "strategy": self.strategy,
            "segments": local_segments,
            "variants": {"A": local_segments},
            "llm_calls": 0,  # Track LLM API calls for optimization monitoring
        }

        # Strategy A: Return local results immediately
        if self.strategy == "A":
            return self._sanitize_result(result)

        # Strategy B: Use LLM for all segments
        if self.strategy == "B":
            try:
                llm_segments = await self.align_with_llm(correction_data, asr_segments)
                result["llm_calls"] = len(correction_data.get("utterances_by_video", []))
                result["segments"] = llm_segments or local_segments
                result["variants"]["B"] = llm_segments
            except Exception:
                logger.exception("llm alignment failed, fallback to local alignment")
                result["segments"] = local_segments
            return self._sanitize_result(result)

        # Strategy C: Hybrid approach - Local first, then LLM only for low-confidence
        # Step 2: Identify low-confidence segments
        low_conf_ids = {
            str(seg.get("id", ""))
            for seg in local_segments
            if float(seg.get("alignment_score", 0.0)) < self.low_conf_threshold
        }

        llm_segments: list[dict[str, Any]] = []
        
        if low_conf_ids:
            logger.debug(
                "strategy C: %d/%d low-confidence segments need LLM",
                len(low_conf_ids), len(local_segments)
            )
            try:
                # Step 3: Call LLM only for low-confidence segments
                llm_segments = await self.align_with_llm(
                    correction_data,
                    asr_segments,
                    only_sentence_ids=low_conf_ids,
                )
                result["llm_calls"] = len(
                    set(s.get("video_index") for s in llm_segments if s.get("video_index") is not None)
                )
                logger.debug("strategy C: LLM aligned %d segments", len(llm_segments))
            except Exception:
                logger.exception("llm low-confidence alignment failed, keep local result")
                llm_segments = []
        else:
            logger.debug("strategy C: all segments good, skipping LLM")

        # Step 4: Merge results - use LLM results for low-confidence segments
        hybrid_segments = self.merge_hybrid(local_segments, llm_segments)
        result["segments"] = hybrid_segments
        result["variants"]["C"] = hybrid_segments
        
        # Include B variant for comparison if compare_all is enabled
        if self.compare_all and llm_segments:
            result["variants"]["B"] = llm_segments

        return self._sanitize_result(result)

from __future__ import annotations

import json
import logging
from typing import Any

from app.config import load_prompt_template, load_system_config, load_transition_config
from app.services.llm_service import LLMService
from app.utils.llm_json_compressor_v2 import compress_for_llm
from app.utils.prompt_builder import build_prompt

logger = logging.getLogger(__name__)


class ChapterService:
    """Service for chapter segmentation based on sentences."""
    
    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service

    @staticmethod
    def _segments_from_correction(correction_data: dict[str, Any]) -> list[dict[str, Any]]:
        """Build sentence list from llm_correction output when alignment is not ready."""
        segments: list[dict[str, Any]] = []
        for video_item in correction_data.get("utterances_by_video", []) or []:
            video_index = int(video_item.get("video_index", 0))
            for sentence in video_item.get("sentences", []) or []:
                segments.append(
                    {
                        "id": sentence.get("id"),
                        "video_index": sentence.get("video_index", video_index),
                        "sentence_index": sentence.get("sentence_index"),
                        "original_text": sentence.get("original_text", ""),
                        "corrected_text": sentence.get("corrected_text", ""),
                        # Start/end time is unknown before subtitle alignment.
                        "start_time": None,
                        "end_time": None,
                    }
                )

        # Keep deterministic order for stable LLM input.
        segments.sort(
            key=lambda s: (
                int(s.get("video_index", 0)),
                int(s.get("sentence_index", 0) or 0),
            )
        )
        return segments
    
    async def segment_chapters(
        self,
        correction_data: dict[str, Any],
        alignment_segments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Segment content into chapters based on sentences.
        
        Args:
            correction_data: The llm_correction data containing sentences with correction marks
            alignment_segments: The aligned segments with timestamps from subtitle_alignment.json
        
        Returns:
            Chapter data with sentence marks
        """
        final_script = correction_data.get("corrected_script", "")
        # Prefer aligned segments with timestamps. If unavailable, use sentence list from correction output.
        if alignment_segments:
            segments = alignment_segments
        else:
            segments = self._segments_from_correction(correction_data)
        
        if not segments:
            logger.warning("No segments found for chapter segmentation")
            return {
                "total_chapters": 1,
                "chapters": [{
                    "index": 0,
                    "title": "完整视频",
                    "subtitle": "",
                    "text": final_script,
                    "sentence_id": segments[0].get("id") if segments else "",
                    "transition_type": "none",
                    "transition_duration_ms": 0,
                }],
                "sentence_marks": [
                    {
                        "sentence_id": seg.get("id"),
                        "chapter_index": 0,
                        "is_chapter_start": i == 0,
                    }
                    for i, seg in enumerate(segments)
                ],
            }
        
        # Build sentences info for prompt
        sentences_info = []
        for seg in segments:
            sentences_info.append({
                "id": seg.get("id"),
                "video_index": seg.get("video_index"),
                "sentence_index": seg.get("sentence_index"),
                "text": seg.get("corrected_text") or seg.get("original_text", ""),
                "start_time": seg.get("start_time"),
                "end_time": seg.get("end_time"),
            })
        
        # Load chapter prompt
        chapter_prompt = load_prompt_template("chapter_prompt.json")
        transition_config = load_transition_config()
        
        # 压缩 sentences 数据（移除冗余，不改键名）
        compressed_sentences = compress_for_llm(sentences_info, context="chapter")
        
        ch_system, ch_user, ch_response_format = build_prompt(
            chapter_prompt,
            final_script=final_script,
            sentences_info=compressed_sentences,  # 使用压缩后的数据
            transition_types=transition_config.get("types", {}),
            json_schema=chapter_prompt.get("json_schema", {}),
        )
        
        chapters_data = await self.llm_service.chat_json(
            ch_system, ch_user, response_format=ch_response_format
        )
        
        logger.debug("chapters=%d, sentences=%d", chapters_data.get("total_chapters", 0), len(sentences_info))
        
        return chapters_data
    
    def apply_chapter_marks(
        self,
        correction_data: dict[str, Any],
        chapters_data: dict[str, Any],
        alignment_segments: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Apply chapter marks to segments.
        
        Args:
            correction_data: The llm_correction data
            chapters_data: The chapters data with sentence_marks
            alignment_segments: The aligned segments with timestamps (optional)
        
        Returns:
            Tuple of (updated correction_data, updated alignment_segments) with chapter marks applied
        """
        sentence_marks = chapters_data.get("sentence_marks", [])
        marks_by_id = {m["sentence_id"]: m for m in sentence_marks if "sentence_id" in m}
        
        # Build sorted list of chapter start markers for inferring chapter for unmarked sentences
        chapter_starts = sorted(
            [(m["sentence_id"], m["chapter_index"]) for m in sentence_marks if m.get("is_chapter_start")],
            key=lambda x: x[1]
        )
        
        # Prefer alignment_segments if provided, fallback to correction_data for backward compatibility
        segments = alignment_segments if alignment_segments is not None else correction_data.get("segments", [])
        
        # First pass: apply explicit marks and track which segments have explicit chapter_index
        for seg in segments:
            seg_id = seg.get("id")
            mark = marks_by_id.get(seg_id)
            
            if mark:
                # Add chapter mark to segment's marks
                if "marks" not in seg:
                    seg["marks"] = []
                
                seg["marks"].append({
                    "type": "chapter",
                    "chapter_index": mark.get("chapter_index"),
                    "is_chapter_start": mark.get("is_chapter_start", False),
                })
                
                # Also store at segment level for easy access
                seg["chapter_index"] = mark.get("chapter_index")
        
        # Second pass: infer chapter_index for segments without explicit marks
        # This handles cases where sentence_marks doesn't include all sentences
        for seg in segments:
            if seg.get("chapter_index") is None:
                seg_id = seg.get("id")
                # Find which chapter this segment belongs to based on chapter start positions
                assigned_chapter = 0
                for start_id, chapter_idx in chapter_starts:
                    if seg_id == start_id:
                        assigned_chapter = chapter_idx
                        break
                    # If we haven't reached this segment's chapter start yet, 
                    # we need to determine based on segment order
                
                # Use a simpler approach: find the last chapter start that comes before this segment
                # by comparing segment indices
                seg_idx = None
                for i, s in enumerate(segments):
                    if s.get("id") == seg_id:
                        seg_idx = i
                        break
                
                if seg_idx is not None:
                    # Look backwards to find the nearest segment with a chapter_index
                    for i in range(seg_idx, -1, -1):
                        if segments[i].get("chapter_index") is not None:
                            assigned_chapter = segments[i]["chapter_index"]
                            break
                
                seg["chapter_index"] = assigned_chapter
        
        # Store chapters info in correction_data
        correction_data["chapters"] = chapters_data.get("chapters", [])
        
        logger.debug("chapter marks applied to %d segments", len(segments))
        return correction_data, segments


def detect_and_split_pauses(
    segments: list[dict[str, Any]],
    pause_threshold_ms: float = 800.0,
) -> list[dict[str, Any]]:
    """检测明显的停顿并将片段分割
    
    根据前后两个字幕的时间戳，判断是否有明显的停顿。
    如果有超过阈值的停顿，在后面的片段上添加 pause_before 标记。
    
    Args:
        segments: 按时间排序的片段列表
        pause_threshold_ms: 停顿时间阈值（毫秒），超过此值视为明显停顿
    
    Returns:
        添加了停顿标记的片段列表
    """
    if not segments or len(segments) < 2:
        return segments
    
    result = []
    prev_end_time = None
    prev_video_index = None
    
    for i, seg in enumerate(segments):
        seg_copy = dict(seg)  # 复制避免修改原数据
        start_time = float(seg_copy.get("start_time", 0))
        video_index = int(seg_copy.get("video_index", 0))
        
        # 检查是否与前一个片段有明显停顿
        if prev_end_time is not None and prev_video_index == video_index:
            gap_ms = start_time - prev_end_time
            if gap_ms >= pause_threshold_ms:
                # 标记此片段前面有明显停顿
                seg_copy["pause_before"] = {
                    "gap_ms": gap_ms,
                    "prev_end": prev_end_time,
                    "current_start": start_time,
                }
        
        result.append(seg_copy)
        prev_end_time = float(seg_copy.get("end_time", 0))
        prev_video_index = video_index
    
    return result


def merge_clips_by_chapter(
    segments: list[dict[str, Any]],
    padding_ms: int = 100,
    pause_threshold_ms: float = 800.0,
    safety_margin_ms: float = 100.0,
) -> dict[str, Any]:
    """Merge continuous segments within each chapter into clips.
    
    Chapter boundaries act as hard stops - segments from different chapters
    are never merged together, allowing for transitions between chapters.
    
    新增功能：
    - 根据前后字幕时间戳检测明显停顿
    - 停顿超过阈值的片段会被分割成不同的clip
    - 预留前后安全时间确保剪辑准确
    
    Args:
        segments: List of segments with chapter_index marks (already sorted by paragraph_index)
        padding_ms: Buffer time in milliseconds to add before and after each clip
        pause_threshold_ms: 停顿检测阈值（毫秒），超过此值视为明显停顿并分割片段
        safety_margin_ms: 安全时间（毫秒），剪辑时预留前后片段的安全时间
    
    Returns:
        Clipping data structure
    """
    clips = []
    video_order = []
    chapters_info = {}
    
    if not segments:
        return {
            "total_chapters": 0,
            "chapters": [],
            "video_order": [],
            "clips": [],
            "removed_content": [],
            "merge_config": {
                "padding_ms": padding_ms,
                "pause_threshold_ms": pause_threshold_ms,
                "safety_margin_ms": safety_margin_ms,
                "by_chapter": True,
            },
        }
    
    # 步骤1: 检测明显停顿
    segments_with_pauses = detect_and_split_pauses(segments, pause_threshold_ms)
    
    # Group segments by video_index and chapter_index
    segments_by_video_chapter: dict[tuple[int, int], list[dict[str, Any]]] = {}
    
    for seg in segments_with_pauses:
        video_index = int(seg.get("video_index", 0))
        chapter_index = int(seg.get("chapter_index", 0))
        key = (video_index, chapter_index)
        
        if key not in segments_by_video_chapter:
            segments_by_video_chapter[key] = []
        segments_by_video_chapter[key].append(seg)
        
        if video_index not in video_order:
            video_order.append(video_index)
    
    # 保持 segments 原有的顺序（已由 llm_segment_sorting 按 paragraph_index 排序）
    # 不调用 video_order.sort()，以保留文案顺序而非按 video_index 数字排序
    
    # Process each video
    for video_index in video_order:
        # Get all chapters for this video
        chapters_for_video = set()
        for (v_idx, c_idx), segs in segments_by_video_chapter.items():
            if v_idx == video_index:
                chapters_for_video.add(c_idx)
        
        # Process each chapter in order
        for chapter_index in sorted(chapters_for_video):
            key = (video_index, chapter_index)
            chapter_segments = segments_by_video_chapter.get(key, [])
            
            if not chapter_segments:
                continue
            
            # Sort by start_time
            chapter_segments = sorted(
                chapter_segments,
                key=lambda s: float(s.get("start_time", 0))
            )
            
            # Group continuous non-remove segments within this chapter
            current_group: list[dict[str, Any]] = []
            
            def flush_group():
                if not current_group:
                    return
                
                first_seg = current_group[0]
                last_seg = current_group[-1]
                
                # 计算时间范围：预留安全时间
                # 开始时间 = 第一个字幕开始时间 - padding_ms - safety_margin_ms
                # 结束时间 = 最后一个字幕结束时间 + padding_ms + safety_margin_ms
                raw_start = float(first_seg.get("start_time", 0))
                raw_end = float(last_seg.get("end_time", 0))
                
                start_time = max(0, raw_start - padding_ms - safety_margin_ms)
                end_time = raw_end + padding_ms + safety_margin_ms
                
                texts = [
                    seg.get("corrected_text") or seg.get("original_text", "")
                    for seg in current_group
                ]
                combined_text = " ".join(texts)
                
                source_ids = [s.get("id") for s in current_group]
                
                clip_id = f"clip_v{video_index}_c{chapter_index}_{len(clips)}"
                clip = {
                    "id": clip_id,
                    "video_index": video_index,
                    "chapter_index": chapter_index,
                    "source_segments": source_ids,
                    "time_range": {
                        "start": start_time,
                        "end": end_time,
                    },
                    "text": combined_text,
                    "type": "content",
                    "reason": f"chapter {chapter_index}, merged {len(current_group)} sentences",
                }
                clips.append(clip)
                current_group.clear()
            
            # Process segments in this chapter
            for segment in chapter_segments:
                marks = segment.get("marks", [])
                has_remove = any(
                    m.get("suggestion") == "remove" 
                    for m in marks 
                    if isinstance(m, dict)
                )
                
                # 检查是否有明显停顿标记
                has_pause_before = segment.get("pause_before") is not None
                
                if has_remove:
                    flush_group()
                elif has_pause_before and current_group:
                    # 有明显停顿，先刷新当前组，再开始新组
                    flush_group()
                    current_group.append(segment)
                else:
                    current_group.append(segment)
            
            flush_group()
    
    # Collect removed content
    removed_content = []
    for seg in segments:
        marks = seg.get("marks", [])
        has_remove = any(
            m.get("suggestion") == "remove"
            for m in marks
            if isinstance(m, dict)
        )
        if has_remove:
            removed_content.append({
                "source_segments": [seg.get("id")],
                "time_range": {
                    "video_index": seg.get("video_index"),
                    "start": seg.get("start_time"),
                    "end": seg.get("end_time"),
                },
                "text": seg.get("corrected_text") or seg.get("original_text", ""),
                "reason": "marked for removal",
            })
    
    return {
        "video_order": video_order,
        "clips": clips,
        "removed_content": removed_content,
        "merge_config": {
            "padding_ms": padding_ms,
            "pause_threshold_ms": pause_threshold_ms,
            "safety_margin_ms": safety_margin_ms,
            "by_chapter": True,
        },
    }

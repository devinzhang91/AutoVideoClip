from __future__ import annotations

import json
import logging
from typing import Any, Literal

from app.config import load_prompt_template
from app.services.llm_service import LLMService
from app.utils.llm_json_compressor_v2 import compress_sentences_for_llm, compress_for_llm
from app.utils.prompt_builder import build_prompt

logger = logging.getLogger(__name__)

# 编辑策略类型
EditingStrategy = Literal["none", "optimize", "condense"]


class SmartEditingService:
    """Service for intelligent content editing based on sentences."""
    
    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service
    
    async def edit_content(
        self,
        correction_data: dict[str, Any],
        strategy: EditingStrategy,
    ) -> dict[str, Any]:
        """Edit content based on the specified strategy.
        
        Args:
            correction_data: The llm_correction data containing sentences
            strategy: The editing strategy - "none", "optimize", or "condense"
            
        Returns:
            Editing result with sentence marks and edited script
        """
        # 如果不使用智能剪辑，直接返回原始数据
        if strategy == "none":
            return self._create_noop_result(correction_data)
        
        # 提取数据
        corrected_script = correction_data.get("corrected_script", "")
        utterances_by_video = correction_data.get("utterances_by_video", [])
        
        # 构建sentences列表
        sentences_info = []
        for video_item in utterances_by_video:
            video_index = video_item.get("video_index", 0)
            for sentence in video_item.get("sentences", []):
                sentences_info.append({
                    "id": sentence.get("id"),
                    "video_index": video_index,
                    "sentence_index": sentence.get("sentence_index"),
                    "text": sentence.get("corrected_text") or sentence.get("original_text", ""),
                })
        
        if not sentences_info:
            logger.warning("No sentences found for smart editing")
            return self._create_noop_result(correction_data)
        
        # 根据策略设置描述
        strategy_descriptions = {
            "optimize": "优化 - 删除冗余重复内容，保持内容完整性",
            "condense": "精简 - 严格控制500字以内，保留核心观点",
        }
        editing_strategy_desc = strategy_descriptions.get(strategy, strategy)
        
        # 加载prompt模板
        prompt_template = load_prompt_template("smart_editing_prompt.json")
        
        # 压缩 sentences 数据（移除冗余，不改键名）
        compressed_sentences = compress_sentences_for_llm(sentences_info)
        
        system_prompt, user_prompt, response_format = build_prompt(
            prompt_template,
            editing_strategy=editing_strategy_desc,
            corrected_script=corrected_script,
            sentences_info=compressed_sentences,  # 使用压缩后的数据
            json_schema=prompt_template.get("json_schema", {}),
        )
        
        logger.info("Starting smart editing with strategy: %s, sentences: %d", 
                    strategy, len(sentences_info))
        
        # 调用LLM进行智能剪辑
        editing_data = await self.llm_service.chat_json(
            system_prompt, user_prompt, response_format=response_format
        )
        
        # 验证并补充数据
        editing_data = self._validate_and_fill_result(
            editing_data, correction_data, strategy
        )
        
        logger.info("Smart editing completed: kept=%d, removed=%d, ratio=%.2f%%",
                    editing_data["edited_stats"]["kept_sentences"],
                    editing_data["edited_stats"]["removed_sentences"],
                    editing_data["edited_stats"]["removal_ratio"] * 100)
        
        return editing_data
    
    def _create_noop_result(self, correction_data: dict[str, Any]) -> dict[str, Any]:
        """Create a no-op result when strategy is 'none'."""
        utterances_by_video = correction_data.get("utterances_by_video", [])
        sentences_info = []
        total_chars = 0
        
        for video_item in utterances_by_video:
            for sentence in video_item.get("sentences", []):
                text = sentence.get("corrected_text") or sentence.get("original_text", "")
                sentences_info.append({
                    "id": sentence.get("id"),
                    "suggestion": "keep",
                    "reason": "",
                })
                total_chars += len(text)
        
        total_sentences = len(sentences_info)
        
        return {
            "editing_strategy": "none",
            "original_stats": {
                "total_sentences": total_sentences,
                "total_chars": total_chars,
            },
            "edited_stats": {
                "kept_sentences": total_sentences,
                "removed_sentences": 0,
                "total_chars": total_chars,
                "removal_ratio": 0.0,
            },
            "edited_script": correction_data.get("corrected_script", ""),
            "sentence_marks": sentences_info,
        }
    
    def _validate_and_fill_result(
        self,
        editing_data: dict[str, Any],
        correction_data: dict[str, Any],
        strategy: EditingStrategy,
    ) -> dict[str, Any]:
        """Validate and fill missing data in editing result."""
        utterances_by_video = correction_data.get("utterances_by_video", [])
        
        # 收集所有sentence IDs
        all_sentence_ids = set()
        for video_item in utterances_by_video:
            for sentence in video_item.get("sentences", []):
                all_sentence_ids.add(sentence.get("id"))
        
        # 确保 editing_strategy 被设置
        editing_data["editing_strategy"] = strategy
        
        # 确保所有sentence都有标记
        sentence_marks = editing_data.get("sentence_marks", [])
        marked_ids = {m.get("sentence_id") for m in sentence_marks}
        
        # 为未标记的sentence添加默认标记
        for sentence_id in all_sentence_ids:
            if sentence_id not in marked_ids:
                sentence_marks.append({
                    "sentence_id": sentence_id,
                    "suggestion": "keep",
                    "reason": "",
                })
        
        editing_data["sentence_marks"] = sentence_marks
        
        # 重新计算统计信息
        total = len(sentence_marks)
        removed = sum(1 for m in sentence_marks if m.get("suggestion") == "remove")
        kept = total - removed
        
        editing_data["edited_stats"] = {
            "kept_sentences": kept,
            "removed_sentences": removed,
            "total_chars": len(editing_data.get("edited_script", "")),
            "removal_ratio": removed / total if total > 0 else 0.0,
        }
        
        editing_data["original_stats"] = editing_data.get("original_stats", {
            "total_sentences": total,
            "total_chars": len(correction_data.get("corrected_script", "")),
        })
        
        return editing_data
    
    def apply_editing_marks(
        self,
        correction_data: dict[str, Any],
        editing_data: dict[str, Any],
        alignment_segments: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
        """Apply editing marks to correction data and optionally to alignment segments.
        
        Args:
            correction_data: The original correction data
            editing_data: The editing result with sentence marks
            alignment_segments: Optional alignment segments to also apply marks to
            
        Returns:
            Tuple of (updated correction data, updated alignment segments or None)
        """
        sentence_marks = editing_data.get("sentence_marks", [])
        marks_by_id = {m["sentence_id"]: m for m in sentence_marks if "sentence_id" in m}
        
        # 更新 corrected_script
        edited_script = editing_data.get("edited_script")
        if edited_script:
            correction_data["corrected_script"] = edited_script
        
        # 将editing marks应用到sentences
        for video_item in correction_data.get("utterances_by_video", []):
            for sentence in video_item.get("sentences", []):
                sentence_id = sentence.get("id")
                mark = marks_by_id.get(sentence_id)
                
                if mark:
                    # 添加editing mark到sentence的marks
                    if "marks" not in sentence:
                        sentence["marks"] = []
                    
                    # 检查是否已有editing mark，有则更新
                    existing_editing = None
                    for m in sentence["marks"]:
                        if isinstance(m, dict) and m.get("type") == "editing":
                            existing_editing = m
                            break
                    
                    editing_mark = {
                        "type": "editing",
                        "suggestion": mark.get("suggestion"),
                        "reason": mark.get("reason", ""),
                    }
                    
                    if existing_editing:
                        existing_editing.update(editing_mark)
                    else:
                        sentence["marks"].append(editing_mark)
        
        # 添加editing info到correction_data
        correction_data["smart_editing"] = {
            "strategy": editing_data.get("editing_strategy"),
            "original_stats": editing_data.get("original_stats"),
            "edited_stats": editing_data.get("edited_stats"),
        }
        
        # 如果提供了alignment_segments，也将marks应用到它们
        updated_segments = alignment_segments
        if alignment_segments is not None:
            for segment in alignment_segments:
                segment_id = segment.get("id")
                mark = marks_by_id.get(segment_id)
                
                if mark:
                    if "marks" not in segment:
                        segment["marks"] = []
                    
                    # 检查是否已有editing mark，有则更新
                    existing_editing = None
                    for m in segment["marks"]:
                        if isinstance(m, dict) and m.get("type") == "editing":
                            existing_editing = m
                            break
                    
                    editing_mark = {
                        "type": "editing",
                        "suggestion": mark.get("suggestion"),
                        "reason": mark.get("reason", ""),
                    }
                    
                    if existing_editing:
                        existing_editing.update(editing_mark)
                    else:
                        segment["marks"].append(editing_mark)
        
        return correction_data, updated_segments

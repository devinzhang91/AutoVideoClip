"""LLM JSON 压缩器 V2 - 保守版（只去冗余，不改键名和值）

优化原则：
1. 不改键名（sentence_id 还是 sentence_id）
2. 不改字段值（keep 还是 keep，不用 k）
3. 只移除真正的冗余数据：
   - 空字符串 ""
   - false 布尔值
   - 默认值（suggestion=keep, type=editing 等）
   - 空数组
"""

from __future__ import annotations

import json
from typing import Any


class ConservativeJsonCompressor:
    """保守版 JSON 压缩器 - 只去冗余，不改结构"""

    @classmethod
    def compress_for_llm(cls, data: Any, context: str = None) -> str:
        """压缩数据供 LLM 使用"""
        if isinstance(data, list):
            compressed = [cls._compress_item(item, context) for item in data]
        elif isinstance(data, dict):
            compressed = cls._compress_dict(data, context)
        else:
            compressed = data

        # 使用紧凑格式（无空格）
        return json.dumps(compressed, ensure_ascii=False, separators=(',', ':'))

    @classmethod
    def _compress_item(cls, item: Any, context: str) -> Any:
        if isinstance(item, dict):
            return cls._compress_dict(item, context)
        elif isinstance(item, list):
            return [cls._compress_item(i, context) for i in item]
        return item

    @classmethod
    def _compress_dict(cls, d: dict, context: str) -> dict:
        """压缩字典 - 移除冗余字段"""
        result = {}

        for key, value in d.items():
            # 1. 跳过空字符串
            if value == "":
                continue

            # 2. 跳过 false 布尔值
            if value is False:
                continue

            # 3. 跳过默认值
            if key == "suggestion" and value == "keep":
                continue
            if key == "type" and value == "editing":
                continue
            if key == "confidence" and value == 1.0:
                continue
            if key == "alignment_score" and value == 1.0:
                continue
            if key == "reason" and not value:
                continue

            # 4. 压缩 marks 数组
            if key == "marks" and isinstance(value, list):
                compressed_marks = cls._compress_marks(value)
                if compressed_marks:  # 只保留非空数组
                    result[key] = compressed_marks
                continue

            # 5. 递归处理其他值（保持原值不变）
            result[key] = cls._compress_item(value, context)

        return result

    @classmethod
    def _compress_marks(cls, marks: list) -> list:
        """压缩 marks 数组 - 移除全默认的标记"""
        result = []
        for mark in marks:
            if not isinstance(mark, dict):
                result.append(mark)
                continue

            # 检查是否是全默认的 editing 标记
            is_default = (
                mark.get("type", "editing") == "editing" and
                mark.get("suggestion", "keep") == "keep" and
                not mark.get("reason", "")
            )

            if is_default:
                continue  # 跳过全默认标记

            # 压缩单个 mark（只去冗余，不改值）
            compressed = {}
            for k, v in mark.items():
                # 跳过空值和默认值
                if v == "" or v is False:
                    continue
                if k == "type" and v == "editing":
                    continue
                if k == "suggestion" and v == "keep":
                    continue
                
                # 保持原值不变
                compressed[k] = v

            if compressed:
                result.append(compressed)

        return result


# 专门用于 sentences 数组的压缩
def compress_sentences_for_llm(sentences: list[dict]) -> str:
    """压缩 sentences 数组供 LLM 使用
    
    只保留必要字段，移除冗余 marks
    """
    compressor = ConservativeJsonCompressor()

    compressed = []
    for s in sentences:
        item = {
            "id": s.get("id"),
            "text": s.get("corrected_text") or s.get("original_text", ""),
        }
        
        # 可选：保留 video_index 和 sentence_index（如果非零）
        video_index = s.get("video_index", 0)
        if video_index != 0:
            item["video_index"] = video_index
            
        sentence_index = s.get("sentence_index", 0)
        if sentence_index != 0:
            item["sentence_index"] = sentence_index
        
        # 只保留非默认 marks
        marks = s.get("marks", [])
        if marks:
            non_default = [
                m for m in marks
                if not (m.get("type") == "editing" and m.get("suggestion") == "keep" and not m.get("reason"))
            ]
            if non_default:
                item["marks"] = non_default

        compressed.append(item)

    return compressor.compress_for_llm(compressed)


# 便捷函数
def compress_for_llm(data: Any, context: str = None) -> str:
    return ConservativeJsonCompressor.compress_for_llm(data, context)

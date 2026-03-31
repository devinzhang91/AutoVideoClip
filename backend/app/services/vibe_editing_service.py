"""
Vibe模式服务 - 一键完成片段排序、文本校正和章节分段（单次LLM请求）
"""
from __future__ import annotations

import logging
from typing import Any

from app.config import load_prompt_template, load_transition_config
from app.services.llm_service import LLMService
from app.utils.prompt_builder import build_prompt
from app.utils.llm_json_compressor_v2 import compress_for_llm
from app.utils.text_utils import is_low_sentence_coverage, split_script_paragraphs

logger = logging.getLogger(__name__)

MIN_CORRECTION_TEXT_COVERAGE = 0.6


class VibeEditingService:
    """
    Vibe模式：单次LLM请求完成片段排序 + 文本校正 + 章节分段
    """

    def __init__(self, llm_service: LLMService) -> None:
        self.llm_service = llm_service

    @staticmethod
    def _build_passthrough_correction_video_item(
        source_item: dict[str, Any],
        corrected_merged_text: str = "",
    ) -> dict[str, Any]:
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
            sentences.append(
                {
                    "id": f"{video_index}-{sentence_index}",
                    "video_index": video_index,
                    "sentence_index": sentence_index,
                    "original_text": text,
                    "corrected_text": text,
                    "marks": [{"type": "fallback_passthrough", "suggestion": "correct"}],
                }
            )

        if not sentences and merged_text.strip():
            sentences.append(
                {
                    "id": f"{video_index}-0",
                    "video_index": video_index,
                    "sentence_index": 0,
                    "original_text": merged_text.strip(),
                    "corrected_text": merged_text.strip(),
                    "marks": [{"type": "fallback_passthrough", "suggestion": "correct"}],
                }
            )

        return {
            "video_index": video_index,
            "merged_text": merged_text,
            "corrected_merged_text": corrected_merged_text or merged_text,
            "sentences": sentences,
        }

    @staticmethod
    def _has_low_sentence_text_coverage(video_item: dict[str, Any]) -> bool:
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

    async def process(
        self,
        script: str,
        utterances_by_video: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        执行Vibe模式处理：排序 + 校正 + 章节分段

        Args:
            script: 参考文案
            utterances_by_video: ASR识别的视频片段列表

        Returns:
            包含segment_sorting、correction、chapters的字典
        """
        paragraphs = split_script_paragraphs(script)
        
        if not utterances_by_video:
            return self._create_empty_result(paragraphs)

        # 构建ASR片段数据
        asr_segments = [
            {
                "video_index": item.get("video_index"),
                "merged_text": item.get("merged_text", ""),
            }
            for item in utterances_by_video
        ]

        # 加载Vibe prompt
        vibe_prompt = load_prompt_template("vibe_prompt.json")
        transition_config = load_transition_config()

        # 压缩数据以减少token使用
        compressed_asr = compress_for_llm(asr_segments, context="vibe_asr")

        # 构建prompt
        system_prompt, user_prompt, response_format = build_prompt(
            vibe_prompt,
            script_paragraphs=paragraphs,
            asr_segments=compressed_asr,
            json_schema=vibe_prompt.get("json_schema", {}),
        )

        logger.info("[VibeEditing] Starting single LLM call for sorting+correction+chapters")

        try:
            # 单次LLM调用
            llm_result = await self.llm_service.chat_json(
                system_prompt,
                user_prompt,
                response_format=response_format,
            )

            # 解析结果
            segment_sorting = llm_result.get("segment_sorting", {})
            correction = llm_result.get("correction", {})
            chapters = llm_result.get("chapters", {})

            # 后处理：确保数据格式正确
            processed_result = self._post_process_result(
                segment_sorting, correction, chapters, utterances_by_video, paragraphs, script
            )

            logger.info(
                "[VibeEditing] Completed: mappings=%d, sentences=%d, chapters=%d",
                len(processed_result.get("segment_sorting", {}).get("mappings", [])),
                sum(len(v.get("sentences", [])) for v in processed_result.get("correction", {}).get("utterances_by_video", [])),
                processed_result.get("chapters", {}).get("total_chapters", 0),
            )

            return processed_result

        except Exception as e:
            logger.exception("[VibeEditing] LLM processing failed: %s", e)
            # 失败时返回基础结果
            return self._create_fallback_result(utterances_by_video, paragraphs, script)

    def _post_process_result(
        self,
        segment_sorting: dict,
        correction: dict,
        chapters: dict,
        original_utterances: list[dict],
        paragraphs: list[str],
        script: str,
    ) -> dict[str, Any]:
        """后处理LLM结果，确保数据完整性和正确性"""
        
        # 处理片段排序结果
        mappings = segment_sorting.get("mappings", [])
        if not mappings:
            # 如果没有映射，创建默认映射
            mappings = [
                {
                    "video_index": item.get("video_index", i),
                    "paragraph_index": min(i, len(paragraphs) - 1) if paragraphs else 0,
                    "matched_paragraph": paragraphs[min(i, len(paragraphs) - 1)] if paragraphs else "",
                    "score": 0.5,
                }
                for i, item in enumerate(original_utterances)
            ]

        # 构建video_index到paragraph_index的映射
        mapping_by_video = {}
        for m in mappings:
            try:
                v_idx = int(m.get("video_index"))
                p_idx = int(m.get("paragraph_index", 0))
                mapping_by_video[v_idx] = {
                    "paragraph_index": p_idx,
                    "matched_paragraph": m.get("matched_paragraph") or (paragraphs[p_idx] if p_idx < len(paragraphs) else ""),
                    "score": float(m.get("score", 0.5)),
                }
            except (TypeError, ValueError):
                continue

        # 处理校正结果
        utterances_by_video = correction.get("utterances_by_video", [])
        if not utterances_by_video:
            # 如果没有校正结果，创建基础结构
            utterances_by_video = self._create_basic_utterances(original_utterances)

        source_by_video: dict[int, dict[str, Any]] = {}
        for i, item in enumerate(original_utterances):
            raw_video_index = item.get("video_index", i)
            try:
                source_by_video[int(raw_video_index)] = item
            except (TypeError, ValueError):
                continue

        guarded_utterances_by_video: list[dict[str, Any]] = []
        for i, video_item in enumerate(utterances_by_video):
            raw_video_index = video_item.get("video_index", i)
            try:
                video_index = int(raw_video_index)
            except (TypeError, ValueError):
                video_index = i
            source_item = source_by_video.get(video_index, {})
            expected_count = len(source_item.get("utterances", []) or []) if isinstance(source_item, dict) else 0
            actual_count = len(video_item.get("sentences", []) or [])

            if is_low_sentence_coverage(expected_count, actual_count) or self._has_low_sentence_text_coverage(video_item):
                guarded_utterances_by_video.append(
                    self._build_passthrough_correction_video_item(
                        source_item,
                        corrected_merged_text=str(video_item.get("corrected_merged_text", "") or ""),
                    )
                )
                logger.warning(
                    "[VibeEditing] Low correction coverage, fallback to ASR passthrough: video=%s expected=%d actual=%d",
                    video_index,
                    expected_count,
                    actual_count,
                )
                continue

            guarded_utterances_by_video.append(video_item)

        utterances_by_video = guarded_utterances_by_video

        # 确保每个sentence有正确的字段（处理LLM省略字段的情况）
        for video_item in utterances_by_video:
            video_index = int(video_item.get("video_index", -1))
            # 如果 corrected_merged_text 省略，使用 merged_text
            if "corrected_merged_text" not in video_item:
                video_item["corrected_merged_text"] = video_item.get("merged_text", "")

            for sentence_index, sentence in enumerate(video_item.get("sentences", [])):
                # 补全 video_index 和 sentence_index
                sentence["video_index"] = video_index
                sentence["sentence_index"] = sentence_index
                # 补全 id（如果省略或格式不正确）
                if not sentence.get("id") or "-" not in str(sentence.get("id", "")):
                    sentence["id"] = f"{video_index}-{sentence_index}"
                # 确保marks字段存在
                if "marks" not in sentence:
                    sentence["marks"] = []
                # 如果 corrected_text 省略，使用 original_text
                if "corrected_text" not in sentence:
                    sentence["corrected_text"] = sentence.get("original_text", "")

        # 构建sorted_utterances（按paragraph_index排序）
        sorted_utterances = []
        for i, item in enumerate(original_utterances):
            video_index = int(item.get("video_index", i))
            mapping = mapping_by_video.get(video_index, {})
            
            # 找到对应的校正结果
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

        # 按paragraph_index排序
        sorted_utterances.sort(key=lambda x: (x.get("paragraph_index", 0), x.get("input_order", 0)))

        # 构建corrected_script
        corrected_script_parts = []
        for item in sorted_utterances:
            corrected_text = item.get("corrected_merged_text", "")
            if corrected_text:
                corrected_script_parts.append(corrected_text)
        corrected_script = "\n".join(corrected_script_parts) if corrected_script_parts else script

        # 处理章节结果
        if not chapters.get("chapters"):
            # 如果没有章节数据，创建默认章节
            chapters = self._create_default_chapters(utterances_by_video)

        # 确保sentence_marks存在
        if not chapters.get("sentence_marks"):
            chapters["sentence_marks"] = self._create_default_sentence_marks(
                utterances_by_video, chapters.get("chapters", [])
            )

        # 添加transition配置（如果LLM没有提供）
        for chapter in chapters.get("chapters", []):
            if "transition_type" not in chapter:
                chapter["transition_type"] = "none"
            if "transition_duration_ms" not in chapter:
                chapter["transition_duration_ms"] = 500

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

    def _create_basic_utterances(self, original_utterances: list[dict]) -> list[dict]:
        """创建基础的utterances结构 - 确保内容完整性"""
        import re
        result = []
        
        for item in original_utterances:
            video_index = item.get("video_index", 0)
            merged_text = str(item.get("merged_text", ""))
            
            if not merged_text.strip():
                # 空内容时创建空结构
                result.append({
                    "video_index": video_index,
                    "merged_text": merged_text,
                    "corrected_merged_text": merged_text,
                    "sentences": [],
                })
                continue
            
            # 智能分句：优先按语义标点，但保持内容完整
            # 使用正向前瞻保留标点
            split_pattern = r'(?<=[。！？；\n])'
            parts = [p.strip() for p in re.split(split_pattern, merged_text) if p.strip()]
            
            sentences = []
            accumulated_text = ""
            
            for sentence_index, part in enumerate(parts):
                sentence_id = f"{video_index}-{sentence_index}"
                accumulated_text += part
                sentences.append({
                    "id": sentence_id,
                    "video_index": video_index,
                    "sentence_index": sentence_index,
                    "original_text": part,
                    "corrected_text": part,
                    "marks": [],
                })
            
            # 验证完整性：accumulated_text应该与merged_text基本一致
            # 允许少量空白差异
            if len(sentences) == 0:
                # 如果没有分句（可能没有标点），创建单一句子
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

    def _create_default_chapters(self, utterances_by_video: list[dict]) -> dict:
        """创建默认章节（当LLM未返回章节数据时）"""
        # 收集所有sentences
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
        last_id = all_sentences[-1].get("id", "")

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

    def _create_default_sentence_marks(
        self, utterances_by_video: list[dict], chapters: list[dict]
    ) -> list[dict]:
        """创建默认的sentence marks"""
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

        # 根据章节边界创建marks
        marks = []
        current_chapter = 0
        chapter_start_ids = {ch.get("sentence_id"): ch.get("index", i) for i, ch in enumerate(chapters)}

        for i, sentence in enumerate(all_sentences):
            sentence_id = sentence.get("id")
            # 检查是否是新章节的开始
            if sentence_id in chapter_start_ids and i > 0:
                current_chapter = chapter_start_ids[sentence_id]

            marks.append({
                "sentence_id": sentence_id,
                "chapter_index": current_chapter,
                "is_chapter_start": sentence_id == chapters[current_chapter].get("sentence_id") if current_chapter < len(chapters) else i == 0,
            })

        return marks

    def _create_empty_result(self, paragraphs: list[str]) -> dict[str, Any]:
        """创建空结果"""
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

    def _create_fallback_result(
        self,
        utterances_by_video: list[dict],
        paragraphs: list[str],
        script: str,
    ) -> dict[str, Any]:
        """创建降级结果（当LLM失败时）"""
        # 创建基础utterances
        basic_utterances = self._create_basic_utterances(utterances_by_video)
        
        # 创建默认映射
        mappings = [
            {
                "video_index": item.get("video_index", i),
                "paragraph_index": min(i, len(paragraphs) - 1) if paragraphs else 0,
                "matched_paragraph": paragraphs[min(i, len(paragraphs) - 1)] if paragraphs else "",
                "score": 0.5,
            }
            for i, item in enumerate(utterances_by_video)
        ]

        # 创建默认章节
        chapters = self._create_default_chapters(basic_utterances)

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

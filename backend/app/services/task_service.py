from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.config import load_llm_config, load_prompt_template, load_subtitle_style_config, load_system_config, load_transition_config
from app.services.asr.schemas import ASROptions, ASRResult
from app.services.asr_service import ASRService
from app.services.audio_service import AudioService
from app.services.chapter_service import ChapterService, merge_clips_by_chapter
from app.services.smart_editing_service import SmartEditingService, EditingStrategy
from app.services.ffmpeg_service import FFmpegService
from app.services.llm_service import LLMService
from app.services.remotion_service import RemotionService
from app.services.remotion_generator_service import RemotionGeneratorService
from app.services.subtitle_alignment_service import SubtitleAlignmentService
from app.services.segment_sorting_service import SegmentSortingService
from app.services.vibe_editing_service import VibeEditingService
from app.services.jianying_service import JianyingService
from app.services.ffmpeg_pipeline_service import FFmpegPipelineService
from app.services.clapperboard_orchestrator_service import ClapperboardOrchestratorService
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json, write_json
from app.utils.prompt_builder import build_prompt
from app.services.task_manager import task_manager
from contextlib import contextmanager


logger = logging.getLogger(__name__)


# Workflow 步骤定义
WORKFLOW_STEPS = [
    ("extract_audio", "音频提取"),
    ("asr", "语音识别"),
    ("llm_segment_sorting", "片段排序"),
    ("llm_correction", "文本校正"),
    ("subtitle_alignment", "字幕对齐"),
    ("smart_editing", "智能剪辑"),
    ("llm_chapters", "章节分段"),
    ("chapter_merge", "片段合并"),
    ("ffmpeg_clip", "视频剪辑"),
    ("build_remotion", "构建合成配置"),
    ("generate_remotion_project", "生成预览项目"),
]


class StepLogger:
    """步骤日志记录器 - 记录 workflow 步骤和子步骤进度"""
    
    def __init__(self, task_id: str):
        self.task_id = task_id
        self.current_step_name: str | None = None
        self.current_step_index: int = 0
        self.total_steps: int = len(WORKFLOW_STEPS)
    
    def start_step(self, step_key: str):
        """开始一个新的大步骤"""
        # 查找步骤索引和中文名
        for i, (key, name) in enumerate(WORKFLOW_STEPS):
            if key == step_key:
                self.current_step_index = i + 1
                self.current_step_name = name
                break
        else:
            self.current_step_name = step_key
        
        logger.info(
            "[Workflow] task=%s step=[%d/%d] %s | 开始",
            self.task_id,
            self.current_step_index,
            self.total_steps,
            self.current_step_name
        )
    
    def log_substep(self, substep: str, current: int, total: int, extra: str = ""):
        """记录子步骤进度"""
        progress = f"[{current}/{total}]" if total > 0 else ""
        extra_info = f" | {extra}" if extra else ""
        logger.info(
            "[Workflow] task=%s step=[%d/%d] %s | 子步骤 %s %s%s",
            self.task_id,
            self.current_step_index,
            self.total_steps,
            self.current_step_name,
            substep,
            progress,
            extra_info
        )
    
    def end_step(self, message: str = ""):
        """结束当前步骤"""
        msg = f" | {message}" if message else ""
        logger.info(
            "[Workflow] task=%s step=[%d/%d] %s | 完成%s",
            self.task_id,
            self.current_step_index,
            self.total_steps,
            self.current_step_name,
            msg
        )


@contextmanager
def workflow_step(task_id: str, step_key: str, step_logger: StepLogger | None = None):
    """Workflow 步骤上下文管理器
    
    用法:
        with workflow_step(task_id, "extract_audio", step_logger):
            # 执行步骤逻辑
            pass
    """
    logger_instance = step_logger
    if logger_instance is None:
        logger_instance = StepLogger(task_id)
    
    logger_instance.start_step(step_key)
    try:
        yield logger_instance
        logger_instance.end_step()
    except Exception as e:
        logger_instance.end_step(f"失败: {e}")
        raise


class TaskService:
    def __init__(self) -> None:
        self.fm = TaskFileManager()
        self.system_config = load_system_config()
        self.llm_config = load_llm_config()

        self.audio_service = AudioService()
        self.asr_service = ASRService(self.llm_config, self.system_config)
        self.llm_service = LLMService(self.llm_config)
        self.subtitle_alignment_service = SubtitleAlignmentService(self.llm_service, self.llm_config)
        self.segment_sorting_service = SegmentSortingService(self.llm_service)
        self.vibe_editing_service = VibeEditingService(self.llm_service)
        self.chapter_service = ChapterService(self.llm_service)
        self.smart_editing_service = SmartEditingService(self.llm_service)
        self.ffmpeg_service = FFmpegService()
        self.remotion_service = RemotionService(self.system_config)
        self.remotion_generator = RemotionGeneratorService()
        
        # 初始化导出服务
        self.jianying_service = JianyingService(self.system_config.get("jianying", {}))
        self.ffmpeg_pipeline = FFmpegPipelineService(self.system_config.get("ffmpeg_pipeline", {}))
        self.clapperboard_orchestrator = ClapperboardOrchestratorService(self.fm, self.system_config, self.llm_config)
        
        # 限制ASR并发数：按配置读取，默认5，并且不超过API容量上限5。
        asr_cfg = self.system_config.get("asr", {})
        raw_asr_concurrency = asr_cfg.get("max_concurrency", 5)
        try:
            configured_asr_concurrency = int(raw_asr_concurrency)
        except (TypeError, ValueError):
            configured_asr_concurrency = 5
        self._asr_concurrency = max(1, min(5, configured_asr_concurrency))
        self._asr_semaphore = asyncio.Semaphore(self._asr_concurrency)
        logger.info("[TaskService] ASR max concurrency=%d", self._asr_concurrency)

        llm_cfg = self.system_config.get("llm", {})
        raw_llm_correction_concurrency = llm_cfg.get("correction_max_concurrency", 5)
        try:
            configured_llm_correction_concurrency = int(raw_llm_correction_concurrency)
        except (TypeError, ValueError):
            configured_llm_correction_concurrency = 5
        self._llm_correction_concurrency = max(1, min(5, configured_llm_correction_concurrency))
        self._llm_correction_semaphore = asyncio.Semaphore(self._llm_correction_concurrency)
        logger.info("[TaskService] LLM correction max concurrency=%d", self._llm_correction_concurrency)

    def _now(self) -> str:
        return datetime.now(tz=timezone.utc).isoformat()

    def _update_status(self, task_id: str, step: str, progress: int, status: str, message: str | None = None) -> None:
        write_json(
            self.fm.status_file(task_id),
            {
                "task_id": task_id,
                "step": step,
                "progress": progress,
                "status": status,
                "message": message,
                "updated_at": self._now(),
            },
        )

    def create_task(
        self, 
        script: str, 
        smart_editing_strategy: str = "none",
        vibe_mode: bool = False,
        enable_chapters: bool = True,
        pause_threshold: float = 0.8,
        safety_margin: float = 0.1,
        enable_clapperboard: bool = False,
        clapperboard: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task_id = self.fm.new_task_id()
        self.fm.build_layout(task_id)
        clapperboard_cfg = dict(clapperboard or {})
        clapperboard_cfg["enabled"] = bool(enable_clapperboard or clapperboard_cfg.get("enabled", False))
        clapperboard_cfg["image_only"] = bool(clapperboard_cfg.get("image_only", True))
        config = {
            "task_id": task_id,
            "created_at": self._now(),
            "script": script,
            "videos": [],
            "smart_editing_strategy": smart_editing_strategy,
            "vibe_mode": vibe_mode,
            "enable_chapters": enable_chapters,
            "pause_threshold": pause_threshold,
            "safety_margin": safety_margin,
            "clapperboard": clapperboard_cfg,
        }
        write_json(self.fm.config_file(task_id), config)
        write_json(self.fm.clapperboard_config_file(task_id), clapperboard_cfg)
        self._update_status(task_id, "created", 0, "pending")
        return {"task_id": task_id, "created_at": config["created_at"]}

    async def save_uploads(self, task_id: str, files: list[UploadFile]) -> dict[str, Any]:
        task_dir = self.fm.ensure_task_exists(task_id)
        config = read_json(self.fm.config_file(task_id))
        videos: list[dict[str, Any]] = []
        supported_formats = {
            fmt.lower().lstrip(".")
            for fmt in self.system_config.get("video", {}).get("supported_formats", ["mp4"])
        }

        for idx, file in enumerate(files):
            src_name = file.filename or f"video_{idx}.mp4"
            suffix = Path(src_name).suffix.lower().lstrip(".")
            if suffix not in supported_formats:
                raise ValueError(
                    f"unsupported file format: {src_name}; supported={sorted(supported_formats)}"
                )
            dest = task_dir / "original_videos" / src_name
            content = await file.read()
            dest.write_bytes(content)
            duration = self.audio_service.probe_duration(dest)
            videos.append(
                {
                    "index": idx,
                    "filename": src_name,
                    "original_path": f"original_videos/{src_name}",
                    "duration": duration,
                }
            )

        config["videos"] = videos
        write_json(self.fm.config_file(task_id), config)
        return {"task_id": task_id, "uploaded": [v["filename"] for v in videos]}

    async def process_task(self, task_id: str) -> dict[str, Any]:
        config = read_json(self.fm.config_file(task_id))
        script = config.get("script", "")
        videos = config.get("videos", [])
        clapperboard_cfg = config.get("clapperboard", {}) if isinstance(config, dict) else {}
        clapperboard_enabled = bool(clapperboard_cfg.get("enabled", False))
        clapperboard_prepare_task: asyncio.Task | None = None
        
        # 创建步骤日志记录器
        step_logger = StepLogger(task_id)

        try:
            if clapperboard_enabled:
                clapperboard_prepare_task = asyncio.create_task(
                    self.clapperboard_orchestrator.prepare_initial(task_id, script, clapperboard_cfg)
                )

            # 检查是否需要停止
            task_manager.check_stop()
            
            step_logger.start_step("extract_audio")
            self._update_status(task_id, "extract_audio", 10, "processing")
            audio_files: list[dict[str, Any]] = []
            total_videos = len(videos)
            for i, video in enumerate(videos):
                video_path = self.fm.task_dir(task_id) / video["original_path"]
                audio_path = self.fm.task_dir(task_id) / "audio" / f"video_{video['index']}.wav"
                step_logger.log_substep("提取音频", i + 1, total_videos, f"video_{video['index']}")
                self.audio_service.extract_wav_16k_mono(video_path=video_path, output_path=audio_path)
                audio_files.append({"video_index": video["index"], "audio_path": str(audio_path)})
            step_logger.end_step(f"完成 {len(audio_files)} 个音频")

            # 检查是否需要停止
            task_manager.check_stop()
            
            step_logger.start_step("asr")
            self._update_status(task_id, "asr", 30, "processing")
            asr_segments: list[dict[str, Any]] = []
            
            # 使用信号量限制ASR并发数，避免配额超限
            total_audio = len(audio_files)
            
            async def recognize_with_limit(item: dict[str, Any], index: int) -> ASRResult:
                async with self._asr_semaphore:
                    audio_path = Path(item["audio_path"])
                    step_logger.log_substep("语音识别", index + 1, total_audio, f"video_{item['video_index']}")
                    return await self.asr_service.recognize(
                        audio_path=audio_path,
                        video_index=item["video_index"],
                        options=ASROptions(language="zh-CN"),
                    )
            
            recognition_tasks = [recognize_with_limit(item, i) for i, item in enumerate(audio_files)]
            results: list[ASRResult] = await asyncio.gather(*recognition_tasks)

            utterances_by_video: list[dict[str, Any]] = []

            for item, result in zip(audio_files, results):
                for seg in result.segments:
                    asr_segments.append(
                        {
                            "id": seg.id,
                            "video_index": item["video_index"],
                            "start_time": seg.start_time,
                            "end_time": seg.end_time,
                            "text": seg.text,
                            "confidence": seg.confidence,
                            "provider": result.provider,
                        }
                    )
                # preserve raw response (may include per-word timestamps) and merged utterances
                raw = result.raw_response or {}
                final_utterances = raw.get("result", {}).get("utterances", []) if isinstance(raw, dict) else []
                merged_text = "".join([u.get("text", "") for u in final_utterances])
                utterances_by_video.append({
                    "video_index": item["video_index"],
                    "utterances": final_utterances,
                    "merged_text": merged_text,
                })
            step_logger.end_step(f"完成 {len(asr_segments)} 个片段")

            asr_data = {
                "task_id": task_id,
                "generated_at": self._now(),
                "total_segments": len(asr_segments),
                "segments": asr_segments,
                # utterances_by_video: list of utterances and merged full-text per audio file
                "utterances_by_video": utterances_by_video,
            }
            write_json(self.fm.asr_file(task_id), asr_data)

            # 检查是否需要停止
            task_manager.check_stop()

            # 判断是否使用Vibe模式（单次LLM请求完成排序+校正+分段）
            vibe_mode = config.get("vibe_mode", False)
            
            # 判断是否启用章节功能
            enable_chapters = config.get("enable_chapters", True)
            
            if vibe_mode:
                # ========== Vibe模式：单次LLM请求完成排序+校正+章节分段 ==========
                step_logger.start_step("vibe_editing")
                self._update_status(task_id, "vibe_editing", 40, "processing", message="Vibe模式：排序+校正+分段...")
                
                vibe_result = await self.vibe_editing_service.process(
                    script=script,
                    utterances_by_video=utterances_by_video,
                )
                
                # 提取结果
                segment_sorting_data = vibe_result["segment_sorting"]
                segment_sorting_data["task_id"] = task_id
                segment_sorting_data["generated_at"] = self._now()
                write_json(self.fm.segment_sorting_file(task_id), segment_sorting_data)
                
                sorted_utterances_by_video = segment_sorting_data.get("sorted_utterances_by_video", utterances_by_video)
                
                correction_data = vibe_result["correction"]
                correction_data["task_id"] = task_id
                # Vibe模式标记
                correction_data["vibe_mode"] = True
                write_json(self.fm.correction_file(task_id), correction_data)
                
                chapters_data = vibe_result["chapters"] if enable_chapters else {"total_chapters": 0, "chapters": [], "sentence_marks": []}
                
                step_logger.end_step(f"Vibe完成：排序={len(segment_sorting_data.get('mappings', []))}, "
                                    f"校正={sum(len(v.get('sentences', [])) for v in correction_data.get('utterances_by_video', []))}, "
                                    + (f"章节={chapters_data.get('total_chapters', 0)}" if enable_chapters else "章节=已禁用"))
                
                vibe_msg = f"Vibe模式完成，章节数={chapters_data.get('total_chapters', 0)}" if enable_chapters else "Vibe模式完成，章节功能已禁用"
                self._update_status(task_id, "vibe_editing", 52, "completed", message=vibe_msg)
                
            else:
                # ========== 标准模式：分步执行排序+校正+章节分段 ==========
                # Step: llm_segment_sorting - 将ASR整段匹配到参考文案段落并按文案顺序重排
                self._update_status(task_id, "llm_segment_sorting", 40, "processing", message="按参考文案排序ASR片段...")
                segment_sorting_data = await self.segment_sorting_service.sort_segments(
                    script=script,
                    utterances_by_video=utterances_by_video,
                )
                segment_sorting_data["task_id"] = task_id
                segment_sorting_data["generated_at"] = self._now()
                write_json(self.fm.segment_sorting_file(task_id), segment_sorting_data)

                sorted_utterances_by_video = segment_sorting_data.get("sorted_utterances_by_video", utterances_by_video)
                sorting_msg = f"已排序片段={len(sorted_utterances_by_video)}"
                self._update_status(task_id, "llm_segment_sorting", 45, "completed", message=sorting_msg)

                # 检查是否需要停止
                task_manager.check_stop()
                
                step_logger.start_step("llm_correction")
                self._update_status(task_id, "llm_correction", 50, "processing")
                correction_prompt = load_prompt_template("correction_prompt.json")
                total_chunks = len(sorted_utterances_by_video)
                
                async def correct_one_chunk(item: dict[str, Any], index: int) -> dict[str, Any]:
                    async with self._llm_correction_semaphore:
                        step_logger.log_substep("文本校正", index + 1, total_chunks, f"paragraph_{item.get('paragraph_index', index)}")
                        chunk_script = item.get("matched_script_paragraph") or script
                        chunk_merged_text_by_video = [
                            {
                                "video_index": item.get("video_index"),
                                "merged_text": item.get("merged_text", ""),
                            }
                        ]
                        c_system, c_user, c_response_format = build_prompt(
                            correction_prompt,
                            script=chunk_script,
                            merged_text_by_video=chunk_merged_text_by_video,
                            json_schema=correction_prompt.get("json_schema", {}),
                        )
                        chunk_result = await self.llm_service.chat_json(
                            c_system,
                            c_user,
                            response_format=c_response_format,
                        )
                        return {
                            "video_index": item.get("video_index"),
                            "paragraph_index": int(item.get("paragraph_index", 0) or 0),
                            "input_order": int(item.get("input_order", 0) or 0),
                            "result": chunk_result,
                        }

                correction_tasks = [correct_one_chunk(item, i) for i, item in enumerate(sorted_utterances_by_video)]
                correction_chunk_results = await asyncio.gather(*correction_tasks)
                correction_chunk_results.sort(key=lambda x: (x["paragraph_index"], x["input_order"]))

                merged_utterances_by_video: list[dict[str, Any]] = []
                corrected_script_parts: list[str] = []
                for chunk in correction_chunk_results:
                    result = chunk.get("result", {})
                    chunk_utterances = result.get("utterances_by_video", []) or []
                    if chunk_utterances:
                        merged_utterances_by_video.extend(chunk_utterances)
                    corrected_piece = (chunk_utterances[0].get("corrected_merged_text", "") if chunk_utterances else "")
                    if not corrected_piece:
                        corrected_piece = result.get("corrected_script", "")
                    if corrected_piece:
                        corrected_script_parts.append(corrected_piece)

                correction_data = {
                    "corrected_script": "\n".join(corrected_script_parts) if corrected_script_parts else script,
                    "utterances_by_video": merged_utterances_by_video,
                    "summary": {
                        "chunks": len(correction_chunk_results),
                        "concurrency": self._llm_correction_concurrency,
                    },
                }

                # Fill sentence IDs and ensure consistent format {video_index}-{sentence_index}
                for video_item in correction_data.get("utterances_by_video", []) or []:
                    video_index = int(video_item.get("video_index", -1))
                    for sentence_index, sentence in enumerate(video_item.get("sentences", []) or []):
                        # Ensure sentence_index is set
                        sentence["sentence_index"] = sentence_index
                        # Ensure video_index is set
                        sentence["video_index"] = video_index
                        # Ensure id is in format {video_index}-{sentence_index}
                        expected_id = f"{video_index}-{sentence_index}"
                        if not sentence.get("id") or sentence.get("id") != expected_id:
                            sentence["id"] = expected_id

                correction_data["task_id"] = task_id
                write_json(self.fm.correction_file(task_id), correction_data)
                step_logger.end_step(f"完成 {len(correction_chunk_results)} 个段落")

                # 检查是否需要停止
                task_manager.check_stop()

                # Step: llm_chapters - 章节分段（可选）
                if enable_chapters:
                    step_logger.start_step("llm_chapters")
                    self._update_status(task_id, "llm_chapters", 52, "processing", message="章节分段中...")
                    chapters_data = await self.chapter_service.segment_chapters(correction_data)
                    
                    chapter_msg = f"章节数={len(chapters_data.get('chapters', []))}"
                    self._update_status(task_id, "llm_chapters", 58, "completed", message=chapter_msg)
                    step_logger.end_step(f"章节={len(chapters_data.get('chapters', []))} 个")
                else:
                    # 创建空的章节数据
                    chapters_data = {"total_chapters": 0, "chapters": [], "sentence_marks": []}
                    step_logger.log_substep("章节分段", 0, 0, "已禁用")
                    self._update_status(task_id, "llm_chapters", 58, "completed", message="章节功能已禁用")

            # ========== 后续流程：字幕对齐（Vibe模式和标准模式都需执行）==========
            # 检查是否需要停止
            task_manager.check_stop()
            
            step_logger.start_step("subtitle_alignment")
            self._update_status(
                task_id,
                "subtitle_alignment",
                60,
                "processing",
                message="字幕时间轴对齐中...",
            )

            alignment_result = await self.subtitle_alignment_service.align(
                correction_data=correction_data,
                asr_utterances_by_video=utterances_by_video,
                asr_segments=asr_segments,
            )

            alignment_data = {
                "task_id": task_id,
                "generated_at": self._now(),
                "strategy": alignment_result.get("strategy", "A"),
                "segments": alignment_result.get("segments", []),
                "llm_calls": alignment_result.get("llm_calls", 0),
            }
            # Include variants only when compare_all is enabled (for debugging)
            variants = alignment_result.get("variants")
            if variants and self.llm_config.get("subtitle_alignment", {}).get("compare_all", False):
                alignment_data["variants"] = variants
            write_json(self.fm.alignment_file(task_id), alignment_data)

            if clapperboard_enabled:
                if clapperboard_prepare_task is not None:
                    await clapperboard_prepare_task
                await self.clapperboard_orchestrator.align_scene_durations(
                    task_id,
                    alignment_data.get("segments", []),
                )
                if not bool(clapperboard_cfg.get("image_only", True)):
                    await self.clapperboard_orchestrator.generate_scene_videos(task_id)
            
            # 构建详细的对齐结果消息
            strategy = alignment_result.get("strategy", "A")
            llm_calls = alignment_result.get("llm_calls", 0)
            alignment_msg = f"策略={strategy}, 片段={len(alignment_data['segments'])}, LLM调用={llm_calls}"
            self._update_status(task_id, "subtitle_alignment", 58, "completed", message=alignment_msg)
            
            step_logger.end_step(f"对齐={len(alignment_data['segments'])} 片段, 章节={len(chapters_data.get('chapters', []))} 个")

            # 检查是否需要停止
            task_manager.check_stop()
            
            # Step: smart_editing - intelligent content editing based on sentences
            # Get editing strategy from config (default to "none")
            smart_editing_strategy = config.get("smart_editing_strategy", "none")
            if smart_editing_strategy not in ("none", "optimize", "condense"):
                smart_editing_strategy = "none"
            
            if smart_editing_strategy != "none":
                step_logger.start_step("smart_editing")
                self._update_status(task_id, "smart_editing", 59, "processing", 
                                   message=f"智能剪辑中 ({'优化' if smart_editing_strategy == 'optimize' else '精简'})...")
                
                editing_data = await self.smart_editing_service.edit_content(
                    correction_data, 
                    strategy=smart_editing_strategy
                )
                
                # Apply editing marks to correction_data and alignment_segments
                alignment_segments = alignment_result.get("segments", [])
                correction_data, alignment_segments = self.smart_editing_service.apply_editing_marks(
                    correction_data, editing_data, alignment_segments
                )
                # Update alignment_result with new segments
                alignment_result["segments"] = alignment_segments
                
                # Save editing result
                editing_data["task_id"] = task_id
                write_json(self.fm.smart_editing_file(task_id), editing_data)
                
                # Re-save correction_data with editing marks
                write_json(self.fm.correction_file(task_id), correction_data)
                
                editing_msg = (f"策略={'优化' if smart_editing_strategy == 'optimize' else '精简'}, "
                              f"删除={editing_data['edited_stats']['removed_sentences']}/"
                              f"{editing_data['original_stats']['total_sentences']}")
                self._update_status(task_id, "smart_editing", 59, "completed", message=editing_msg)
                
                step_logger.end_step(f"删除={editing_data['edited_stats']['removed_sentences']}/{editing_data['original_stats']['total_sentences']} 句子")
            
            # 检查是否需要停止
            task_manager.check_stop()
            
            # Step: llm_chapters - apply chapter marks to latest segments (after optional smart editing)
            if enable_chapters:
                self._update_status(task_id, "llm_chapters", 60, "processing", message="应用章节边界...")

                alignment_segments = alignment_result.get("segments", [])

                # Apply chapter marks to both correction_data and alignment_segments
                correction_data, updated_alignment_segments = self.chapter_service.apply_chapter_marks(
                    correction_data, chapters_data, alignment_segments=alignment_segments
                )
                
                chapters_data["task_id"] = task_id
                logger.info("task[%s] llm_chapters: done chapters=%d", task_id, len(chapters_data.get('chapters', [])))
                write_json(self.fm.chapters_file(task_id), chapters_data)
                
                # Re-save correction_data with chapter marks
                write_json(self.fm.correction_file(task_id), correction_data)
                
                chapter_msg = f"章节数={len(chapters_data.get('chapters', []))}"
                self._update_status(task_id, "llm_chapters", 68, "completed", message=chapter_msg)
                
                # Re-save alignment_data with chapter marks
                alignment_data["segments"] = updated_alignment_segments
                write_json(self.fm.alignment_file(task_id), alignment_data)
            else:
                # 使用原始对齐数据，不应用章节标记
                updated_alignment_segments = alignment_result.get("segments", [])
                step_logger.log_substep("章节边界", 0, 0, "已禁用")
                
                # 写入空的章节文件，覆盖可能存在的历史数据
                empty_chapters_data = {"total_chapters": 0, "chapters": [], "sentence_marks": [], "task_id": task_id}
                write_json(self.fm.chapters_file(task_id), empty_chapters_data)

            # 检查是否需要停止
            task_manager.check_stop()
            
            # Step 2: chapter_merge - merge clips within each chapter (chapter boundaries are hard stops)
            # 从配置中读取停顿检测和安全时间参数
            pause_threshold = float(config.get("pause_threshold", 0.8))
            safety_margin = float(config.get("safety_margin", 0.1))
            pause_threshold_ms = pause_threshold * 1000.0  # 转换为毫秒
            safety_margin_ms = safety_margin * 1000.0      # 转换为毫秒
            
            if enable_chapters:
                step_logger.start_step("chapter_merge")
                self._update_status(task_id, "chapter_merge", 70, "processing")
                
                padding_ms = int(self.system_config.get("clip_merge", {}).get("padding_ms", 100))
                clipping_data = merge_clips_by_chapter(
                    updated_alignment_segments,
                    padding_ms=padding_ms,
                    pause_threshold_ms=pause_threshold_ms,
                    safety_margin_ms=safety_margin_ms,
                )
                
                # Add chapters info to clipping_data
                clipping_data["chapters"] = chapters_data.get("chapters", [])
                clipping_data["final_script"] = correction_data.get("corrected_script", script)
                clipping_data["task_id"] = task_id
                
                write_json(self.fm.clipping_file(task_id), clipping_data)
                step_logger.end_step(f"生成={len(clipping_data.get('clips', []))} 片段, 删除={len(clipping_data.get('removed_content', []))} 内容, 停顿阈值={pause_threshold}s, 安全时间={safety_margin}s")
                clip_msg = f"片段数={len(clipping_data.get('clips', []))}, 删除={len(clipping_data.get('removed_content', []))}, 停顿阈值={pause_threshold}s, 安全时间={safety_margin}s"
                self._update_status(task_id, "chapter_merge", 78, "completed", message=clip_msg)
            else:
                # 不启用章节时，使用简单合并（不按章节分割）
                step_logger.start_step("clip_merge")
                self._update_status(task_id, "chapter_merge", 70, "processing", message="简单合并片段...")
                
                padding_ms = int(self.system_config.get("clip_merge", {}).get("padding_ms", 100))
                # 使用原始的merge_clips_by_chapter，但所有segment的chapter_index都是0（默认值）
                clipping_data = merge_clips_by_chapter(
                    updated_alignment_segments,
                    padding_ms=padding_ms,
                    pause_threshold_ms=pause_threshold_ms,
                    safety_margin_ms=safety_margin_ms,
                )
                
                # 不添加chapters信息
                clipping_data["chapters"] = []
                clipping_data["final_script"] = correction_data.get("corrected_script", script)
                clipping_data["task_id"] = task_id
                
                write_json(self.fm.clipping_file(task_id), clipping_data)
                step_logger.end_step(f"生成={len(clipping_data.get('clips', []))} 片段, 删除={len(clipping_data.get('removed_content', []))} 内容, 停顿阈值={pause_threshold}s, 安全时间={safety_margin}s")
                clip_msg = f"片段数={len(clipping_data.get('clips', []))}, 删除={len(clipping_data.get('removed_content', []))}, 停顿阈值={pause_threshold}s, 安全时间={safety_margin}s"
                self._update_status(task_id, "chapter_merge", 78, "completed", message=clip_msg)

            # 检查是否需要停止
            task_manager.check_stop()
            
            # Step 3: ffmpeg_clip - clip videos
            step_logger.start_step("ffmpeg_clip")
            self._update_status(task_id, "ffmpeg_clip", 80, "processing")
            clips = clipping_data.get("clips", [])
            total_clips = len(clips)
            
            # Get segments from alignment_data for subtitle timing
            segments = updated_alignment_segments
            
            subtitle_tracks: list[dict[str, Any]] = []
            for i, clip in enumerate(clips):
                # 每处理5个片段检查一次是否需要停止
                if i % 5 == 0:
                    task_manager.check_stop()
                
                video_index = int(clip["video_index"])
                src_video = next(v for v in videos if v["index"] == video_index)
                src_path = self.fm.task_dir(task_id) / src_video["original_path"]

                clip_id = clip.get("id", f"clip_{video_index}")
                clip_start = float(clip["time_range"]["start"])
                clip_end = float(clip["time_range"]["end"])
                out_path = self.fm.task_dir(task_id) / "segments" / f"{clip_id}.mp4"
                # 每5个片段更新一次进度
                if i % 5 == 0 or i == total_clips - 1:
                    step_logger.log_substep("视频裁剪", i + 1, total_clips, clip_id)
                    progress_msg = f"片段 {i+1}/{total_clips}: {clip_id}"
                    self._update_status(task_id, "ffmpeg_clip", 80 + min(5, (i * 5 // max(1, total_clips))), "processing", message=progress_msg)
                self.ffmpeg_service.clip_video(src_path, clip_start, clip_end, out_path)

                sub_path = self.fm.task_dir(task_id) / "subtitles" / f"{clip_id}.srt"
                self.ffmpeg_service.write_simple_srt(sub_path, clip.get("text", ""), max(0.2, clip_end - clip_start))
                
                # Build detailed subtitle segments for this clip
                clip_subtitle_segments = []
                source_segment_ids = clip.get("source_segments", [])
                for seg_id in source_segment_ids:
                    # Find the segment in correction_data
                    seg = next((s for s in segments if s.get("id") == seg_id), None)
                    if seg and seg.get("corrected_text"):
                        # Only include non-removed segments
                        marks = seg.get("marks", [])
                        has_remove = any(m.get("suggestion") == "remove" for m in marks if isinstance(m, dict))
                        if not has_remove:
                            clip_subtitle_segments.append({
                                "id": seg_id,
                                "text": seg.get("corrected_text", ""),
                                "start_time": seg.get("start_time", 0),  # Original video time (ms)
                                "end_time": seg.get("end_time", 0),      # Original video time (ms)
                            })
                
                subtitle_tracks.append(
                    {
                        "clip_id": clip_id,
                        "video_index": video_index,
                        "chapter_index": clip.get("chapter_index"),
                        "subtitle_path": str(sub_path),
                        "text": clip.get("text", ""),
                        "segments": clip_subtitle_segments,  # Detailed segments with timing
                        "clip_start_time": clip_start,  # Clip start time in original video (ms)
                    }
                )

            step_logger.end_step(f"完成 {total_clips} 个片段")
            
            # 检查是否需要停止
            task_manager.check_stop()
            
            step_logger.start_step("build_remotion")
            self._update_status(task_id, "build_remotion", 85, "processing")
            # Get alignment segments for sentence timing lookup
            alignment_segments = alignment_data.get("segments", [])
            pip_tracks = self.clapperboard_orchestrator.get_pip_tracks(task_id, int(self.system_config.get("video", {}).get("default_fps", 30))) if clapperboard_enabled else []
            # 如果不启用章节，传递空的chapters数据
            remotion_chapters_data = chapters_data if enable_chapters else {"total_chapters": 0, "chapters": [], "sentence_marks": []}
            remotion_input = self._build_remotion_input(task_id, clips, subtitle_tracks, remotion_chapters_data, videos, alignment_segments, pip_tracks, clapperboard_cfg)
            write_json(self.fm.remotion_file(task_id), remotion_input)

            step_logger.end_step("完成")
            
            # 检查是否需要停止
            task_manager.check_stop()
            
            # 生成 Remotion 项目
            step_logger.start_step("generate_remotion_project")
            self._update_status(task_id, "generate_remotion_project", 90, "processing")
            project_dir = self.remotion_generator.generate_project(task_id, remotion_input)
            
            step_logger.end_step(f"项目目录: {project_dir}")
            
            # 安装依赖（异步执行不阻塞）
            # 注意：首次启动预览时会自动安装

            render_output = {}
            # 自动渲染已禁用，等待用户在前端确认后手动触发
            # if self.system_config.get("remotion", {}).get("enabled", False):
            #     logger.info("task[%s] remotion_render: start", task_id)
            #     self._update_status(task_id, "remotion_render", 98, "processing")
            #     render_output = await self.remotion_service.render(remotion_input)
            #     logger.info("task[%s] remotion_render: done", task_id)

            result = {
                "task_id": task_id,
                "final_script": clipping_data.get("final_script", script),
                "video_order": clipping_data.get("video_order", []),
                "clips": clips,
                "chapters": chapters_data.get("chapters", []) if enable_chapters else [],
                "remotion_input_path": str(self.fm.remotion_file(task_id)),
                "remotion_project_dir": str(project_dir),
                "render_output": render_output,
                "preview_ready": True,
                "enable_chapters": enable_chapters,
                "clapperboard_enabled": clapperboard_enabled,
            }
            write_json(self.fm.task_dir(task_id) / "result.json", result)
            self._update_status(task_id, "completed", 100, "completed")
            logger.info("task[%s] completed", task_id)
            return result

        except Exception as exc:
            logger.exception("task processing failed: task_id=%s", task_id)
            self._update_status(task_id, "failed", 100, "failed", message=str(exc))
            raise

    def _build_remotion_input(
        self,
        task_id: str,
        clips: list[dict[str, Any]],
        subtitle_tracks: list[dict[str, Any]],
        chapters_data: dict[str, Any],
        original_videos: list[dict[str, Any]] | None = None,
        alignment_segments: list[dict[str, Any]] | None = None,
        pip_tracks: list[dict[str, Any]] | None = None,
        clapperboard_cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fps = int(self.system_config.get("video", {}).get("default_fps", 30))
        
        # Detect video resolution from the first original video
        width, height = 1920, 1080  # default landscape
        if original_videos:
            first_video = original_videos[0]
            video_path = self.fm.task_dir(task_id) / first_video.get("original_path", "")
            if video_path.exists():
                resolution = self.ffmpeg_service.get_video_resolution(video_path)
                if resolution:
                    orig_width = resolution["width"]
                    orig_height = resolution["height"]
                    orientation = resolution["orientation"]
                    
                    logger.debug("[Remotion] Resolution: %dx%d (%s)", orig_width, orig_height, orientation)
                    
                    # Use original resolution
                    width, height = orig_width, orig_height
                else:
                    logger.warning("[Remotion] Failed to detect resolution, using default")
            else:
                logger.warning("[Remotion] Video not found: %s", video_path)
        
        current_frame = 0
        timeline_ms = 0.0
        video_tracks: list[dict[str, Any]] = []

        for clip in clips:
            clip_id = clip.get("id", "clip")
            # Time ranges are in milliseconds.
            # Use rounded timeline boundaries instead of pure floor() to avoid cumulative tail loss.
            duration_ms = max(0.0, float(clip["time_range"]["end"]) - float(clip["time_range"]["start"]))
            start_frame = int(round(timeline_ms * fps / 1000.0))
            end_frame = int(round((timeline_ms + duration_ms) * fps / 1000.0))
            frames = max(1, end_frame - start_frame)
            video_tracks.append(
                {
                    "id": f"track_{clip_id}",
                    "type": "video",
                    "src": str(self.fm.task_dir(task_id) / "segments" / f"{clip_id}.mp4"),
                    "start_frame": start_frame,
                    "duration_frames": frames,
                    "video_index": clip.get("video_index"),
                    "chapter_index": clip.get("chapter_index", 0),
                }
            )
            current_frame = max(current_frame, start_frame + frames)
            timeline_ms += duration_ms

        # Update subtitle_tracks with start_frame from corresponding video tracks
        # Build a lookup from clip_id to video track info
        clip_to_track = {track["id"].replace("track_", ""): track for track in video_tracks}
        for sub_track in subtitle_tracks:
            clip_id = sub_track.get("clip_id")
            if clip_id and clip_id in clip_to_track:
                video_track = clip_to_track[clip_id]
                sub_track["start_frame"] = video_track["start_frame"]
                sub_track["duration_frames"] = video_track["duration_frames"]
                sub_track["end_frame"] = video_track["start_frame"] + video_track["duration_frames"]
                sub_track["chapter_index"] = video_track.get("chapter_index")
                
                # Convert segment timestamps from absolute to relative (to clip start)
                clip_start_time = float(sub_track.get("clip_start_time", 0))
                for seg in sub_track.get("segments", []):
                    if isinstance(seg, dict):
                        # Convert absolute timestamps to relative timestamps
                        abs_start = float(seg.get("start_time", 0))
                        abs_end = float(seg.get("end_time", 0))
                        seg["start_time"] = max(0, abs_start - clip_start_time)
                        seg["end_time"] = max(0, abs_end - clip_start_time)

        subtitle_style = load_subtitle_style_config().get("default_style", {})
        
        # 支持新的章节结构（main_chapters/sub_chapters）和旧结构（chapters）
        main_chapters = chapters_data.get("main_chapters", [])
        sub_chapters = chapters_data.get("sub_chapters", [])
        
        # 兼容旧数据结构
        if not main_chapters and chapters_data.get("chapters"):
            main_chapters = chapters_data.get("chapters", [])
        
        # Update chapter_tracks with chapter_index for lookup
        for i, ch in enumerate(main_chapters):
            ch["chapter_index"] = i
        
        for i, sch in enumerate(sub_chapters):
            sch["sub_chapter_index"] = i

        # Build sentence timing map for chapter positioning
        sentence_timing_map = {}
        if alignment_segments:
            for seg in alignment_segments:
                seg_id = seg.get("id")
                if seg_id:
                    sentence_timing_map[seg_id] = {
                        "start_time": seg.get("start_time"),
                        "end_time": seg.get("end_time"),
                        "video_index": seg.get("video_index"),
                    }

        return {
            "task_id": task_id,
            "composition": {
                "width": width,
                "height": height,
                "fps": fps,
                "duration_in_frames": current_frame,
            },
            "tracks": {
                "video_main": video_tracks,
                "video_pip": pip_tracks or [],
                # backward compatibility for existing consumer
                "video": video_tracks,
                "subtitles": subtitle_tracks,
                "chapters": main_chapters,
                "sub_chapters": sub_chapters,
            },
            "layout": {
                "pip": {
                    "enabled": bool((clapperboard_cfg or {}).get("enabled", False)),
                    "position": (clapperboard_cfg or {}).get("pip_position", "bottom-right"),
                    "width_ratio": float((clapperboard_cfg or {}).get("pip_scale", 0.24) or 0.24),
                    "margin_right": int((clapperboard_cfg or {}).get("pip_margin_right", 48) or 48),
                    "margin_bottom": int((clapperboard_cfg or {}).get("pip_margin_bottom", 48) or 48),
                }
            },
            "sentence_timing_map": sentence_timing_map,
            "styles": {
                "subtitle": subtitle_style,
            },
        }

    def get_status(self, task_id: str) -> dict[str, Any]:
        return read_json(self.fm.status_file(task_id))

    def get_result(self, task_id: str) -> dict[str, Any]:
        return read_json(self.fm.task_dir(task_id) / "result.json")

    def _read_if_exists(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            return {}
        return read_json(path)

    def get_artifacts(self, task_id: str) -> dict[str, Any]:
        task_dir = self.fm.task_dir(task_id)
        return {
            "config": self._read_if_exists(self.fm.config_file(task_id)),
            "status": self._read_if_exists(self.fm.status_file(task_id)),
            "asr_results": self._read_if_exists(self.fm.asr_file(task_id)),
            "llm_segment_sorting": self._read_if_exists(self.fm.segment_sorting_file(task_id)),
            "llm_correction": self._read_if_exists(self.fm.correction_file(task_id)),
            "smart_editing": self._read_if_exists(self.fm.smart_editing_file(task_id)),
            "subtitle_alignment": self._read_if_exists(self.fm.alignment_file(task_id)),
            "llm_clipping": self._read_if_exists(self.fm.clipping_file(task_id)),
            "llm_chapters": self._read_if_exists(self.fm.chapters_file(task_id)),
            "remotion_input": self._read_if_exists(self.fm.remotion_file(task_id)),
            "clapperboard": self.clapperboard_orchestrator.get_bundle(task_id),
            "result": self._read_if_exists(task_dir / "result.json"),
        }

    async def render_task(self, task_id: str) -> dict[str, Any]:
        """渲染视频（用户确认后调用）"""
        remotion_input = self._read_if_exists(self.fm.remotion_file(task_id))
        if not remotion_input:
            raise FileNotFoundError("remotion_input.json not found, process task first")

        self._update_status(task_id, "remotion_render", 98, "processing")
        
        # 使用项目目录进行渲染
        project_dir = self.remotion_generator.project_dir(task_id)
        if not project_dir.exists():
            # 重新生成项目
            project_dir = self.remotion_generator.generate_project(task_id, remotion_input)
        
        # 调用 remotion 服务进行渲染
        render_output = await self.remotion_service.render_project(project_dir, remotion_input)

        result_path = self.fm.task_dir(task_id) / "result.json"
        result = self._read_if_exists(result_path)
        result["task_id"] = task_id
        result["render_output"] = render_output
        write_json(result_path, result)

        self._update_status(task_id, "completed", 100, "completed")
        return render_output

    def get_preview_info(self, task_id: str) -> dict[str, Any]:
        """获取预览信息"""
        project_dir = self.remotion_generator.project_dir(task_id)
        remotion_input = self._read_if_exists(self.fm.remotion_file(task_id))
        
        if not remotion_input:
            raise FileNotFoundError("remotion_input.json not found, process task first")
        
        # 检查项目是否存在
        if not project_dir.exists():
            # 自动生成项目
            logger.info("[get_preview_info] Generating project for task: %s", task_id)
            project_dir = self.remotion_generator.generate_project(task_id, remotion_input)
        
        # 检查依赖是否安装（node_modules 存在或者是符号链接）
        node_modules_path = project_dir / "node_modules"
        node_modules_exists = node_modules_path.exists() or node_modules_path.is_symlink()
        
        # 如果 node_modules 不存在，尝试创建符号链接
        if not node_modules_exists:
            try:
                self.remotion_generator._link_shared_node_modules(project_dir)
                node_modules_exists = node_modules_path.exists() or node_modules_path.is_symlink()
            except Exception as e:
                logger.warning("[get_preview_info] Failed to link node_modules: %s", e)
        
        # 获取预览 URL
        preview_port = 3001  # Remotion 默认端口
        preview_url = f"http://localhost:{preview_port}"
        
        return {
            "task_id": task_id,
            "project_dir": str(project_dir),
            "preview_url": preview_url,
            "preview_port": preview_port,
            "dependencies_installed": node_modules_exists,
            "composition": remotion_input.get("composition", {}),
        }

    def get_project_dir(self, task_id: str) -> Path:
        """获取项目目录"""
        return self.remotion_generator.project_dir(task_id)

    # ========== 新增导出功能 ==========

    def _get_clipping_data(self, task_id: str) -> dict[str, Any]:
        """获取剪辑数据"""
        clipping_data = self._read_if_exists(self.fm.clipping_file(task_id))
        alignment_data = self._read_if_exists(self.fm.alignment_file(task_id))
        chapters_data = self._read_if_exists(self.fm.chapters_file(task_id))
        config_data = self._read_if_exists(self.fm.config_file(task_id))
        
        # 检查是否启用章节功能
        enable_chapters = config_data.get("enable_chapters", True)
        
        clips = clipping_data.get("clips", [])
        subtitle_tracks = []
        
        # 构建字幕轨道
        segments = alignment_data.get("segments", [])
        for clip in clips:
            clip_id = clip.get("id", "")
            source_segment_ids = clip.get("source_segments", [])
            clip_subtitle_segments = []
            
            for seg_id in source_segment_ids:
                seg = next((s for s in segments if s.get("id") == seg_id), None)
                if seg and seg.get("corrected_text"):
                    marks = seg.get("marks", [])
                    has_remove = any(m.get("suggestion") == "remove" for m in marks if isinstance(m, dict))
                    if not has_remove:
                        clip_subtitle_segments.append({
                            "id": seg_id,
                            "text": seg.get("corrected_text", ""),
                            "start_time": seg.get("start_time", 0),
                            "end_time": seg.get("end_time", 0),
                        })
            
            subtitle_tracks.append({
                "clip_id": clip_id,
                "segments": clip_subtitle_segments,
                "text": clip.get("text", ""),
            })
        
        # 如果禁用章节，返回空章节数据
        if not enable_chapters:
            return {
                "clips": clips,
                "subtitle_tracks": subtitle_tracks,
                "chapters": [],
                "sub_chapters": [],
                "reference_clips": self._build_clapperboard_reference_clips(task_id),
                "videos": config_data.get("videos", []),
                "script": config_data.get("script", ""),
                "enable_chapters": False,
            }
        
        return {
            "clips": clips,
            "subtitle_tracks": subtitle_tracks,
            "chapters": chapters_data.get("main_chapters", chapters_data.get("chapters", [])),
            "sub_chapters": chapters_data.get("sub_chapters", []),
            "reference_clips": self._build_clapperboard_reference_clips(task_id),
            "videos": config_data.get("videos", []),
            "script": config_data.get("script", ""),
            "enable_chapters": True,
        }

    def _build_clapperboard_reference_clips(self, task_id: str) -> list[dict[str, Any]]:
        align = self._read_if_exists(self.fm.clapperboard_alignment_file(task_id))
        imgs = self._read_if_exists(self.fm.clapperboard_images_file(task_id))
        img_by_scene = {str(v.get("scene_id")): v for v in imgs.get("items", [])}
        out: list[dict[str, Any]] = []
        for item in align.get("items", []) or []:
            scene_id = str(item.get("scene_id", ""))
            image = img_by_scene.get(scene_id)
            if not image:
                continue
            start_ms = float(item.get("start_time", 0.0) or 0.0)
            end_ms = float(item.get("end_time", start_ms) or start_ms)
            if end_ms < start_ms:
                end_ms = start_ms
            out.append(
                {
                    "scene_id": scene_id,
                    "media_type": "image",
                    "media_path": image.get("image_path", ""),
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "duration_ms": max(200.0, end_ms - start_ms),
                }
            )
        return out

    def export_jianying_draft(self, task_id: str) -> dict[str, Any]:
        """导出剪映草稿"""
        logger.info(f"[TaskService] Exporting Jianying draft: {task_id}")
        
        # 检查服务是否可用
        if not self.jianying_service.is_available():
            return {
                "success": False,
                "error": "pyJianYingDraft not available. Please install it from https://github.com/PxlSyl/pyJianYingDraft",
            }
        
        # 获取剪辑数据
        data = self._get_clipping_data(task_id)
        
        if not data["clips"]:
            return {
                "success": False,
                "error": "No clips found. Please process the task first.",
            }
        
        # 生成草稿
        result = self.jianying_service.generate_draft(
            task_id=task_id,
            clips=data["clips"],
            subtitle_tracks=data["subtitle_tracks"],
            chapters=data["chapters"],
            videos=data["videos"],
            script=data["script"],
            sub_chapters=data.get("sub_chapters", []),
            reference_clips=data.get("reference_clips", []),
        )
        
        # 保存导出结果
        if result.get("success"):
            export_result = {
                "task_id": task_id,
                "export_type": "jianying_draft",
                "export_time": self._now(),
                "draft_path": result.get("draft_path"),
                "draft_name": result.get("draft_name"),
            }
            write_json(self.fm.task_dir(task_id) / "export_jianying.json", export_result)
        
        return result

    def export_ffmpeg_video(self, task_id: str) -> dict[str, Any]:
        """导出 FFmpeg 直接生成的视频"""
        logger.info(f"[TaskService] Exporting FFmpeg video: {task_id}")
        
        # 获取剪辑数据
        data = self._get_clipping_data(task_id)
        
        if not data["clips"]:
            return {
                "success": False,
                "error": "No clips found. Please process the task first.",
            }
        
        # 生成视频
        result = self.ffmpeg_pipeline.generate_video(
            task_id=task_id,
            clips=data["clips"],
            subtitle_tracks=data["subtitle_tracks"],
            videos=data["videos"],
            chapters=data.get("chapters", []),
            sub_chapters=data.get("sub_chapters", []),
            script=data["script"],
        )
        
        # 保存导出结果
        if result.get("success"):
            export_result = {
                "task_id": task_id,
                "export_type": "ffmpeg_video",
                "export_time": self._now(),
                "video_path": result.get("video_path"),
                "video_url": result.get("video_url"),
            }
            write_json(self.fm.task_dir(task_id) / "export_ffmpeg.json", export_result)
        
        return result

    def get_export_status(self, task_id: str) -> dict[str, Any]:
        """获取导出状态"""
        task_dir = self.fm.task_dir(task_id)
        
        jianying_export = self._read_if_exists(task_dir / "export_jianying.json")
        ffmpeg_export = self._read_if_exists(task_dir / "export_ffmpeg.json")
        
        return {
            "task_id": task_id,
            "jianying_draft": jianying_export if jianying_export else None,
            "ffmpeg_video": ffmpeg_export if ffmpeg_export else None,
        }

    def get_clapperboard_status(self, task_id: str) -> dict[str, Any]:
        data = self._read_if_exists(self.fm.clapperboard_status_file(task_id))
        if not data:
            return {
                "task_id": task_id,
                "enabled": False,
                "state": "idle",
                "phase": "pending",
                "progress": 0,
                "message": "clapperboard 未启用",
                "summary": {},
            }
        return data

    async def regenerate_clapperboard_scene_image(self, task_id: str, scene_id: str) -> dict[str, Any]:
        return await self.clapperboard_orchestrator.regenerate_scene_image(task_id, scene_id)

    async def regenerate_clapperboard_scene_video(self, task_id: str, scene_id: str) -> dict[str, Any]:
        return await self.clapperboard_orchestrator.regenerate_scene_video(task_id, scene_id)

    async def regenerate_clapperboard_cover(self, task_id: str) -> dict[str, Any]:
        return await self.clapperboard_orchestrator.regenerate_cover(task_id)

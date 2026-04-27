"""Pipeline workflow orchestration."""

from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.core.model_config import ModelConfig
from app.models.asr import ASROptions, ASRResult
from app.services.asr import ASRService
from app.services.audio_service import AudioService
from app.services.chapter_service import ChapterService, merge_clips_by_chapter
from app.services.clapperboard import ClapperboardOrchestrator
from app.services.cover_orchestrator_service import CoverOrchestratorService
from app.services.export_data_service import ExportDataService
from app.services.ffmpeg_service import FFmpegService
from app.services.llm import LLMService
from app.services.remotion_generator_service import RemotionGeneratorService
from app.services.remotion_service import RemotionService
from app.services.segment_sorting_service import SegmentSortingService
from app.services.smart_editing_service import SmartEditingService
from app.services.subtitle_alignment_service import SubtitleAlignmentService
from app.services.task_manager import task_manager
from app.services.vibe import VibeProcessor
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json, write_json
from app.utils.text_utils import is_low_sentence_coverage, utc_now_iso
from app.utils.prompt_builder import build_prompt
from app.services.pipeline.remotion_builder import RemotionBuilder
from app.services.pipeline.constants import (
    DEFAULT_ASR_CONCURRENCY,
    DEFAULT_LLM_CORRECTION_CONCURRENCY,
    MAX_ASR_CONCURRENCY,
    MAX_LLM_CORRECTION_CONCURRENCY,
)
from app.services.vibe.fallback import build_passthrough_correction_item

logger = logging.getLogger(__name__)


class StepLogger:
    """Step logger for workflow progress tracking."""

    def __init__(self, task_id: str):
        self.task_id = task_id
        self.current_step_name: str | None = None
        self.current_step_index: int = 0
        from app.services.pipeline.constants import WORKFLOW_STEPS
        self.total_steps: int = len(WORKFLOW_STEPS)

    def start_step(self, step_key: str) -> None:
        """Start a new workflow step."""
        from app.services.pipeline.constants import WORKFLOW_STEPS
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
            self.current_step_name,
        )

    def log_substep(self, substep: str, current: int, total: int, extra: str = "") -> None:
        """Log substep progress."""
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
            extra_info,
        )

    def end_step(self, message: str = "") -> None:
        """End current step."""
        msg = f" | {message}" if message else ""
        logger.info(
            "[Workflow] task=%s step=[%d/%d] %s | 完成%s",
            self.task_id,
            self.current_step_index,
            self.total_steps,
            self.current_step_name,
            msg,
        )


@contextmanager
def workflow_step(task_id: str, step_key: str, step_logger: StepLogger | None = None):
    """Workflow step context manager."""
    logger_instance = step_logger or StepLogger(task_id)
    logger_instance.start_step(step_key)
    try:
        yield logger_instance
        logger_instance.end_step()
    except Exception as e:
        logger_instance.end_step(f"失败: {e}")
        raise


class PipelineService:
    """Pipeline orchestration service for video processing."""

    def __init__(
        self,
        fm: TaskFileManager,
        system_config: dict[str, Any],
        llm_config: dict[str, Any],
    ) -> None:
        self.fm = fm
        self.system_config = system_config
        self.llm_config = llm_config

        self.audio_service = AudioService()
        self.model_config = ModelConfig()
        self.asr_service = ASRService(model_config=self.model_config)
        self.llm_service = LLMService(self.model_config)
        self.subtitle_alignment_service = SubtitleAlignmentService(self.llm_service, self.llm_config)
        self.segment_sorting_service = SegmentSortingService(self.llm_service)
        self.vibe_processor = VibeProcessor(self.llm_service)
        self.chapter_service = ChapterService(self.llm_service)
        self.smart_editing_service = SmartEditingService(self.llm_service)
        self.ffmpeg_service = FFmpegService()
        self.remotion_service = RemotionService(self.system_config)
        self.remotion_generator = RemotionGeneratorService()
        self.clapperboard_orchestrator = ClapperboardOrchestrator(
            self.fm, self.system_config, self.model_config
        )
        self.cover_orchestrator = CoverOrchestratorService(self.fm, self.model_config)
        self.export_data_service = ExportDataService(self.fm, self.system_config)
        self.remotion_builder = RemotionBuilder(
            self.fm, self.ffmpeg_service, self.system_config, self.export_data_service
        )

        # Configure concurrency
        asr_cfg = self.system_config.get("asr", {})
        asr_provider = self.model_config.get_asr_provider()
        # Local providers (qwen, funasr) use concurrency 1 to avoid overloading
        if asr_provider in ("qwen", "funasr"):
            self._asr_concurrency = 1
        else:
            self._asr_concurrency = max(
                1,
                min(MAX_ASR_CONCURRENCY, int(asr_cfg.get("max_concurrency", DEFAULT_ASR_CONCURRENCY)))
            )
        self._asr_semaphore = asyncio.Semaphore(self._asr_concurrency)

        llm_cfg = self.system_config.get("llm", {})
        llm_provider = self.model_config.get_llm_provider()
        # Local LLM (ollama) uses concurrency 1 to avoid timeouts
        if llm_provider == "ollama":
            self._llm_correction_concurrency = 1
        else:
            self._llm_correction_concurrency = max(
                1,
                min(MAX_LLM_CORRECTION_CONCURRENCY, int(llm_cfg.get("correction_max_concurrency", DEFAULT_LLM_CORRECTION_CONCURRENCY)))
            )
        self._llm_correction_semaphore = asyncio.Semaphore(self._llm_correction_concurrency)

        logger.info("[PipelineService] ASR provider=%s concurrency=%d, LLM provider=%s concurrency=%d",
                    asr_provider, self._asr_concurrency, llm_provider, self._llm_correction_concurrency)

    def _update_status(
        self, task_id: str, step: str, progress: int, status: str, message: str | None = None
    ) -> None:
        write_json(
            self.fm.status_file(task_id),
            {
                "task_id": task_id,
                "step": step,
                "progress": progress,
                "status": status,
                "message": message,
                "updated_at": utc_now_iso(),
            },
        )

    def _read_if_exists(self, path: Path) -> dict[str, Any]:
        try:
            return read_json(path)
        except Exception:
            return {}

    @staticmethod
    def _build_clapperboard_script(
        original_script: str,
        correction_data: dict[str, Any] | None,
        asr_utterances_by_video: list[dict[str, Any]] | None,
    ) -> str:
        """Build best-effort script for clapperboard scene splitting.

        Priority:
        1) user input script
        2) LLM corrected_script
        3) corrected_merged_text by video
        4) ASR merged_text by video
        """
        script = str(original_script or "").strip()
        if script:
            return script

        correction = correction_data or {}
        corrected_script = str(correction.get("corrected_script", "") or "").strip()
        if corrected_script:
            return corrected_script

        utterances = correction.get("utterances_by_video", []) or []
        corrected_parts = [
            str(item.get("corrected_merged_text", "") or "").strip()
            for item in utterances
            if isinstance(item, dict)
        ]
        corrected_parts = [part for part in corrected_parts if part]
        if corrected_parts:
            return "\n".join(corrected_parts)

        asr_items = asr_utterances_by_video or []
        merged_parts = [
            str(item.get("merged_text", "") or "").strip()
            for item in asr_items
            if isinstance(item, dict)
        ]
        merged_parts = [part for part in merged_parts if part]
        if merged_parts:
            return "\n".join(merged_parts)

        return ""

    async def process_task(self, task_id: str) -> dict[str, Any]:
        """Process a task through the complete workflow."""
        config = read_json(self.fm.config_file(task_id))
        script = config.get("script", "")
        videos = config.get("videos", [])
        clapperboard_cfg = config.get("clapperboard", {})
        cover_cfg = config.get("cover", {})
        cover_enabled = bool(cover_cfg.get("enabled", False))
        clapperboard_enabled = bool(clapperboard_cfg.get("enabled", False))
        clapperboard_prepare_task: asyncio.Task | None = None
        cover_prepare_task: asyncio.Task | None = None

        if cover_enabled:
            cover_prepare_task = asyncio.create_task(
                self.cover_orchestrator.generate_cover(task_id, script, cover_cfg)
            )

        step_logger = StepLogger(task_id)

        try:
            # If user script is empty, delay clapperboard preparation until corrected_script is ready.
            if clapperboard_enabled and script.strip():
                clapperboard_prepare_task = asyncio.create_task(
                    self.clapperboard_orchestrator.prepare_initial(task_id, script, clapperboard_cfg)
                )

            task_manager.check_stop()

            # Step 1: Extract audio
            step_logger.start_step("extract_audio")
            self._update_status(task_id, "extract_audio", 10, "processing")
            audio_files = await self._extract_audio(task_id, videos, step_logger)
            step_logger.end_step(f"完成 {len(audio_files)} 个音频")

            task_manager.check_stop()

            # Step 2: ASR recognition
            step_logger.start_step("asr")
            self._update_status(task_id, "asr", 30, "processing")
            asr_result = await self._perform_asr(task_id, audio_files, step_logger)
            step_logger.end_step(f"完成 {len(asr_result['segments'])} 个片段")

            task_manager.check_stop()

            vibe_mode = config.get("vibe_mode", False)
            enable_chapters = config.get("enable_chapters", True)

            if vibe_mode:
                correction_data, chapters_data, segment_sorting_data = await self._process_vibe_mode(
                    task_id, script, asr_result["utterances_by_video"], enable_chapters, step_logger
                )
            else:
                correction_data, chapters_data, segment_sorting_data = await self._process_normal_mode(
                    task_id, script, asr_result["utterances_by_video"], enable_chapters, step_logger
                )

            if clapperboard_enabled and clapperboard_prepare_task is None:
                clapperboard_script = self._build_clapperboard_script(
                    script,
                    correction_data,
                    asr_result.get("utterances_by_video", []),
                )
                if clapperboard_script:
                    clapperboard_prepare_task = asyncio.create_task(
                        self.clapperboard_orchestrator.prepare_initial(
                            task_id,
                            clapperboard_script,
                            clapperboard_cfg,
                        )
                    )
                else:
                    logger.warning(
                        "[PipelineService] Clapperboard enabled but no script available after correction: task=%s",
                        task_id,
                    )

            task_manager.check_stop()

            # Step: Subtitle alignment
            step_logger.start_step("subtitle_alignment")
            alignment_result = await self._perform_alignment(
                task_id, correction_data, asr_result["utterances_by_video"], asr_result["segments"],
                clapperboard_enabled, clapperboard_cfg, clapperboard_prepare_task
            )
            step_logger.end_step(f"对齐={len(alignment_result['segments'])} 片段")

            task_manager.check_stop()

            # Step: Smart editing
            alignment_result = await self._apply_smart_editing(
                task_id, config, correction_data, alignment_result, step_logger
            )

            task_manager.check_stop()

            # Step: Apply chapters
            correction_data, alignment_result = await self._apply_chapters(
                task_id, enable_chapters, chapters_data, correction_data, alignment_result, step_logger
            )

            task_manager.check_stop()

            # Step: Chapter/Clip merge
            clipping_data = await self._perform_clip_merge(
                task_id, config, enable_chapters, alignment_result["segments"], chapters_data, correction_data, step_logger
            )

            task_manager.check_stop()

            # Step: FFmpeg clip
            subtitle_tracks = await self._perform_ffmpeg_clip(
                task_id, videos, clipping_data["clips"], alignment_result["segments"], step_logger
            )

            task_manager.check_stop()

            # Wait for cover generation
            cover_result = await self._wait_for_cover(cover_prepare_task, cover_enabled, step_logger)

            task_manager.check_stop()

            # Step: Build Remotion
            step_logger.start_step("build_remotion")
            self._update_status(task_id, "build_remotion", 85, "processing")
            remotion_input = self.remotion_builder.build(
                task_id, clipping_data["clips"], subtitle_tracks, chapters_data,
                videos, alignment_result["segments"], clapperboard_cfg, cover_result
            )
            write_json(self.fm.remotion_file(task_id), remotion_input)
            step_logger.end_step("完成")

            task_manager.check_stop()

            # Step: Generate Remotion project
            step_logger.start_step("generate_remotion_project")
            self._update_status(task_id, "generate_remotion_project", 90, "processing")
            project_dir = self.remotion_generator.generate_project(task_id, remotion_input)
            step_logger.end_step(f"项目目录: {project_dir}")

            # Build result
            result = {
                "task_id": task_id,
                "final_script": clipping_data.get("final_script", script),
                "video_order": clipping_data.get("video_order", []),
                "clips": clipping_data["clips"],
                "chapters": chapters_data.get("chapters", []) if enable_chapters else [],
                "remotion_input_path": str(self.fm.remotion_file(task_id)),
                "remotion_project_dir": str(project_dir),
                "render_output": {},
                "preview_ready": True,
                "enable_chapters": enable_chapters,
                "clapperboard_enabled": clapperboard_enabled,
                "cover": cover_result,
            }
            write_json(self.fm.task_dir(task_id) / "result.json", result)
            self._update_status(task_id, "completed", 100, "completed")
            logger.info("task[%s] completed", task_id)
            return result

        except Exception as exc:
            logger.exception("task processing failed: task_id=%s", task_id)
            self._update_status(task_id, "failed", 100, "failed", message=str(exc))
            raise

    async def _extract_audio(
        self, task_id: str, videos: list[dict], step_logger: StepLogger
    ) -> list[dict[str, Any]]:
        """Extract audio from videos in parallel."""
        total_videos = len(videos)

        async def extract_one(i: int, video: dict) -> dict[str, Any]:
            video_path = self.fm.task_dir(task_id) / video["original_path"]
            audio_path = self.fm.task_dir(task_id) / "audio" / f"video_{video['index']}.wav"
            step_logger.log_substep("提取音频", i + 1, total_videos, f"video_{video['index']}")
            await asyncio.to_thread(
                self.audio_service.extract_wav_16k_mono,
                video_path=video_path,
                output_path=audio_path,
            )
            return {"video_index": video["index"], "audio_path": str(audio_path)}

        results = await asyncio.gather(*(extract_one(i, v) for i, v in enumerate(videos)))
        return sorted(results, key=lambda x: x["video_index"])

    async def _perform_asr(
        self, task_id: str, audio_files: list[dict], step_logger: StepLogger
    ) -> dict[str, Any]:
        """Perform ASR recognition."""
        asr_segments: list[dict[str, Any]] = []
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
            raw = result.raw_response or {}
            final_utterances = raw.get("result", {}).get("utterances", []) if isinstance(raw, dict) else []
            merged_text = "".join([u.get("text", "") for u in final_utterances])
            utterances_by_video.append(
                {
                    "video_index": item["video_index"],
                    "utterances": final_utterances,
                    "merged_text": merged_text,
                }
            )

        asr_data = {
            "task_id": task_id,
            "generated_at": utc_now_iso(),
            "total_segments": len(asr_segments),
            "segments": asr_segments,
            "utterances_by_video": utterances_by_video,
        }
        write_json(self.fm.asr_file(task_id), asr_data)
        return asr_data

    async def _process_vibe_mode(
        self, task_id: str, script: str, utterances_by_video: list[dict],
        enable_chapters: bool, step_logger: StepLogger
    ) -> tuple[dict, dict, dict]:
        """Process vibe mode."""
        step_logger.start_step("vibe_editing")
        self._update_status(task_id, "vibe_editing", 40, "processing", message="Vibe模式：排序+校正+分段...")

        vibe_result = await self.vibe_processor.process(script=script, utterances_by_video=utterances_by_video)

        segment_sorting_data = vibe_result["segment_sorting"]
        segment_sorting_data["task_id"] = task_id
        segment_sorting_data["generated_at"] = utc_now_iso()
        write_json(self.fm.segment_sorting_file(task_id), segment_sorting_data)

        correction_data = vibe_result["correction"]
        correction_data["task_id"] = task_id
        correction_data["vibe_mode"] = True
        write_json(self.fm.correction_file(task_id), correction_data)

        chapters_data = vibe_result["chapters"] if enable_chapters else {
            "total_chapters": 0, "chapters": [], "sentence_marks": []
        }

        step_logger.end_step(
            f"Vibe完成：排序={len(segment_sorting_data.get('mappings', []))}, "
            f"校正={sum(len(v.get('sentences', [])) for v in correction_data.get('utterances_by_video', []))}, "
            + (f"章节={chapters_data.get('total_chapters', 0)}" if enable_chapters else "章节=已禁用")
        )

        vibe_msg = f"Vibe模式完成，章节数={chapters_data.get('total_chapters', 0)}" if enable_chapters else "Vibe模式完成，章节功能已禁用"
        self._update_status(task_id, "vibe_editing", 52, "completed", message=vibe_msg)

        return correction_data, chapters_data, segment_sorting_data

    async def _process_normal_mode(
        self, task_id: str, script: str, utterances_by_video: list[dict],
        enable_chapters: bool, step_logger: StepLogger
    ) -> tuple[dict, dict, dict]:
        """Process normal mode."""
        # Segment sorting
        self._update_status(task_id, "llm_segment_sorting", 40, "processing", message="按参考文案排序ASR片段...")
        segment_sorting_data = await self.segment_sorting_service.sort_segments(
            script=script, utterances_by_video=utterances_by_video
        )
        segment_sorting_data["task_id"] = task_id
        segment_sorting_data["generated_at"] = utc_now_iso()
        write_json(self.fm.segment_sorting_file(task_id), segment_sorting_data)

        sorted_utterances_by_video = segment_sorting_data.get("sorted_utterances_by_video", utterances_by_video)
        sorting_msg = f"已排序片段={len(sorted_utterances_by_video)}"
        self._update_status(task_id, "llm_segment_sorting", 45, "completed", message=sorting_msg)

        task_manager.check_stop()

        # Correction
        step_logger.start_step("llm_correction")
        self._update_status(task_id, "llm_correction", 50, "processing")
        correction_data = await self._perform_correction(task_id, script, sorted_utterances_by_video, step_logger)
        step_logger.end_step(f"完成 {correction_data.get('summary', {}).get('chunks', 0)} 个段落")

        task_manager.check_stop()

        # Chapters
        chapters_data = {"total_chapters": 0, "chapters": [], "sentence_marks": []}
        if enable_chapters:
            step_logger.start_step("llm_chapters")
            self._update_status(task_id, "llm_chapters", 52, "processing", message="章节分段中...")
            chapters_data = await self.chapter_service.segment_chapters(correction_data)
            chapter_msg = f"章节数={len(chapters_data.get('chapters', []))}"
            self._update_status(task_id, "llm_chapters", 58, "completed", message=chapter_msg)
            step_logger.end_step(f"章节={len(chapters_data.get('chapters', []))} 个")

        return correction_data, chapters_data, segment_sorting_data

    async def _perform_correction(
        self, task_id: str, script: str, sorted_utterances_by_video: list[dict], step_logger: StepLogger
    ) -> dict[str, Any]:
        """Perform text correction."""
        from app.config import load_prompt_template

        correction_prompt = load_prompt_template("correction_prompt.json")
        total_chunks = len(sorted_utterances_by_video)
        has_user_script = bool(script.strip())

        async def correct_one_chunk(item: dict[str, Any], index: int) -> dict[str, Any]:
            async with self._llm_correction_semaphore:
                step_logger.log_substep("文本校正", index + 1, total_chunks, f"paragraph_{item.get('paragraph_index', index)}")
                # 单视频时使用完整脚本；多视频时用各视频对应的段落（matched_script_paragraph 为空则降级到完整脚本）
                chunk_script = (item.get("matched_script_paragraph") if total_chunks > 1 else None) or script
                chunk_merged_text_by_video = [
                    {"video_index": item.get("video_index"), "merged_text": item.get("merged_text", "")}
                ]
                c_system, c_user, c_response_format = build_prompt(
                    correction_prompt,
                    script_mode="user_script" if has_user_script else "asr_only",
                    script=chunk_script,
                    merged_text_by_video=chunk_merged_text_by_video,
                    json_schema=correction_prompt.get("json_schema", {}),
                )
                chunk_result = await self.llm_service.chat_json(c_system, c_user, response_format=c_response_format)
                return {
                    "video_index": item.get("video_index"),
                    "paragraph_index": int(item.get("paragraph_index", 0) or 0),
                    "input_order": int(item.get("input_order", 0) or 0),
                    "source_item": item,
                    "source_utterance_count": len(item.get("utterances", []) or []),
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
            expected_count = int(chunk.get("source_utterance_count", 0) or 0)
            actual_count = sum(len(v.get("sentences", []) or []) for v in chunk_utterances if isinstance(v, dict))

            source_item = chunk.get("source_item", {}) if isinstance(chunk.get("source_item", {}), dict) else {}

            if not chunk_utterances:
                fallback_item = build_passthrough_correction_item(
                    source_item=source_item,
                    corrected_merged_text=str(result.get("corrected_script", "") or ""),
                )
                chunk_utterances = [fallback_item]
                logger.warning(
                    "[PipelineService] Empty correction result, fallback to ASR passthrough: "
                    "task=%s video=%s expected=%d actual=%d",
                    task_id, chunk.get("video_index"), expected_count, actual_count
                )
            elif is_low_sentence_coverage(expected_count, actual_count):
                fallback_item = build_passthrough_correction_item(
                    source_item=source_item,
                    corrected_merged_text=str(result.get("corrected_script", "") or ""),
                )
                chunk_utterances = [fallback_item]
                logger.warning(
                    "[PipelineService] Low correction sentence coverage, fallback to ASR passthrough: "
                    "task=%s video=%s expected=%d actual=%d",
                    task_id, chunk.get("video_index"), expected_count, actual_count
                )

            if chunk_utterances:
                merged_utterances_by_video.extend(chunk_utterances)
            corrected_piece = chunk_utterances[0].get("corrected_merged_text", "") if chunk_utterances else ""
            if not corrected_piece:
                corrected_piece = result.get("corrected_script", "")
            if corrected_piece:
                corrected_script_parts.append(corrected_piece)

        correction_data = {
            "corrected_script": "\n".join(corrected_script_parts) if corrected_script_parts else script,
            "utterances_by_video": merged_utterances_by_video,
            "summary": {
                "chunks": len(correction_chunk_results),
                "concurrency": getattr(self, "_llm_correction_concurrency", 1),
            },
            "input_mode": "user_script" if has_user_script else "asr_only",
        }

        for video_item in correction_data.get("utterances_by_video", []) or []:
            video_index = int(video_item.get("video_index", -1))
            for sentence_index, sentence in enumerate(video_item.get("sentences", []) or []):
                sentence["sentence_index"] = sentence_index
                sentence["video_index"] = video_index
                expected_id = f"{video_index}-{sentence_index}"
                if not sentence.get("id") or sentence.get("id") != expected_id:
                    sentence["id"] = expected_id

        correction_data["task_id"] = task_id
        write_json(self.fm.correction_file(task_id), correction_data)
        return correction_data

    async def _perform_alignment(
        self, task_id: str, correction_data: dict, utterances_by_video: list[dict],
        asr_segments: list[dict], clapperboard_enabled: bool, clapperboard_cfg: dict,
        clapperboard_prepare_task: asyncio.Task | None
    ) -> dict[str, Any]:
        """Perform subtitle alignment."""
        self._update_status(task_id, "subtitle_alignment", 60, "processing", message="字幕时间轴对齐中...")

        alignment_result = await self.subtitle_alignment_service.align(
            correction_data=correction_data,
            asr_utterances_by_video=utterances_by_video,
            asr_segments=asr_segments,
        )

        alignment_data = {
            "task_id": task_id,
            "generated_at": utc_now_iso(),
            "strategy": alignment_result.get("strategy", "A"),
            "segments": alignment_result.get("segments", []),
            "llm_calls": alignment_result.get("llm_calls", 0),
        }
        variants = alignment_result.get("variants")
        if variants and self.llm_config.get("subtitle_alignment", {}).get("compare_all", False):
            alignment_data["variants"] = variants
        write_json(self.fm.alignment_file(task_id), alignment_data)

        if clapperboard_enabled and clapperboard_prepare_task is not None:
            await clapperboard_prepare_task
            await self.clapperboard_orchestrator.align_scene_durations(
                task_id, alignment_data.get("segments", [])
            )
            if not bool(clapperboard_cfg.get("image_only", True)):
                await self.clapperboard_orchestrator.generate_scene_videos(task_id)

        strategy = alignment_result.get("strategy", "A")
        llm_calls = alignment_result.get("llm_calls", 0)
        alignment_msg = f"策略={strategy}, 片段={len(alignment_data['segments'])}, LLM调用={llm_calls}"
        self._update_status(task_id, "subtitle_alignment", 58, "completed", message=alignment_msg)

        return alignment_data

    async def _apply_smart_editing(
        self, task_id: str, config: dict, correction_data: dict,
        alignment_result: dict, step_logger: StepLogger
    ) -> dict[str, Any]:
        """Apply smart editing if enabled."""
        smart_editing_strategy = config.get("smart_editing_strategy", "none")
        if smart_editing_strategy not in ("none", "optimize", "condense"):
            smart_editing_strategy = "none"

        if smart_editing_strategy == "none":
            return alignment_result

        step_logger.start_step("smart_editing")
        self._update_status(task_id, "smart_editing", 59, "processing",
                           message=f"智能剪辑中 ({'优化' if smart_editing_strategy == 'optimize' else '精简'})...")

        editing_data = await self.smart_editing_service.edit_content(correction_data, strategy=smart_editing_strategy)

        alignment_segments = alignment_result.get("segments", [])
        correction_data, alignment_segments = self.smart_editing_service.apply_editing_marks(
            correction_data, editing_data, alignment_segments
        )
        alignment_result["segments"] = alignment_segments

        editing_data["task_id"] = task_id
        write_json(self.fm.smart_editing_file(task_id), editing_data)
        write_json(self.fm.correction_file(task_id), correction_data)

        editing_msg = (f"策略={'优化' if smart_editing_strategy == 'optimize' else '精简'}, "
                      f"删除={editing_data['edited_stats']['removed_sentences']}/"
                      f"{editing_data['original_stats']['total_sentences']}")
        self._update_status(task_id, "smart_editing", 59, "completed", message=editing_msg)
        step_logger.end_step(f"删除={editing_data['edited_stats']['removed_sentences']}/"
                            f"{editing_data['original_stats']['total_sentences']} 句子")

        return alignment_result

    async def _apply_chapters(
        self, task_id: str, enable_chapters: bool, chapters_data: dict,
        correction_data: dict, alignment_result: dict, step_logger: StepLogger
    ) -> tuple[dict, dict]:
        """Apply chapter marks."""
        if not enable_chapters:
            step_logger.log_substep("章节边界", 0, 0, "已禁用")
            empty_chapters_data = {"total_chapters": 0, "chapters": [], "sentence_marks": [], "task_id": task_id}
            write_json(self.fm.chapters_file(task_id), empty_chapters_data)
            return correction_data, alignment_result

        self._update_status(task_id, "llm_chapters", 60, "processing", message="应用章节边界...")

        alignment_segments = alignment_result.get("segments", [])
        correction_data, updated_alignment_segments = self.chapter_service.apply_chapter_marks(
            correction_data, chapters_data, alignment_segments=alignment_segments
        )

        chapters_data["task_id"] = task_id
        logger.info("task[%s] llm_chapters: done chapters=%d", task_id, len(chapters_data.get("chapters", [])))
        write_json(self.fm.chapters_file(task_id), chapters_data)
        write_json(self.fm.correction_file(task_id), correction_data)

        chapter_msg = f"章节数={len(chapters_data.get('chapters', []))}"
        self._update_status(task_id, "llm_chapters", 68, "completed", message=chapter_msg)

        alignment_result["segments"] = updated_alignment_segments
        write_json(self.fm.alignment_file(task_id), alignment_result)

        return correction_data, alignment_result

    async def _perform_clip_merge(
        self, task_id: str, config: dict, enable_chapters: bool,
        alignment_segments: list[dict], chapters_data: dict, correction_data: dict,
        step_logger: StepLogger
    ) -> dict[str, Any]:
        """Perform clip/chapter merge."""
        pause_threshold = float(config.get("pause_threshold", 0.8))
        safety_margin = float(config.get("safety_margin", 0.1))
        pause_threshold_ms = pause_threshold * 1000.0
        safety_margin_ms = safety_margin * 1000.0

        step_key = "chapter_merge" if enable_chapters else "clip_merge"
        step_logger.start_step(step_key)
        self._update_status(task_id, step_key, 70, "processing",
                           message="章节合并中..." if enable_chapters else "简单合并片段...")

        padding_ms = int(self.system_config.get("clip_merge", {}).get("padding_ms", 100))
        clipping_data = merge_clips_by_chapter(
            alignment_segments, padding_ms=padding_ms,
            pause_threshold_ms=pause_threshold_ms, safety_margin_ms=safety_margin_ms
        )

        clipping_data["chapters"] = chapters_data.get("chapters", []) if enable_chapters else []
        clipping_data["final_script"] = correction_data.get("corrected_script", config.get("script", ""))
        clipping_data["task_id"] = task_id

        write_json(self.fm.clipping_file(task_id), clipping_data)
        clip_count = len(clipping_data.get("clips", []))
        removed_count = len(clipping_data.get("removed_content", []))
        step_logger.end_step(f"生成={clip_count} 片段, 删除={removed_count} 内容, "
                            f"停顿阈值={pause_threshold}s, 安全时间={safety_margin}s")
        clip_msg = f"片段数={clip_count}, 删除={removed_count}, 停顿阈值={pause_threshold}s, 安全时间={safety_margin}s"
        self._update_status(task_id, step_key, 78, "completed", message=clip_msg)

        return clipping_data

    async def _perform_ffmpeg_clip(
        self, task_id: str, videos: list[dict], clips: list[dict],
        segments: list[dict], step_logger: StepLogger
    ) -> list[dict[str, Any]]:
        """Perform FFmpeg clip operations in parallel."""
        step_logger.start_step("ffmpeg_clip")
        self._update_status(task_id, "ffmpeg_clip", 80, "processing")
        total_clips = len(clips)

        task_manager.check_stop()

        # 限制并发 ffmpeg 进程数，避免磁盘 I/O 争用
        ffmpeg_sem = asyncio.Semaphore(4)
        completed_count = 0
        count_lock = asyncio.Lock()

        async def clip_one(i: int, clip: dict) -> dict[str, Any]:
            nonlocal completed_count

            video_index = int(clip["video_index"])
            src_video = next(v for v in videos if v["index"] == video_index)
            src_path = self.fm.task_dir(task_id) / src_video["original_path"]

            clip_id = clip.get("id", f"clip_{video_index}")
            clip_start = float(clip["time_range"]["start"])
            clip_end = float(clip["time_range"]["end"])
            out_path = self.fm.task_dir(task_id) / "segments" / f"{clip_id}.mp4"
            sub_path = self.fm.task_dir(task_id) / "subtitles" / f"{clip_id}.srt"

            async with ffmpeg_sem:
                await asyncio.to_thread(self.ffmpeg_service.clip_video, src_path, clip_start, clip_end, out_path)
                await asyncio.to_thread(
                    self.ffmpeg_service.write_simple_srt, sub_path, clip.get("text", ""), max(0.2, clip_end - clip_start)
                )

            async with count_lock:
                completed_count += 1
                current = completed_count
            if current % 5 == 0 or current == total_clips:
                step_logger.log_substep("视频裁剪", current, total_clips, clip_id)
                progress_msg = f"已完成 {current}/{total_clips}: {clip_id}"
                self._update_status(task_id, "ffmpeg_clip", 80 + min(5, (current * 5 // max(1, total_clips))),
                                   "processing", message=progress_msg)

            clip_subtitle_segments = []
            source_segment_ids = clip.get("source_segments", [])
            for seg_id in source_segment_ids:
                seg = next((s for s in segments if s.get("id") == seg_id), None)
                if seg and seg.get("corrected_text"):
                    marks = seg.get("marks", [])
                    has_remove = any(m.get("suggestion") == "remove" for m in marks if isinstance(m, dict))
                    if not has_remove:
                        clip_subtitle_segments.append({
                            "id": seg_id, "text": seg.get("corrected_text", ""),
                            "start_time": seg.get("start_time", 0), "end_time": seg.get("end_time", 0),
                        })

            return {
                "clip_id": clip_id, "video_index": video_index,
                "chapter_index": clip.get("chapter_index"),
                "subtitle_path": str(sub_path), "text": clip.get("text", ""),
                "segments": clip_subtitle_segments, "clip_start_time": clip_start,
            }

        subtitle_tracks = list(await asyncio.gather(*(clip_one(i, c) for i, c in enumerate(clips))))
        step_logger.end_step(f"完成 {total_clips} 个片段")
        return subtitle_tracks

    async def _wait_for_cover(
        self, cover_prepare_task: asyncio.Task | None, cover_enabled: bool, step_logger: StepLogger
    ) -> dict[str, Any]:
        """Wait for cover generation to complete."""
        if cover_enabled and cover_prepare_task is not None:
            try:
                cover_result = await cover_prepare_task
                if cover_result.get("status") == "completed":
                    step_logger.end_step("封面生成完成")
                else:
                    logger.warning("[PipelineService] cover generation failed, continue workflow: %s", cover_result.get("error"))
                return cover_result
            except Exception as e:
                logger.warning("[PipelineService] cover generation exception: %s", e)

        return {"task_id": "", "enabled": False, "status": "disabled"}

    def get_status(self, task_id: str) -> dict[str, Any]:
        return self._read_if_exists(self.fm.status_file(task_id))

    def get_result(self, task_id: str) -> dict[str, Any]:
        return read_json(self.fm.task_dir(task_id) / "result.json")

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
            "cover": self._read_if_exists(self.fm.cover_status_file(task_id)),
            "clapperboard": self.clapperboard_orchestrator.get_bundle(task_id),
            "result": self._read_if_exists(task_dir / "result.json"),
        }

    async def render_task(self, task_id: str) -> dict[str, Any]:
        """Render video after user confirmation."""
        remotion_input = self._read_if_exists(self.fm.remotion_file(task_id))
        if not remotion_input:
            raise FileNotFoundError("remotion_input.json not found, process task first")

        self._update_status(task_id, "remotion_render", 98, "processing")

        project_dir = self.remotion_generator.project_dir(task_id)
        if not project_dir.exists():
            project_dir = self.remotion_generator.generate_project(task_id, remotion_input)

        render_output = await self.remotion_service.render_project(project_dir, remotion_input)

        result_path = self.fm.task_dir(task_id) / "result.json"
        result = self._read_if_exists(result_path)
        result["task_id"] = task_id
        result["render_output"] = render_output
        write_json(result_path, result)

        self._update_status(task_id, "completed", 100, "completed")
        return render_output

    def get_preview_info(self, task_id: str) -> dict[str, Any]:
        """Get preview information."""
        project_dir = self.remotion_generator.project_dir(task_id)
        remotion_input = self._read_if_exists(self.fm.remotion_file(task_id))

        if not remotion_input:
            raise FileNotFoundError("remotion_input.json not found, process task first")

        composition = remotion_input.get("composition", {}) if isinstance(remotion_input, dict) else {}
        fps = int(composition.get("fps", 30) or 30)
        clipping_data = self._read_if_exists(self.fm.clipping_file(task_id))
        clips = clipping_data.get("clips", []) if isinstance(clipping_data, dict) else []
        refreshed_pip_tracks = self.export_data_service.build_pip_tracks(task_id, fps, clips)

        tracks = remotion_input.setdefault("tracks", {})
        current_pip_tracks = tracks.get("video_pip", [])
        pip_tracks_changed = refreshed_pip_tracks != current_pip_tracks
        if pip_tracks_changed:
            tracks["video_pip"] = refreshed_pip_tracks
            write_json(self.fm.remotion_file(task_id), remotion_input)
            logger.info("[get_preview_info] Refreshed clapperboard PiP tracks: task=%s old=%d new=%d",
                       task_id, len(current_pip_tracks) if isinstance(current_pip_tracks, list) else 0, len(refreshed_pip_tracks))

        if not project_dir.exists() or pip_tracks_changed:
            logger.info("[get_preview_info] Generating project for task: %s", task_id)
            project_dir = self.remotion_generator.generate_project(task_id, remotion_input)

        node_modules_path = project_dir / "node_modules"
        node_modules_exists = node_modules_path.exists() or node_modules_path.is_symlink()

        if not node_modules_exists:
            try:
                self.remotion_generator._link_shared_node_modules(project_dir)
                node_modules_exists = node_modules_path.exists() or node_modules_path.is_symlink()
            except Exception as e:
                logger.warning("[get_preview_info] Failed to link node_modules: %s", e)

        preview_port = 3001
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
        """Get project directory."""
        return self.remotion_generator.project_dir(task_id)

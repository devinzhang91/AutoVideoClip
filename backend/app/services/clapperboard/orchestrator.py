"""Clapperboard orchestrator - main coordinator."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from app.config import load_prompt_template
from app.core.model_config import ModelConfig
from app.services.clapperboard.aligner import SceneAligner
from app.services.clapperboard.constants import MAX_IMAGE_MODE_DURATION_MS
from app.services.clapperboard.cover_builder import CoverBuilder
from app.services.clapperboard.ffmpeg_helper import FFmpegHelper
from app.services.clapperboard.image_generator import ImageGenerator
from app.services.clapperboard.manifest import ManifestManager
from app.services.clapperboard.prompt_builder import PromptBuilder
from app.services.clapperboard.scene_splitter import SceneSplitter
from app.services.clapperboard.video_generator import VideoGenerator
from app.services.llm import LLMService
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json, write_json
from app.utils.text_utils import safe_float, utc_now_iso

logger = logging.getLogger(__name__)


class ClapperboardOrchestrator:
    """Orchestrates clapperboard scene generation workflow."""

    def __init__(
        self,
        fm: TaskFileManager,
        system_config: dict[str, Any],
        model_config: ModelConfig,
    ) -> None:
        self.fm = fm
        self.system_config = system_config
        self.model_config = model_config
        self.llm_service = LLMService(model_config)

        # Initialize components
        self.scene_splitter = SceneSplitter(system_config)
        self.prompt_builder = PromptBuilder()
        self.image_generator = ImageGenerator(model_config)
        self.video_generator = VideoGenerator(model_config)
        self.aligner = SceneAligner(self.llm_service)
        self.cover_builder = CoverBuilder(fm)
        self.manifest = ManifestManager(fm)

        self.clapper_prompts = load_prompt_template("clapperboard_prompts.json")

    def _write_status(
        self, task_id: str, *, state: str, phase: str, progress: int, message: str = "", summary: dict[str, Any] | None = None
    ) -> None:
        payload = {
            "task_id": task_id,
            "enabled": True,
            "state": state,
            "phase": phase,
            "progress": max(0, min(100, int(progress))),
            "message": message,
            "updated_at": utc_now_iso(),
            "summary": summary or {},
        }
        write_json(self.fm.clapperboard_status_file(task_id), payload)

    async def prepare_initial(self, task_id: str, script: str, config: dict[str, Any]) -> None:
        """Prepare initial clapperboard assets."""
        enabled = bool(config.get("enabled", False))
        if not enabled:
            return

        # Resolve max scenes
        task_config = read_json(self.fm.config_file(task_id)) if self.fm.config_file(task_id).exists() else {}
        total_duration_sec = sum(
            max(0.0, safe_float(video.get("duration", 0.0), 0.0))
            for video in task_config.get("videos", [])
            if isinstance(video, dict)
        )
        max_scenes_info = self.scene_splitter.resolve_max_scenes(script, config, total_duration_sec=total_duration_sec)

        resolved_config = {**config, **{
            "max_scenes_mode": max_scenes_info["mode"],
            "resolved_max_scenes": max_scenes_info["value"],
            "resolved_max_scenes_source": max_scenes_info["source"],
            "script_estimated_max_scenes": max_scenes_info["script_estimate"],
            "video_duration_sec": max_scenes_info["video_duration_sec"],
        }}
        write_json(self.fm.clapperboard_config_file(task_id), resolved_config)
        config = resolved_config

        # Scene splitting
        self._write_status(task_id, state="running", phase="splitting", progress=5, message="分镜切分中")
        scenes = self._split_scenes(script, max_scenes=max_scenes_info["value"])

        scenes_payload = {
            "task_id": task_id,
            "summary": script[:120],
            "keywords": [],
            "max_scenes": max_scenes_info,
            "scenes": scenes,
        }
        write_json(self.fm.clapperboard_scenes_file(task_id), scenes_payload)

        # Prompt generation
        self._write_status(task_id, state="running", phase="prompting", progress=15, message="分镜Prompt生成中", summary={"scene_total": len(scenes)})
        prompt_style = str(config.get("prompt_style", "扁平矢量"))

        # Get article summary and keywords from scene splitter result
        article_summary = scenes_payload.get("summary", script[:200])
        article_keywords = scenes_payload.get("keywords", [])
        if isinstance(article_keywords, list):
            article_keywords = ", ".join(article_keywords)

        # Generate image prompts using LLM
        image_prompts = await self._generate_image_prompts_with_llm(
            scenes, article_summary, article_keywords, prompt_style
        )
        video_prompts = self.prompt_builder.build_video_prompts(image_prompts)

        write_json(self.fm.clapperboard_prompts_file(task_id), {
            "task_id": task_id,
            "items": image_prompts,
            "style": prompt_style,
            "pipeline": "scene_text_to_image_prompt",
        })
        write_json(self.fm.clapperboard_video_prompts_file(task_id), {
            "task_id": task_id,
            "items": video_prompts,
            "pipeline": "image_prompt_to_video_prompt",
        })

        # Image generation
        self._write_status(task_id, state="running", phase="image_generating", progress=30, message="分镜图片生成中")
        await self._generate_images(task_id, scenes, image_prompts, config)

        # Initialize empty videos file
        write_json(self.fm.clapperboard_videos_file(task_id), {"task_id": task_id, "items": []})

        # Build cover
        cover_payload = self.cover_builder.build(task_id, script, scenes, bool(config.get("enable_cover", True)))

        self.manifest.write(task_id)
        self._write_status(
            task_id,
            state="running",
            phase="waiting_alignment",
            progress=45,
            message="等待步骤5字幕时间轴对齐",
            summary={"scene_total": len(scenes), "scene_images_done": len(scenes), "cover_done": cover_payload.get("status") == "completed"},
        )

    def _split_scenes(self, script: str, max_scenes: int | None = None) -> list[dict[str, Any]]:
        """Split script into scenes."""
        return self.scene_splitter.split_script(script, max_scenes)

    async def _generate_image_prompts_with_llm(
        self,
        scenes: list[dict[str, Any]],
        article_summary: str,
        article_keywords: str,
        style: str,
    ) -> list[dict[str, Any]]:
        """Generate image prompts using LLM for each scene.

        All prompts must be generated by LLM. If LLM fails, retry until success.
        """
        style_description = self.prompt_builder.resolve_style_description(style)
        prompts_config = self.prompt_builder.prompts

        system_prompt = prompts_config.get("prompt_generator", {}).get("system_message", "")
        user_template = prompts_config.get("prompt_generator", {}).get("user_prompt_template", "")
        json_schema = prompts_config.get("prompt_generator", {}).get("json_schema", {})
        json_schema_rendered = json.dumps(json_schema, ensure_ascii=False, indent=2)
        response_format = prompts_config.get("prompt_generator", {}).get("response_format", {})

        results = []
        logger.info("[Clapperboard] Starting image prompt generation for %d scenes with LLM", len(scenes))

        for scene in scenes:
            scene_id = scene.get("scene_id")
            segment_text = scene.get("text", "")

            # Format user prompt
            user_prompt = user_template.format(
                article_summary=article_summary,
                article_keywords=article_keywords,
                segment_text=segment_text,
                style_description=style_description,
                json_schema=json_schema_rendered,
            )

            # Try LLM with retries - must succeed, no fallback allowed
            max_retries = 3
            image_prompt = ""
            last_error = None

            for attempt in range(max_retries):
                try:
                    result = await self.llm_service.chat_json(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        response_format=response_format,
                        required_fields=["prompt"],
                        task_info=f"image_prompt_scene_{scene_id}",
                    )
                    logger.info(
                        "[Clapperboard] LLM raw result for scene %s: type=%s content=%s",
                        scene_id,
                        type(result).__name__,
                        str(result)[:200],
                    )
                    image_prompt = str(result.get("prompt", "")).strip()
                    logger.info("[Clapperboard] Extracted prompt for scene %s: '%s'", scene_id, image_prompt[:100])
                    logger.info(
                        "[Clapperboard] LLM generated prompt for scene %s (attempt %d/%d)",
                        scene_id,
                        attempt + 1,
                        max_retries,
                    )
                    break
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "[Clapperboard] LLM failed for scene %s (attempt %d/%d): %s",
                        scene_id,
                        attempt + 1,
                        max_retries,
                        exc,
                    )
                    if attempt < max_retries - 1:
                        await asyncio.sleep(2 ** attempt)  # Exponential backoff

            # If all retries failed, raise error - no fallback allowed
            if not image_prompt:
                error_msg = f"Last error: {last_error}" if last_error else "All retries exhausted"
                raise RuntimeError(
                    f"Failed to generate image prompt for scene {scene_id} after {max_retries} retries. "
                    f"{error_msg}"
                )

            results.append({
                "scene_id": scene_id,
                "status": "completed",
                "source_text": segment_text,
                "image_prompt": image_prompt,
            })

        logger.info("[Clapperboard] Image prompt generation complete: %d/%d scenes generated by LLM",
                    len(results), len(scenes))
        return results

    async def _generate_images(
        self, task_id: str, scenes: list[dict], image_prompts: list[dict], config: dict[str, Any]
    ) -> None:
        """Generate images for all scenes."""
        from app.services.clapperboard.constants import MAX_IMAGE_GENERATION_CONCURRENCY, MAX_IMAGE_GENERATION_RETRIES

        image_model = self.image_generator._resolve_model(config)
        image_size = self.image_generator._resolve_size(config)
        prompt_by_scene = {str(x.get("scene_id")): x for x in image_prompts}

        sem = asyncio.Semaphore(MAX_IMAGE_GENERATION_CONCURRENCY)

        async def gen_one(scene: dict[str, Any]) -> dict[str, Any]:
            scene_id = scene.get("scene_id")
            image_path = self.fm.clapperboard_images_dir(task_id) / f"{scene_id}.png"
            prompt = str((prompt_by_scene.get(str(scene_id)) or {}).get("image_prompt", "")).strip()

            async with sem:
                for attempt in range(MAX_IMAGE_GENERATION_RETRIES):
                    result = await self.image_generator.generate(
                        prompt, image_model, image_size, image_path, task_info=f"scene_{scene_id}"
                    )
                    if result.get("success"):
                        return {
                            "scene_id": scene_id,
                            "image_path": str(image_path),
                            "status": "completed",
                            "image_prompt": prompt,
                            "model": image_model,
                            "size": image_size,
                            "generation_mode": "text_to_image",
                            "error": "",
                            "generated_at": utc_now_iso(),
                        }
                    logger.warning("[Clapperboard] image generation attempt %d failed for scene %s: %s", attempt + 1, scene_id, result.get("error", ""))
                    if attempt < MAX_IMAGE_GENERATION_RETRIES - 1:
                        await asyncio.sleep(1.5 * (attempt + 1))

                # All retries exhausted, use placeholder
                FFmpegHelper.build_placeholder_image(image_path)
                return {
                    "scene_id": scene_id,
                    "image_path": str(image_path),
                    "status": "fallback",
                    "image_prompt": prompt,
                    "model": image_model,
                    "size": image_size,
                    "generation_mode": "placeholder_fallback",
                    "error": f"all {MAX_IMAGE_GENERATION_RETRIES} retries failed",
                    "generated_at": utc_now_iso(),
                }

        logger.info("[Clapperboard] image generation start: %d scenes", len(scenes))
        image_items: list[dict[str, Any]] = await asyncio.gather(*(gen_one(scene) for scene in scenes))
        logger.info("[Clapperboard] image generation complete: %d/%d succeeded", sum(1 for item in image_items if item.get("status") == "completed"), len(image_items))

        # Translate images if enabled
        if config.get("enable_image_translation", False):
            self._write_status(task_id, state="running", phase="image_translating", progress=38, message="图片文字翻译中")
            scene_by_id = {str(s.get("scene_id")): s for s in scenes}
            trans_sem = asyncio.Semaphore(MAX_IMAGE_GENERATION_CONCURRENCY)

            async def translate_one(item: dict[str, Any]) -> dict[str, Any]:
                scene_id = item.get("scene_id")
                image_path = Path(item.get("image_path", ""))
                if item.get("status") not in ("completed",) or not image_path.exists():
                    return item
                segment_text = str((scene_by_id.get(str(scene_id)) or {}).get("text", "")).strip()
                if not segment_text:
                    return item
                async with trans_sem:
                    result = await self.image_generator.translate(
                        image_path=image_path,
                        segment_text=segment_text,
                        model=image_model,
                        size=image_size,
                        output_path=image_path,
                        prompts_config=self.clapper_prompts,
                    )
                if result.get("success"):
                    logger.info("[Clapperboard] image translated: scene=%s", scene_id)
                    return {**item, "status": "translated", "translated": True, "translated_at": utc_now_iso()}
                logger.warning("[Clapperboard] image translation failed for scene %s: %s", scene_id, result.get("error", ""))
                return {**item, "translation_error": result.get("error", "")}

            image_items = list(await asyncio.gather(*(translate_one(item) for item in image_items)))
            logger.info("[Clapperboard] image translation complete: %d/%d translated", sum(1 for item in image_items if item.get("translated")), len(image_items))

        write_json(self.fm.clapperboard_images_file(task_id), {"task_id": task_id, "items": image_items})

    async def align_scene_durations(self, task_id: str, alignment_segments: list[dict[str, Any]]) -> dict[str, Any]:
        """Align scene durations with subtitle segments."""
        scenes_data = read_json(self.fm.clapperboard_scenes_file(task_id)) if self.fm.clapperboard_scenes_file(task_id).exists() else {"scenes": []}
        scenes = scenes_data.get("scenes", [])

        if not scenes:
            payload = {"task_id": task_id, "items": []}
            write_json(self.fm.clapperboard_alignment_file(task_id), payload)
            return payload

        self._write_status(task_id, state="running", phase="aligning_duration", progress=55, message="分镜时长对齐中")

        # Prepare ordered segments
        ordered_segments = sorted(
            [seg for seg in alignment_segments if isinstance(seg, dict)],
            key=lambda x: (int(x.get("video_index", 0) or 0), safe_float(x.get("start_time", 0.0)), safe_float(x.get("end_time", 0.0))),
        )

        # Try LLM alignment first
        strategy = "llm_semantic"
        llm_result = await self.aligner.align_with_llm(scenes, ordered_segments)

        if llm_result:
            out = llm_result
        else:
            out = self.aligner.align_fallback(scenes, ordered_segments)
            strategy = "difflib_fallback"

        for idx, item in enumerate(out, start=1):
            item["index"] = idx

        payload = {"task_id": task_id, "strategy": strategy, "source": "subtitle_alignment", "items": out}
        write_json(self.fm.clapperboard_alignment_file(task_id), payload)
        self.manifest.write(task_id)

        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}
        if bool(cb_cfg.get("image_only", True)):
            self._write_status(task_id, state="completed", phase="image_ready", progress=100, message="分镜图片与时间轴已就绪", summary={"scene_total": len(out), "scene_images_done": len(out)})
        else:
            self._write_status(task_id, state="running", phase="video_generating", progress=68, message="分镜视频生成中", summary={"scene_total": len(out)})

        return payload

    async def generate_scene_videos(self, task_id: str) -> dict[str, Any]:
        """Generate videos for all scenes."""
        align = read_json(self.fm.clapperboard_alignment_file(task_id)) if self.fm.clapperboard_alignment_file(task_id).exists() else {"items": []}
        image_data = read_json(self.fm.clapperboard_images_file(task_id)) if self.fm.clapperboard_images_file(task_id).exists() else {"items": []}
        video_prompt_data = read_json(self.fm.clapperboard_video_prompts_file(task_id)) if self.fm.clapperboard_video_prompts_file(task_id).exists() else {"items": []}

        image_by_scene = {str(i.get("scene_id")): i for i in image_data.get("items", [])}
        video_prompt_by_scene = {str(i.get("scene_id")): i for i in video_prompt_data.get("items", [])}
        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}
        video_model = self.video_generator._resolve_model(cb_cfg)

        ordered_scenes = sorted(
            align.get("items", []),
            key=lambda x: (safe_float(x.get("start_time", 0.0)), int(x.get("index", 0) or 0)),
        )

        concurrency_cfg = int(cb_cfg.get("video_concurrency", 3) or 3)
        max_concurrency = max(1, min(5, concurrency_cfg))
        sem = asyncio.Semaphore(max_concurrency)

        async def process_scene(scene: dict[str, Any]) -> dict[str, Any]:
            scene_id = str(scene.get("scene_id"))
            raw_duration_sec = max(0.2, safe_float(scene.get("duration_ms", 0.0)) / 1000.0)
            rounded_duration_sec = float(max(4, int(__import__('math').ceil(raw_duration_sec))))
            clip_plan = self.video_generator.build_clip_plan(raw_duration_sec)
            image_path = Path(image_by_scene.get(scene_id, {}).get("image_path", ""))
            video_path = self.fm.clapperboard_videos_dir(task_id) / f"{scene_id}.mp4"
            video_prompt = str((video_prompt_by_scene.get(scene_id) or {}).get("video_prompt", "")).strip()
            clip_paths: list[Path] = []
            failed = False
            fail_reason = ""

            for idx, clip in enumerate(clip_plan, start=1):
                clip_mode = str(clip.get("mode", "sequential"))
                clip_duration = float(clip.get("duration", 5))
                clip_path = self.fm.clapperboard_videos_dir(task_id) / f"{scene_id}_part{idx:02d}.mp4"
                clip_prompt = video_prompt
                if clip_mode == "dynamic":
                    clip_prompt = f"{video_prompt}\nDynamic loop mode: keep composition unchanged, animate subtle motions only, no scene transition, no camera movement."

                async with sem:
                    result = await self.video_generator.generate(clip_prompt, video_model, clip_duration, image_path, clip_path)
                if not result.get("success"):
                    failed = True
                    fail_reason = str(result.get("error", ""))
                    FFmpegHelper.build_placeholder_video(image_path, clip_path, clip_duration)
                clip_paths.append(clip_path)

            concat_ok = FFmpegHelper.concat_videos(clip_paths, video_path)
            if not concat_ok:
                failed = True
                fail_reason = fail_reason or "concat scene clips failed"
                FFmpegHelper.build_placeholder_video(image_path, video_path, rounded_duration_sec)

            status = "fallback" if failed else "completed"
            generation_mode = "mixed_clip_plan" if len(clip_plan) > 1 else "volcengine_image_to_video"
            if failed and status == "fallback":
                generation_mode = "placeholder_image_to_video"

            return {
                "scene_id": scene_id,
                "video_path": str(video_path),
                "target_duration_ms": round(rounded_duration_sec * 1000.0, 3),
                "actual_duration_ms": round(rounded_duration_sec * 1000.0, 3),
                "status": status,
                "video_prompt": video_prompt,
                "model": video_model,
                "generation_mode": generation_mode,
                "error": fail_reason,
                "clip_plan": clip_plan,
            }

        items = await asyncio.gather(*(process_scene(scene) for scene in ordered_scenes))

        payload = {"task_id": task_id, "items": items}
        write_json(self.fm.clapperboard_videos_file(task_id), payload)
        self.manifest.write(task_id)
        self._write_status(task_id, state="completed", phase="completed", progress=100, message="Clapperboard 素材已就绪", summary={"scene_total": len(items), "scene_videos_done": len(items)})
        return payload

    def get_bundle(self, task_id: str) -> dict[str, Any]:
        """Get complete clapperboard bundle."""
        return self.manifest.get_bundle(task_id)

    def get_pip_tracks(self, task_id: str, fps: int) -> list[dict[str, Any]]:
        """Get PiP tracks for Remotion."""
        align = read_json(self.fm.clapperboard_alignment_file(task_id)) if self.fm.clapperboard_alignment_file(task_id).exists() else {"items": []}
        images = read_json(self.fm.clapperboard_images_file(task_id)) if self.fm.clapperboard_images_file(task_id).exists() else {"items": []}
        videos = read_json(self.fm.clapperboard_videos_file(task_id)) if self.fm.clapperboard_videos_file(task_id).exists() else {"items": []}
        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}

        pip_mode = str(cb_cfg.get("pip_mode", "pip"))
        image_only = bool(cb_cfg.get("image_only", True))
        image_by_scene = {str(v.get("scene_id")): v for v in images.get("items", [])}
        video_by_scene = {str(v.get("scene_id")): v for v in videos.get("items", [])}

        out: list[dict[str, Any]] = []
        for item in align.get("items", []):
            scene_id = str(item.get("scene_id", ""))
            image_src = str((image_by_scene.get(scene_id) or {}).get("image_path", ""))
            video_obj = video_by_scene.get(scene_id) or {}
            video_src = str(video_obj.get("video_path", ""))

            start_ms = safe_float(item.get("start_time", 0.0))
            end_ms = safe_float(item.get("end_time", start_ms))
            if end_ms < start_ms:
                end_ms = start_ms

            # Image track - always output
            if image_src:
                img_duration_ms = max(200.0, end_ms - start_ms)
                if pip_mode == "image":
                    img_duration_ms = min(img_duration_ms, MAX_IMAGE_MODE_DURATION_MS)
                start_frame = int(round(start_ms * fps / 1000.0))
                duration_frames = max(1, int(round(img_duration_ms * fps / 1000.0)))
                out.append({
                    "id": f"pip_{scene_id}_img",
                    "type": "image_pip",
                    "src": image_src,
                    "start_frame": start_frame,
                    "duration_frames": duration_frames,
                    "scene_id": scene_id,
                    "pip_mode": pip_mode,
                })

            # Video track - only if not image_only
            if not image_only and video_src and Path(video_src).exists():
                actual_ms = float(video_obj.get("actual_duration_ms", 5000.0) or 5000.0)
                vid_duration_ms = max(200.0, actual_ms)
                start_frame = int(round(start_ms * fps / 1000.0))
                duration_frames = max(1, int(round(vid_duration_ms * fps / 1000.0)))
                out.append({
                    "id": f"pip_{scene_id}_vid",
                    "type": "video_pip",
                    "src": video_src,
                    "start_frame": start_frame,
                    "duration_frames": duration_frames,
                    "scene_id": scene_id,
                    "pip_mode": pip_mode,
                })
        return out

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.config import (
    load_llm_config,
    load_system_config,
)
from app.services.ffmpeg_pipeline_service import FFmpegPipelineService
from app.services.jianying import JianyingService
from app.services.pipeline import PipelineService
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json, write_json
from app.utils.text_utils import utc_now_iso


logger = logging.getLogger(__name__)

# Constants (used by _normalize_* helpers)
MIN_CLAPPERBOARD_MAX_SCENES = 4
MAX_CLAPPERBOARD_MAX_SCENES = 24


class TaskService:
    """任务 Facade：持有所有子服务实例，响应 API 请求并委托给相应服务。

    职责：
    - 任务生命周期（create_task / save_uploads）
    - 导出入口（export_jianying_draft / export_ffmpeg_video / get_export_status）
    - clapperboard 再生 thin-wrapper
    - 配置规范化
    所有 pipeline 逻辑委托给 PipelineService，导出数据聚合委托给 ExportDataService。
    """

    def __init__(self) -> None:
        self._fm = TaskFileManager()
        self.system_config = load_system_config()
        self.llm_config = load_llm_config()

        # Pipeline 编排（含 Remotion composition 构建）
        self.pipeline_service = PipelineService(self._fm, self.system_config, self.llm_config)
        # 导出数据聚合（纯数据转换，无外部依赖）
        self.export_data_service = self.pipeline_service.export_data_service

        # 导出服务（jianying / ffmpeg）
        self.jianying_service = JianyingService(self.system_config.get("jianying", {}))
        self.ffmpeg_pipeline = FFmpegPipelineService(self.system_config.get("ffmpeg_pipeline", {}))

        logger.info("[TaskService] Initialized (facade)")

    # -------------------------------------------------------------------------
    # 暴露给 routes.py 的子服务引用（routes.py 直接调用）
    # -------------------------------------------------------------------------
    @property
    def removal_service(self):
        """routes.py 直接引用，供 preview_start / preview_stop 使用。"""
        return self.pipeline_service.remotion_service

    @property
    def fm(self):
        """routes.py 直接引用，供 clapperboard / cover 文件路由使用。"""
        return self._fm

    @staticmethod
    def _clamp_clapperboard_max_scenes(value: Any, default: int) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = default
        return max(MIN_CLAPPERBOARD_MAX_SCENES, min(MAX_CLAPPERBOARD_MAX_SCENES, parsed))

    @classmethod
    def _normalize_clapperboard_config(
        cls,
        clapperboard: dict[str, Any] | None,
        *,
        enable_clapperboard: bool,
        system_clapperboard: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        cfg = dict(clapperboard or {})
        system_cfg = dict(system_clapperboard or {})
        default_max_scenes = cls._clamp_clapperboard_max_scenes(system_cfg.get("max_scenes", 12), 12)

        mode = str(cfg.get("max_scenes_mode", "auto") or "auto").strip().lower()
        if mode not in {"auto", "manual"}:
            mode = "auto"

        manual_max_scenes = cls._clamp_clapperboard_max_scenes(
            cfg.get("max_scenes", default_max_scenes), default_max_scenes
        )

        cfg["enabled"] = bool(enable_clapperboard or cfg.get("enabled", False))
        cfg["image_only"] = bool(cfg.get("image_only", True))
        cfg["max_scenes_mode"] = mode
        cfg["max_scenes"] = manual_max_scenes
        cfg.setdefault("resolved_max_scenes", manual_max_scenes if mode == "manual" else default_max_scenes)
        cfg.setdefault(
            "resolved_max_scenes_source", "manual" if mode == "manual" else "system_default"
        )
        return cfg

    @staticmethod
    def _normalize_cover_config(cover: dict[str, Any] | None) -> dict[str, Any]:
        cfg = dict(cover or {})
        cfg["enabled"] = bool(cfg.get("enabled", False))
        cfg["title"] = str(cfg.get("title", "") or "").strip()
        cfg["keyword"] = str(cfg.get("keyword", "") or "").strip()
        cfg["use_script_cover"] = bool(cfg.get("use_script_cover", False))
        cfg["image_model"] = str(cfg.get("image_model", "") or "").strip()
        cfg["aspect_ratio"] = str(cfg.get("aspect_ratio", "") or "").strip()
        cfg["image_size"] = str(cfg.get("image_size", "") or "").strip()
        try:
            frame_ms = int(cfg.get("frame_ms", 30) or 30)
        except (TypeError, ValueError):
            frame_ms = 30
        cfg["frame_ms"] = max(1, min(5000, frame_ms))
        return cfg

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
        cover: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        task_id = self.fm.new_task_id()
        self.fm.build_layout(task_id)
        clapperboard_cfg = self._normalize_clapperboard_config(
            clapperboard,
            enable_clapperboard=enable_clapperboard,
            system_clapperboard=self.system_config.get("clapperboard", {}),
        )
        cover_cfg = self._normalize_cover_config(cover)
        # 封面比例/规格默认与分镜配置保持一致。
        cover_cfg["aspect_ratio"] = str(clapperboard_cfg.get("aspect_ratio") or cover_cfg.get("aspect_ratio") or "9:16")
        cover_cfg["image_size"] = str(clapperboard_cfg.get("image_size") or cover_cfg.get("image_size") or "2K")
        config = {
            "task_id": task_id,
            "created_at": utc_now_iso(),
            "script": script,
            "videos": [],
            "smart_editing_strategy": smart_editing_strategy,
            "vibe_mode": vibe_mode,
            "enable_chapters": enable_chapters,
            "pause_threshold": pause_threshold,
            "safety_margin": safety_margin,
            "clapperboard": clapperboard_cfg,
            "cover": cover_cfg,
        }
        write_json(self.fm.config_file(task_id), config)
        write_json(self.fm.clapperboard_config_file(task_id), clapperboard_cfg)
        write_json(
            self.fm.cover_status_file(task_id),
            {
                "task_id": task_id,
                "enabled": bool(cover_cfg.get("enabled", False)),
                "status": "pending" if cover_cfg.get("enabled", False) else "disabled",
                "updated_at": utc_now_iso(),
            },
        )
        self.pipeline_service._update_status(task_id, "created", 0, "pending")
        return {"task_id": task_id, "created_at": config["created_at"]}

    async def save_uploads(self, task_id: str, files: list[UploadFile]) -> dict[str, Any]:
        task_dir = self.fm.ensure_task_exists(task_id)
        config = read_json(self.fm.config_file(task_id))
        videos: list[dict[str, Any]] = []

        supported_formats = {
            fmt.lower().lstrip(".")
            for fmt in self.system_config.get("video", {}).get("supported_formats", ["mp4"])
        }

        audio_service = self.pipeline_service.audio_service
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
            duration = audio_service.probe_duration(dest)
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

    # -------------------------------------------------------------------------
    # 委托给 PipelineService
    # -------------------------------------------------------------------------

    async def process_task(self, task_id: str) -> dict[str, Any]:
        return await self.pipeline_service.process_task(task_id)

    def get_status(self, task_id: str) -> dict[str, Any]:
        return self.pipeline_service.get_status(task_id)

    def get_result(self, task_id: str) -> dict[str, Any]:
        return self.pipeline_service.get_result(task_id)

    def get_artifacts(self, task_id: str) -> dict[str, Any]:
        return self.pipeline_service.get_artifacts(task_id)

    async def render_task(self, task_id: str) -> dict[str, Any]:
        return await self.pipeline_service.render_task(task_id)

    def get_preview_info(self, task_id: str) -> dict[str, Any]:
        return self.pipeline_service.get_preview_info(task_id)

    def get_project_dir(self, task_id: str) -> Path:
        return self.pipeline_service.get_project_dir(task_id)

    # -------------------------------------------------------------------------
    # 导出入口（委托给 ExportDataService + 导出服务）
    # -------------------------------------------------------------------------

    def export_jianying_draft(self, task_id: str) -> dict[str, Any]:
        """导出剪映草稿"""
        logger.info(f"[TaskService] Exporting Jianying draft: {task_id}")

        if not self.jianying_service.is_available():
            return {
                "success": False,
                "error": "pyJianYingDraft not available. Please install it from https://github.com/PxlSyl/pyJianYingDraft",
            }

        data = self.export_data_service.get_clipping_data(task_id)

        if not data["clips"]:
            return {
                "success": False,
                "error": "No clips found. Please process the task first.",
            }

        result = self.jianying_service.generate_draft(
            task_id=task_id,
            clips=data["clips"],
            subtitle_tracks=data["subtitle_tracks"],
            chapters=data["chapters"],
            videos=data["videos"],
            script=data["script"],
            sub_chapters=data.get("sub_chapters", []),
            reference_clips=data.get("reference_clips", []),
            scene_video_clips=data.get("scene_video_clips", []),
            cover_info=data.get("cover", {}),
        )

        if result.get("success"):
            export_result = {
                "task_id": task_id,
                "export_type": "jianying_draft",
                "export_time": utc_now_iso(),
                "draft_path": result.get("draft_path"),
                "draft_name": result.get("draft_name"),
            }
            write_json(self.fm.task_dir(task_id) / "export_jianying.json", export_result)

        return result

    def export_ffmpeg_video(self, task_id: str) -> dict[str, Any]:
        """导出 FFmpeg 直接生成的视频"""
        logger.info(f"[TaskService] Exporting FFmpeg video: {task_id}")

        data = self.export_data_service.get_clipping_data(task_id)

        if not data["clips"]:
            return {
                "success": False,
                "error": "No clips found. Please process the task first.",
            }

        result = self.ffmpeg_pipeline.generate_video(
            task_id=task_id,
            clips=data["clips"],
            subtitle_tracks=data["subtitle_tracks"],
            videos=data["videos"],
            chapters=data.get("chapters", []),
            sub_chapters=data.get("sub_chapters", []),
            script=data["script"],
        )

        if result.get("success"):
            export_result = {
                "task_id": task_id,
                "export_type": "ffmpeg_video",
                "export_time": utc_now_iso(),
                "video_path": result.get("video_path"),
                "video_url": result.get("video_url"),
            }
            write_json(self.fm.task_dir(task_id) / "export_ffmpeg.json", export_result)

        return result

    def get_export_status(self, task_id: str) -> dict[str, Any]:
        """获取导出状态"""
        task_dir = self.fm.task_dir(task_id)

        jianying_export = self.pipeline_service._read_if_exists(task_dir / "export_jianying.json")
        ffmpeg_export = self.pipeline_service._read_if_exists(task_dir / "export_ffmpeg.json")

        return {
            "task_id": task_id,
            "jianying_draft": jianying_export if jianying_export else None,
            "ffmpeg_video": ffmpeg_export if ffmpeg_export else None,
        }

    def get_clapperboard_status(self, task_id: str) -> dict[str, Any]:
        data = self.pipeline_service._read_if_exists(self.fm.clapperboard_status_file(task_id))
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

    # -------------------------------------------------------------------------
    # clapperboard 再生 thin-wrapper
    # -------------------------------------------------------------------------

    async def regenerate_clapperboard_scene_image(self, task_id: str, scene_id: str) -> dict[str, Any]:
        return await self.pipeline_service.clapperboard_orchestrator.regenerate_scene_image(
            task_id, scene_id
        )

    async def regenerate_clapperboard_scene_video(self, task_id: str, scene_id: str) -> dict[str, Any]:
        return await self.pipeline_service.clapperboard_orchestrator.regenerate_scene_video(
            task_id, scene_id
        )

    async def regenerate_clapperboard_cover(self, task_id: str) -> dict[str, Any]:
        return await self.pipeline_service.clapperboard_orchestrator.regenerate_cover(task_id)

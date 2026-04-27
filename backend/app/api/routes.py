from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.api.models import (
    ClapperboardStatusResponse,
    CoverUploadResponse,
    CoverStatusResponse,
    PreviewInfoResponse,
    PreviewStartResponse,
    ProcessResponse,
    RenderResponse,
    TaskArtifactsResponse,
    TaskCreateRequest,
    TaskCreateResponse,
    TaskResultResponse,
    TaskStatusResponse,
    UploadResponse,
)
from app.services.task_service import TaskService
from app.services.task_manager import task_manager
from app.utils.time_converter import convert_artifacts_for_frontend, convert_result_for_frontend
from app.utils.json_loader import read_json, write_json
import asyncio
import json


router = APIRouter()
service = TaskService()
logger = logging.getLogger(__name__)


@router.post("/tasks/create", response_model=TaskCreateResponse)
def create_task(payload: TaskCreateRequest) -> TaskCreateResponse:
    data = service.create_task(
        script=payload.script,
        smart_editing_strategy=payload.smart_editing_strategy,
        vibe_mode=payload.vibe_mode,
        enable_chapters=payload.enable_chapters,
        pause_threshold=payload.pause_threshold,
        safety_margin=payload.safety_margin,
        enable_clapperboard=payload.enable_clapperboard,
        clapperboard=payload.clapperboard.model_dump(),
        cover=payload.cover.model_dump(),
    )
    return TaskCreateResponse(**data)


@router.post("/upload", response_model=UploadResponse)
async def upload(task_id: str, files: Annotated[list[UploadFile], File(...)]) -> UploadResponse:
    if not files:
        raise HTTPException(status_code=400, detail="no files uploaded")
    try:
        data = await service.save_uploads(task_id, files)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return UploadResponse(**data)


@router.post("/tasks/{task_id}/process", response_model=ProcessResponse)
async def process(task_id: str) -> ProcessResponse:
    """
    启动异步任务处理
    
    任务将在后台异步执行，前端可以通过 /api/service/status 查询服务状态
    通过 /api/tasks/{task_id}/status 查询任务进度
    """
    try:
        # 使用全局任务管理器启动异步任务
        result = await task_manager.start_task(task_id, service)
        
        if not result["success"]:
            raise HTTPException(status_code=409, detail=result["error"])
        
        return ProcessResponse(
            task_id=task_id, 
            status="started", 
            output={"message": result["message"], "state": "running"}
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("process endpoint failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/status", response_model=TaskStatusResponse)
def status(task_id: str) -> TaskStatusResponse:
    data = service.get_status(task_id)
    return TaskStatusResponse(**data)


@router.get("/tasks/{task_id}/status/stream")
async def status_stream(task_id: str):
    """Server-Sent Events stream of task status. Frontend can connect to observe progress."""
    async def event_generator():
        last = None
        while True:
            try:
                data = service.get_status(task_id)
            except Exception:
                data = {}
            if data and data != last:
                payload = json.dumps(data)
                yield f"data: {payload}\n\n"
                last = data
                if data.get("status") in {"completed", "failed"}:
                    break
            await asyncio.sleep(0.5)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/tasks/{task_id}/result", response_model=TaskResultResponse)
def result(task_id: str) -> TaskResultResponse:
    data = service.get_result(task_id)
    # Convert milliseconds to seconds for frontend display
    data = convert_result_for_frontend(data)
    return TaskResultResponse(task_id=task_id, result=data)


@router.get("/tasks/{task_id}/artifacts", response_model=TaskArtifactsResponse)
def artifacts(task_id: str) -> TaskArtifactsResponse:
    data = service.get_artifacts(task_id)
    # Convert milliseconds to seconds for frontend display
    data = convert_artifacts_for_frontend(data)
    return TaskArtifactsResponse(task_id=task_id, artifacts=data)


# ========== Remotion 预览和渲染 API ==========

@router.get("/tasks/{task_id}/preview/info", response_model=PreviewInfoResponse)
def preview_info(task_id: str) -> PreviewInfoResponse:
    """获取预览信息，包括项目路径和预览 URL"""
    try:
        info = service.get_preview_info(task_id)
        return PreviewInfoResponse(**info)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("preview_info failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/preview/start", response_model=PreviewStartResponse)
async def preview_start(task_id: str) -> PreviewStartResponse:
    """启动预览服务器"""
    try:
        info = service.get_preview_info(task_id)
        project_dir = service.get_project_dir(task_id)
        
        # 获取预览 URL（会自动启动服务）
        preview_url = await service.remotion_service.get_preview_url(
            task_id, project_dir, auto_start=True
        )
        
        if preview_url:
            return PreviewStartResponse(
                task_id=task_id,
                preview_url=preview_url,
                status="started",
                message="Preview server started successfully",
            )
        else:
            raise HTTPException(status_code=500, detail="Failed to start preview server")
            
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("preview_start failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/preview/stop")
def preview_stop(task_id: str) -> dict[str, Any]:
    """停止预览服务器"""
    try:
        # 使用 RemotionService 的 stop_preview 方法
        service.remotion_service.stop_preview()
        return {
            "task_id": task_id,
            "status": "stopped",
            "message": "Preview server stopped",
        }
    except Exception as exc:
        logger.exception("preview_stop failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/render", response_model=RenderResponse)
async def render(task_id: str) -> RenderResponse:
    """渲染视频（用户确认后调用）"""
    try:
        render_output = await service.render_task(task_id)
        return RenderResponse(task_id=task_id, render_output=render_output)
    except FileNotFoundError as exc:
        logger.exception("render endpoint file missing: task_id=%s", task_id)
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("render endpoint failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/video")
def download_video(task_id: str) -> FileResponse:
    """下载渲染完成的视频"""
    try:
        project_dir = service.get_project_dir(task_id)
        video_path = project_dir / "out" / "video.mp4"
        
        if not video_path.exists():
            raise HTTPException(status_code=404, detail="Video not found. Please render first.")
        
        return FileResponse(
            path=video_path,
            media_type="video/mp4",
            filename=f"{task_id}_video.mp4"
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("download_video failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ========== 新增导出功能 API ==========

@router.post("/tasks/{task_id}/export/jianying")
def export_jianying(task_id: str) -> dict[str, Any]:
    """导出剪映草稿"""
    try:
        result = service.export_jianying_draft(task_id)
        if result.get("success"):
            return {
                "task_id": task_id,
                "status": "success",
                "draft_path": result.get("draft_path"),
                "draft_name": result.get("draft_name"),
                "message": result.get("message"),
                "download_url": f"/api/tasks/{task_id}/export/jianying/download",
            }
        else:
            raise HTTPException(status_code=500, detail=result.get("error", "Export failed"))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("export_jianying failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/export/jianying/download")
def download_jianying_draft(task_id: str) -> FileResponse:
    """下载剪映草稿"""
    try:
        export_info = service.get_export_status(task_id)
        jianying_export = export_info.get("jianying_draft")
        
        if not jianying_export or not jianying_export.get("draft_path"):
            raise HTTPException(status_code=404, detail="Jianying draft not found. Please export first.")
        
        draft_path = Path(jianying_export["draft_path"])
        if not draft_path.exists():
            raise HTTPException(status_code=404, detail="Draft file not found.")
        
        return FileResponse(
            path=draft_path,
            media_type="application/zip",
            filename=f"{jianying_export.get('draft_name', task_id)}_jianying.zip"
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("download_jianying_draft failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/export/ffmpeg")
def export_ffmpeg(task_id: str) -> dict[str, Any]:
    """使用 FFmpeg 直接生成视频"""
    try:
        result = service.export_ffmpeg_video(task_id)
        if result.get("success"):
            return {
                "task_id": task_id,
                "status": "success",
                "video_path": result.get("video_path"),
                "message": result.get("message"),
                "download_url": result.get("video_url"),
            }
        else:
            raise HTTPException(status_code=500, detail=result.get("error", "Export failed"))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("export_ffmpeg failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/export/ffmpeg/video")
def download_ffmpeg_video(task_id: str) -> FileResponse:
    """下载 FFmpeg 生成的视频"""
    try:
        export_info = service.get_export_status(task_id)
        ffmpeg_export = export_info.get("ffmpeg_video")
        
        if not ffmpeg_export or not ffmpeg_export.get("video_path"):
            raise HTTPException(status_code=404, detail="FFmpeg video not found. Please export first.")
        
        video_path = Path(ffmpeg_export["video_path"])
        if not video_path.exists():
            raise HTTPException(status_code=404, detail="Video file not found.")
        
        return FileResponse(
            path=video_path,
            media_type="video/mp4",
            filename=f"{task_id}_ffmpeg_video.mp4"
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("download_ffmpeg_video failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/export/status")
def get_export_status(task_id: str) -> dict[str, Any]:
    """获取导出状态"""
    try:
        return service.get_export_status(task_id)
    except Exception as exc:
        logger.exception("get_export_status failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ========== Clapperboard API ==========

@router.get("/tasks/{task_id}/clapperboard/status", response_model=ClapperboardStatusResponse)
def clapperboard_status(task_id: str) -> ClapperboardStatusResponse:
    data = service.get_clapperboard_status(task_id)
    return ClapperboardStatusResponse(**data)


def _resolve_clapperboard_scene_media(task_id: str, scene_id: str, media_kind: str) -> Path:
    if media_kind == "image":
        payload = read_json(service.fm.clapperboard_images_file(task_id))
        field_name = "image_path"
    elif media_kind == "video":
        payload = read_json(service.fm.clapperboard_videos_file(task_id))
        field_name = "video_path"
    else:
        raise FileNotFoundError(f"unsupported media kind: {media_kind}")

    target = next(
        (x for x in payload.get("items", []) if str(x.get("scene_id")) == str(scene_id)),
        None,
    )
    if not target:
        raise FileNotFoundError(f"scene {media_kind} not found: {scene_id}")

    file_path = Path(target.get(field_name, ""))
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"scene {media_kind} file missing: {scene_id}")
    return file_path


@router.get("/tasks/{task_id}/clapperboard/scenes/{scene_id}/image")
def get_clapperboard_scene_image(task_id: str, scene_id: str) -> FileResponse:
    try:
        file_path = _resolve_clapperboard_scene_media(task_id, scene_id, "image")
        return FileResponse(path=file_path, media_type="image/png", filename=f"{scene_id}.png")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/clapperboard/scenes/{scene_id}/video")
def get_clapperboard_scene_video(task_id: str, scene_id: str) -> FileResponse:
    try:
        file_path = _resolve_clapperboard_scene_media(task_id, scene_id, "video")
        return FileResponse(path=file_path, media_type="video/mp4", filename=f"{scene_id}.mp4")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/clapperboard/cover")
def get_clapperboard_cover(task_id: str) -> FileResponse:
    try:
        cover = read_json(service.fm.clapperboard_cover_file(task_id))
        cover_path = Path(cover.get("cover_final_path") or cover.get("cover_background_path") or "")
        if not cover_path.exists() or not cover_path.is_file():
            raise FileNotFoundError("cover file not found")
        return FileResponse(path=cover_path, media_type="image/png", filename=f"{task_id}_cover.png")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/clapperboard/scenes/{scene_id}/regenerate-image")
async def regenerate_clapperboard_scene_image(task_id: str, scene_id: str) -> dict[str, Any]:
    try:
        item = await service.regenerate_clapperboard_scene_image(task_id, scene_id)
        return {
            "task_id": task_id,
            "scene_id": scene_id,
            "status": "completed",
            "item": item,
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("regenerate_clapperboard_scene_image failed: task_id=%s scene_id=%s", task_id, scene_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/clapperboard/scenes/{scene_id}/regenerate-video")
async def regenerate_clapperboard_scene_video(task_id: str, scene_id: str) -> dict[str, Any]:
    try:
        item = await service.regenerate_clapperboard_scene_video(task_id, scene_id)
        return {
            "task_id": task_id,
            "scene_id": scene_id,
            "status": "completed",
            "item": item,
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("regenerate_clapperboard_scene_video failed: task_id=%s scene_id=%s", task_id, scene_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/clapperboard/cover/regenerate")
async def regenerate_clapperboard_cover(task_id: str) -> dict[str, Any]:
    try:
        item = await service.regenerate_clapperboard_cover(task_id)
        return {
            "task_id": task_id,
            "status": "completed",
            "cover": item,
        }
    except Exception as exc:
        logger.exception("regenerate_clapperboard_cover failed: task_id=%s", task_id)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ========== 独立封面 API ==========

COVER_PLATE_ALLOWED_SUFFIXES = {"jpg", "jpeg", "png", "webp"}


@router.post("/tasks/{task_id}/cover/upload-plate", response_model=CoverUploadResponse)
async def upload_cover_plate(task_id: str, file: UploadFile = File(...)) -> CoverUploadResponse:
    """上传封面底片（jpg/jpeg/png/webp）"""
    try:
        service.fm.ensure_task_exists(task_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    src_name = file.filename or "plate.png"
    suffix = Path(src_name).suffix.lower().lstrip(".")
    if suffix not in COVER_PLATE_ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail=f"unsupported file format: {src_name}; supported={sorted(COVER_PLATE_ALLOWED_SUFFIXES)}",
        )

    plate_dir = service.fm.cover_plate_dir(task_id)
    plate_dir.mkdir(parents=True, exist_ok=True)
    dest = plate_dir / f"plate.{suffix}"
    content = await file.read()
    dest.write_bytes(content)

    # 记录底片路径到 cover.json
    cover_file = service.fm.cover_status_file(task_id)
    cover_data: dict[str, Any] = {}
    if cover_file.exists():
        try:
            cover_data = read_json(cover_file) or {}
        except Exception:
            cover_data = {}
    cover_data["plate_path"] = str(dest)
    cover_data["plate_filename"] = src_name
    write_json(cover_file, cover_data)

    return CoverUploadResponse(task_id=task_id, plate_path=str(dest), filename=src_name)


@router.get("/tasks/{task_id}/cover/status", response_model=CoverStatusResponse)
def get_cover_status(task_id: str) -> CoverStatusResponse:
    """获取封面生成状态"""
    cover_file = service.fm.cover_status_file(task_id)
    if not cover_file.exists():
        return CoverStatusResponse(task_id=task_id, enabled=False, status="not_started")
    try:
        data = read_json(cover_file) or {}
    except Exception:
        data = {}
    return CoverStatusResponse(
        task_id=task_id,
        enabled=bool(data.get("enabled", False)),
        status=data.get("status", "not_started"),
        title=data.get("title"),
        keyword=data.get("keyword"),
        title_source=data.get("title_source"),
        keyword_source=data.get("keyword_source"),
        title_generation_fallback=data.get("title_generation_fallback"),
        keyword_generation_fallback=data.get("keyword_generation_fallback"),
        mode=data.get("mode"),
        prompt=data.get("prompt"),
        aspect_ratio=data.get("aspect_ratio"),
        cover_path=data.get("cover_path"),
        error=data.get("error"),
    )


@router.get("/tasks/{task_id}/cover/image")
def get_cover_image(task_id: str) -> FileResponse:
    """下载封面图片"""
    cover_file = service.fm.cover_status_file(task_id)
    if not cover_file.exists():
        raise HTTPException(status_code=404, detail="cover not generated yet")
    try:
        data = read_json(cover_file) or {}
    except Exception:
        raise HTTPException(status_code=404, detail="cover status file invalid")
    cover_path = Path(data.get("cover_path", ""))
    if not cover_path.exists() or not cover_path.is_file():
        raise HTTPException(status_code=404, detail="cover image file not found")
    suffix = cover_path.suffix.lower().lstrip(".")
    media_type = "image/jpeg" if suffix in {"jpg", "jpeg"} else "image/png"
    return FileResponse(path=cover_path, media_type=media_type, filename=f"{task_id}_cover{cover_path.suffix}")


# ========== 服务状态管理 API ==========

@router.get("/service/status")
def get_service_status() -> dict[str, Any]:
    """
    获取服务状态
    
    返回：
    - state: "idle" | "running" | "stopping"
    - current_task_id: 当前运行的任务ID（如果有）
    - is_running: 是否有任务在运行
    - last_completed_task: 最近完成的任务信息
    """
    return task_manager.get_service_status()


@router.post("/service/stop")
async def stop_service() -> dict[str, Any]:
    """
    紧急停止当前任务
    
    状态转换: running -> idle
    这会强制停止正在运行的任务，清理相关资源
    """
    try:
        result = await task_manager.stop_task()
        if not result["success"]:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("stop service failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/service/clear")
async def clear_service() -> dict[str, Any]:
    """
    清除当前任务
    
    状态转换: completed -> idle
    清除已完成的任务，允许开始新任务
    """
    try:
        result = await task_manager.clear_task()
        if not result["success"]:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("clear service failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/service/restore")
def restore_session(task_id: str | None = None) -> dict[str, Any]:
    """
    恢复会话状态
    
    如果提供了 task_id，返回该任务的完整状态（包括上传内容、进度等）
    如果没有提供 task_id，返回当前服务状态和最近任务
    
    用于页面刷新后恢复现场
    """
    try:
        # 获取服务状态
        service_status = task_manager.get_service_status()
        
        response = {
            "service": service_status,
            "task": None,
        }
        
        # 如果指定了 task_id，获取任务详情
        if task_id:
            try:
                artifacts = service.get_artifacts(task_id)
                status = service.get_status(task_id)
                
                # 安全地获取结果
                result = None
                try:
                    result = service.get_result(task_id)
                except (FileNotFoundError, KeyError):
                    pass
                
                response["task"] = {
                    "task_id": task_id,
                    "status": status,
                    "artifacts": convert_artifacts_for_frontend(artifacts),
                    "result": convert_result_for_frontend(result) if result else None,
                }
            except FileNotFoundError:
                response["task"] = {"error": "Task not found"}
        
        return response
        
    except Exception as exc:
        logger.exception("restore session failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ========== 配置管理 API ==========

from app.services.config_service import ConfigService


@router.get("/config/{config_name}")
def get_config(config_name: str) -> dict[str, Any]:
    """获取配置文件"""
    try:
        return ConfigService.get_config(config_name)
    except Exception as exc:
        logger.exception("get_config failed: config_name=%s", config_name)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/config/{config_name}")
def save_config(config_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """保存配置文件"""
    try:
        result = ConfigService.save_config(config_name, data)
        if result.get("success"):
            return result
        else:
            raise HTTPException(status_code=500, detail=result.get("error", "Save failed"))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("save_config failed: config_name=%s", config_name)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/config/prompt/{prompt_name}")
def get_prompt(prompt_name: str) -> dict[str, Any]:
    """获取prompt模板"""
    try:
        return ConfigService.get_prompt(prompt_name)
    except Exception as exc:
        logger.exception("get_prompt failed: prompt_name=%s", prompt_name)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/config/prompt/{prompt_name}")
def save_prompt(prompt_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """保存prompt模板"""
    try:
        result = ConfigService.save_prompt(prompt_name, data)
        if result.get("success"):
            return result
        else:
            raise HTTPException(status_code=500, detail=result.get("error", "Save failed"))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("save_prompt failed: prompt_name=%s", prompt_name)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/providers/models")
def get_provider_models() -> dict[str, Any]:
    """返回根据 .env 配置可用的模型列表"""
    import os
    grs_key = os.environ.get("GRS_API_KEY", "").strip()
    has_grs = bool(grs_key and grs_key not in ("", "your-apikey-here"))
    volcano_key = os.environ.get("VOLCANO_API_KEY", "").strip()
    has_volcano = bool(volcano_key)

    image_models: list[dict] = []
    video_models: list[dict] = []
    llm_models: list[dict] = []

    if has_grs:
        image_models.append({"value": "nano-banana-2", "label": "nano-banana-2 (GRS AI)", "provider": "grs"})
        video_models.append({"value": "sora-2", "label": "sora-2 (GRS AI)", "provider": "grs"})

    if has_volcano:
        image_models += [
            {"value": "doubao-seedream-5-0-260128", "label": "doubao-seedream-5-0 (Volcano)", "provider": "volcano"},
            {"value": "doubao-seedream-4-5-251128", "label": "doubao-seedream-4-5 (Volcano)", "provider": "volcano"},
        ]
        video_models += [
            {"value": "doubao-seedance-2-0-fast-260128", "label": "doubao-seedance-2-0-fast (Volcano)", "provider": "volcano"},
            {"value": "doubao-seedance-1-5-pro-251215", "label": "doubao-seedance-1-5-pro (Volcano)", "provider": "volcano"},
        ]
        llm_models += [
            {"value": "doubao-seed-2-0-pro-260215", "label": "doubao-seed-2-0-pro (Volcano)", "provider": "volcano"},
            {"value": "doubao-seed-2-0-lite-260215", "label": "doubao-seed-2-0-lite (Volcano)", "provider": "volcano"},
        ]

    return {
        "providers": {"grs": has_grs, "volcano": has_volcano},
        "image_models": image_models,
        "video_models": video_models,
        "llm_models": llm_models,
    }


@router.get("/config/auto-path/jianying")
def get_jianying_auto_path() -> dict[str, Any]:
    """自动获取剪映草稿默认路径"""
    try:
        import os
        import platform
        
        system = platform.system()
        default_path = ""
        exists = False
        
        if system == "Darwin":  # macOS
            home = os.path.expanduser("~")
            default_path = os.path.join(home, "Movies", "JianyingPro", "User Data", "Projects", "com.lveditor.draft")
            exists = os.path.exists(default_path)
        elif system == "Windows":
            home = os.path.expanduser("~")
            default_path = os.path.join(home, "AppData", "Local", "JianyingPro", "User Data", "Projects", "com.lveditor.draft")
            exists = os.path.exists(default_path)
        else:
            return {"success": False, "error": f"Unsupported platform: {system}"}
        
        return {
            "success": True,
            "path": default_path,
            "exists": exists,
            "platform": system.lower(),
        }
    except Exception as exc:
        logger.exception("get_jianying_auto_path failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/config/auto-path/chrome")
def get_chrome_auto_path() -> dict[str, Any]:
    """自动获取Chrome浏览器路径"""
    try:
        import os
        import platform
        import shutil
        
        system = platform.system()
        chrome_path = ""
        exists = False
        
        if system == "Darwin":  # macOS
            # 尝试找到Chrome
            possible_paths = [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chrome.app/Contents/MacOS/Chrome",
            ]
            # 也尝试which命令
            which_result = shutil.which("google-chrome") or shutil.which("chrome")
            if which_result:
                possible_paths.insert(0, which_result)
            
            for path in possible_paths:
                if os.path.exists(path):
                    chrome_path = path
                    exists = True
                    break
            
            if not chrome_path:
                chrome_path = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
                
        elif system == "Windows":
            possible_paths = [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            ]
            # 尝试从注册表获取（简化版）
            which_result = shutil.which("chrome")
            if which_result:
                possible_paths.insert(0, which_result)
            
            for path in possible_paths:
                if os.path.exists(path):
                    chrome_path = path
                    exists = True
                    break
            
            if not chrome_path:
                chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        else:
            # Linux
            which_result = shutil.which("google-chrome") or shutil.which("chrome") or shutil.which("chromium")
            if which_result:
                chrome_path = which_result
                exists = os.path.exists(which_result)
            else:
                chrome_path = "/usr/bin/google-chrome"
        
        return {
            "success": True,
            "path": chrome_path,
            "exists": exists,
            "platform": system.lower(),
        }
    except Exception as exc:
        logger.exception("get_chrome_auto_path failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/config")
def get_all_configs() -> dict[str, Any]:
    """获取所有配置（用于设置界面）"""
    try:
        return ConfigService.get_all_configs()
    except Exception as exc:
        logger.exception("get_all_configs failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/service/clear-old-data")
def clear_old_data() -> dict[str, Any]:
    """
    清除旧的任务数据
    
    删除 data/tasks 目录下所有旧的任务文件夹，释放磁盘空间
    不会删除当前正在运行的任务
    """
    try:
        from app.config import DATA_DIR
        
        tasks_dir = DATA_DIR / "tasks"
        if not tasks_dir.exists():
            return {"success": True, "deleted_count": 0, "message": "没有旧数据需要清除"}
        
        # 获取当前运行的任务ID，避免删除
        current_task_id = None
        service_status = task_manager.get_service_status()
        if service_status.get("is_running"):
            current_task_id = service_status.get("current_task_id")
        
        deleted_count = 0
        failed_count = 0
        deleted_tasks = []
        failed_tasks = []
        
        # 遍历任务文件夹
        for task_dir in tasks_dir.iterdir():
            if not task_dir.is_dir():
                continue
            
            task_id = task_dir.name
            
            # 跳过当前正在运行的任务
            if task_id == current_task_id:
                logger.info(f"[clear_old_data] Skipping current running task: {task_id}")
                continue
            
            try:
                # 递归删除任务文件夹
                import shutil
                shutil.rmtree(task_dir)
                deleted_count += 1
                deleted_tasks.append(task_id)
                logger.info(f"[clear_old_data] Deleted task folder: {task_id}")
            except Exception as e:
                failed_count += 1
                failed_tasks.append(task_id)
                logger.error(f"[clear_old_data] Failed to delete task {task_id}: {e}")
        
        result = {
            "success": True,
            "deleted_count": deleted_count,
            "failed_count": failed_count,
            "message": f"已清除 {deleted_count} 个任务文件夹" + (f"，{failed_count} 个失败" if failed_count > 0 else ""),
        }
        
        if failed_count > 0:
            result["failed_tasks"] = failed_tasks
        
        logger.info(f"[clear_old_data] Cleared {deleted_count} tasks, failed {failed_count}")
        return result
        
    except Exception as exc:
        logger.exception("clear_old_data failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc

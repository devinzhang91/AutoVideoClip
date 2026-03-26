from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ClapperboardOptions(BaseModel):
    enabled: bool = Field(default=False, description="是否启用 clapperboard 分镜生成")
    image_only: bool = Field(default=True, description="是否仅使用分镜图片，不生成分镜视频")
    aspect_ratio: str = Field(default="9:16", description="分镜素材比例")
    image_size: str = Field(default="2K", description="分镜图片规格")
    enable_cover: bool = Field(default=True, description="是否生成封面")
    prompt_style: str = Field(default="扁平矢量", description="分镜风格")
    chat_model: str = Field(default="", description="文本模型")
    image_model: str = Field(default="", description="图片模型")
    video_model: str = Field(default="", description="视频模型")
    image_concurrency: int = Field(default=4, ge=1, le=10)
    video_concurrency: int = Field(default=2, ge=1, le=10)
    pip_position: str = Field(default="bottom-right")
    pip_scale: float = Field(default=0.24, gt=0.1, le=0.6)
    pip_margin_right: int = Field(default=48, ge=0)
    pip_margin_bottom: int = Field(default=48, ge=0)
    pip_mode: str = Field(default="pip", description="画中画模式: pip=跟随字幕时长, image=配图模式(最大5秒)")


class TaskCreateRequest(BaseModel):
    script: str = Field(min_length=1)
    smart_editing_strategy: Literal["none", "optimize", "condense"] = Field(
        default="none",
        description="智能剪辑策略: none=不使用, optimize=优化, condense=精简"
    )
    vibe_mode: bool = Field(
        default=False,
        description="Vibe模式: 使用单次LLM请求完成排序+校正+分段"
    )
    enable_chapters: bool = Field(
        default=True,
        description="智能章节: 启用LLM章节分段和章节相关渲染"
    )
    pause_threshold: float = Field(
        default=0.8,
        ge=0.1,
        le=5.0,
        description="停顿检测阈值(秒): 当两字幕间隔超过此值时视为明显停顿，默认0.8秒"
    )
    safety_margin: float = Field(
        default=0.1,
        ge=0.0,
        le=1.0,
        description="安全时间(秒): 剪辑时预留前后片段的安全时间，默认0.1秒"
    )
    enable_clapperboard: bool = Field(
        default=False,
        description="是否启用 clapperboard 生成分镜图/视频"
    )
    clapperboard: ClapperboardOptions = Field(
        default_factory=ClapperboardOptions,
        description="clapperboard 配置"
    )


class TaskCreateResponse(BaseModel):
    task_id: str
    created_at: datetime


class UploadResponse(BaseModel):
    task_id: str
    uploaded: list[str]


class ProcessResponse(BaseModel):
    task_id: str
    status: Literal["started", "completed", "failed"]
    output: dict


class TaskStatusResponse(BaseModel):
    task_id: str
    step: str
    progress: int
    status: Literal["pending", "processing", "completed", "failed"]
    message: str | None = None


class TaskResultResponse(BaseModel):
    task_id: str
    result: dict


class TaskArtifactsResponse(BaseModel):
    task_id: str
    artifacts: dict


class RenderResponse(BaseModel):
    task_id: str
    render_output: dict


class PreviewInfoResponse(BaseModel):
    task_id: str
    project_dir: str
    preview_url: str
    preview_port: int
    dependencies_installed: bool
    composition: dict


class PreviewStartResponse(BaseModel):
    task_id: str
    preview_url: str
    status: str
    message: str


class ClapperboardStatusResponse(BaseModel):
    task_id: str
    enabled: bool
    state: str
    phase: str
    progress: int
    message: str | None = None
    summary: dict = Field(default_factory=dict)

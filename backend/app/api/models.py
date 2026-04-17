from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class CoverOptions(BaseModel):
    """独立封面生成配置（不依赖场记板）"""
    enabled: bool = Field(default=False, description="是否生成封面")
    title: str = Field(default="", description="封面标题，为空时自动生成")
    keyword: str = Field(default="", description="高亮关键字（色号 #00F8FD），为空时从标题中自动提取")
    use_script_cover: bool = Field(default=False, description="是否根据文案内容提取关键词增强封面 prompt")
    image_model: str = Field(default="", description="图像生成模型，为空时用系统默认")
    aspect_ratio: str = Field(default="9:16", description="封面比例，默认与分镜比例保持一致")
    image_size: str = Field(default="2K", description="封面图片规格，默认与分镜规格保持一致")
    frame_ms: int = Field(default=30, ge=1, le=5000, description="封面在主轨道的持续时长（毫秒），默认 30ms（≈1帧@30fps）")


class ClapperboardOptions(BaseModel):
    enabled: bool = Field(default=False, description="是否启用 clapperboard 分镜生成")
    max_scenes_mode: Literal["auto", "manual"] = Field(default="auto", description="分镜数量模式: auto=自动估算, manual=手动指定")
    max_scenes: int = Field(default=12, ge=4, le=24, description="最大分镜数")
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
    enable_image_translation: bool = Field(default=False, description="是否翻译图片文字为中文")


class TaskCreateRequest(BaseModel):
    script: str = Field(..., min_length=0)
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
    cover: CoverOptions = Field(
        default_factory=CoverOptions,
        description="独立封面生成配置"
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


class CoverUploadResponse(BaseModel):
    task_id: str
    plate_path: str
    filename: str


class CoverStatusResponse(BaseModel):
    task_id: str
    enabled: bool
    status: str
    title: str | None = None
    keyword: str | None = None
    title_source: str | None = None  # "user" | "auto"
    keyword_source: str | None = None  # "user" | "auto"
    title_generation_fallback: bool | None = None
    keyword_generation_fallback: bool | None = None
    mode: str | None = None  # "t2i" | "i2i"
    prompt: str | None = None
    aspect_ratio: str | None = None
    cover_path: str | None = None
    error: str | None = None

"""Pipeline constants and configuration."""

from typing import Final

# Workflow steps definition
WORKFLOW_STEPS: Final[list[tuple[str, str]]] = [
    ("extract_audio", "音频提取"),
    ("asr", "语音识别"),
    ("llm_segment_sorting", "片段排序"),
    ("llm_correction", "文本校正"),
    ("subtitle_alignment", "字幕对齐"),
    ("smart_editing", "智能剪辑"),
    ("llm_chapters", "章节分段"),
    ("chapter_merge", "片段合并"),
    ("ffmpeg_clip", "视频剪辑"),
    ("generate_cover", "生成封面"),
    ("build_remotion", "构建合成配置"),
    ("generate_remotion_project", "生成预览项目"),
]

# Default configuration constants
DEFAULT_ASR_CONCURRENCY: Final[int] = 5
DEFAULT_LLM_CORRECTION_CONCURRENCY: Final[int] = 5
MAX_ASR_CONCURRENCY: Final[int] = 5
MAX_LLM_CORRECTION_CONCURRENCY: Final[int] = 5

# Video processing constants
DEFAULT_FPS: Final[int] = 30
DEFAULT_VIDEO_WIDTH: Final[int] = 1920
DEFAULT_VIDEO_HEIGHT: Final[int] = 1080

# Clapperboard constants
MAX_IMAGE_MODE_DURATION_MS: Final[int] = 5000
MIN_CLAPPERBOARD_MAX_SCENES: Final[int] = 4
MAX_CLAPPERBOARD_MAX_SCENES: Final[int] = 24

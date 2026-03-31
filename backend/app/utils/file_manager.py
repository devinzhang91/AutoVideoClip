from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.config import DATA_DIR


class TaskFileManager:
    def __init__(self) -> None:
        self.tasks_root = DATA_DIR / "tasks"
        self.tasks_root.mkdir(parents=True, exist_ok=True)

    def new_task_id(self) -> str:
        ts = datetime.now(tz=timezone.utc).strftime("%Y%m%d%H%M%S")
        return f"task_{ts}_{uuid4().hex[:6]}"

    def task_dir(self, task_id: str) -> Path:
        return self.tasks_root / task_id

    def build_layout(self, task_id: str) -> Path:
        root = self.task_dir(task_id)
        for name in [
            "original_videos",
            "audio",
            "segments",
            "subtitles",
            "output",
            "clapperboard",
            "clapperboard/scene_images",
            "clapperboard/scene_videos",
            "clapperboard/cover",
            "cover",
            "cover/plate",
            "cover/output",
        ]:
            (root / name).mkdir(parents=True, exist_ok=True)
        return root

    def ensure_task_exists(self, task_id: str) -> Path:
        root = self.task_dir(task_id)
        if not root.exists():
            raise FileNotFoundError(f"task not found: {task_id}")
        return root

    def local_video_path(self, task_id: str, filename: str) -> Path:
        return self.task_dir(task_id) / "original_videos" / filename

    def asr_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "asr_results.json"

    def correction_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "llm_correction.json"

    def segment_sorting_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "llm_segment_sorting.json"

    def clipping_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "llm_clipping.json"

    def chapters_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "llm_chapters.json"

    def smart_editing_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "smart_editing.json"

    def alignment_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "subtitle_alignment.json"

    def remotion_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "remotion_input.json"

    def status_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "status.json"

    def config_file(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "config.json"

    def clapperboard_dir(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "clapperboard"

    def clapperboard_images_dir(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_images"

    def clapperboard_videos_dir(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_videos"

    def clapperboard_cover_dir(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "cover"

    def clapperboard_config_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "config.json"

    def clapperboard_status_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "status.json"

    def clapperboard_scenes_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scenes.json"

    def clapperboard_prompts_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_prompts.json"

    def clapperboard_video_prompts_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_video_prompts.json"

    def clapperboard_images_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_images.json"

    def clapperboard_alignment_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_alignment.json"

    def clapperboard_videos_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "scene_videos.json"

    def clapperboard_cover_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "cover.json"

    def clapperboard_manifest_file(self, task_id: str) -> Path:
        return self.clapperboard_dir(task_id) / "manifest.json"

    # -------- 独立封面 --------

    def cover_dir(self, task_id: str) -> Path:
        return self.task_dir(task_id) / "cover"

    def cover_plate_dir(self, task_id: str) -> Path:
        return self.cover_dir(task_id) / "plate"

    def cover_output_dir(self, task_id: str) -> Path:
        return self.cover_dir(task_id) / "output"

    def cover_status_file(self, task_id: str) -> Path:
        return self.cover_dir(task_id) / "cover.json"

"""Cover builder for clapperboard."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.services.clapperboard.ffmpeg_helper import FFmpegHelper
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import write_json

logger = logging.getLogger(__name__)


class CoverBuilder:
    """Build cover images for clapperboard."""

    def __init__(self, fm: TaskFileManager) -> None:
        self.fm = fm

    def build(
        self,
        task_id: str,
        script: str,
        scenes: list[dict[str, Any]],
        enable_cover: bool,
    ) -> dict[str, Any]:
        """Build cover for the task."""
        cover_dir = self.fm.clapperboard_cover_dir(task_id)
        cover_dir.mkdir(parents=True, exist_ok=True)
        bg_path = cover_dir / "cover_bg.png"
        final_path = cover_dir / "cover_final.png"

        if not enable_cover:
            payload = {
                "task_id": task_id,
                "status": "disabled",
                "main_title": "",
                "sub_title": "",
                "cover_background_path": "",
                "cover_final_path": "",
            }
            write_json(self.fm.clapperboard_cover_file(task_id), payload)
            return payload

        main_title = (scenes[0].get("text", "") if scenes else script[:18]).strip()[:18] or "AI剪辑场记板"
        sub_title = (script.strip()[:24] or "文案生成参考分镜").strip()

        FFmpegHelper.build_placeholder_image(bg_path)

        # Build cover with text overlay
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(bg_path),
            "-vf",
            (
                "drawtext=fontfile=/System/Library/Fonts/PingFang.ttc:"
                f"text='{FFmpegHelper.escape_drawtext(main_title)}':"
                "fontcolor=white:fontsize=72:x=(w-text_w)/2:y=h*0.14,"
                "drawtext=fontfile=/System/Library/Fonts/PingFang.ttc:"
                f"text='{FFmpegHelper.escape_drawtext(sub_title)}':"
                "fontcolor=white:fontsize=42:x=(w-text_w)/2:y=h*0.24"
            ),
            "-frames:v",
            "1",
            str(final_path),
        ]
        ok = FFmpegHelper.run_ffmpeg(cmd)
        if not ok:
            try:
                final_path.write_bytes(bg_path.read_bytes())
            except Exception:
                pass

        payload = {
            "task_id": task_id,
            "status": "completed",
            "main_title": main_title,
            "sub_title": sub_title,
            "cover_background_path": str(bg_path),
            "cover_final_path": str(final_path),
            "layout": {
                "canvas_ratio": "9:16",
                "size": "1080x1920",
                "title_align": "top-center",
                "subtitle_align": "top-center",
            },
        }
        write_json(self.fm.clapperboard_cover_file(task_id), payload)
        return payload

"""FFmpeg helper utilities for clapperboard."""

from __future__ import annotations

import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class FFmpegHelper:
    """FFmpeg utilities for clapperboard."""

    @staticmethod
    def run_ffmpeg(cmd: list[str]) -> bool:
        """Run ffmpeg command."""
        try:
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                logger.warning("[Clapperboard] ffmpeg failed: %s", proc.stderr.strip()[:300])
                return False
            return True
        except Exception as exc:
            logger.warning("[Clapperboard] ffmpeg execution failed: %s", exc)
            return False

    @staticmethod
    def build_placeholder_image(path: Path) -> None:
        """Build a placeholder image."""
        path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x1d2b36:s=1080x1920",
            "-frames:v", "1", str(path),
        ]
        if not FFmpegHelper.run_ffmpeg(cmd):
            path.write_bytes(b"")

    @staticmethod
    def build_placeholder_video(image_path: Path, video_path: Path, duration_sec: float) -> None:
        """Build a placeholder video from image."""
        video_path.parent.mkdir(parents=True, exist_ok=True)
        dur = max(0.2, duration_sec)

        if image_path.exists() and image_path.stat().st_size > 0:
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-i", str(image_path),
                "-t", f"{dur:.3f}", "-vf", "scale=1080:1920,format=yuv420p",
                "-r", "30", "-c:v", "libx264", str(video_path),
            ]
        else:
            cmd = [
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", f"color=c=0x111111:s=1080x1920:d={dur:.3f}",
                "-r", "30", "-c:v", "libx264", str(video_path),
            ]
        FFmpegHelper.run_ffmpeg(cmd)

    @staticmethod
    def concat_videos(clip_paths: list[Path], output_path: Path) -> bool:
        """Concatenate videos using ffmpeg."""
        if not clip_paths:
            return False

        if len(clip_paths) == 1:
            try:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(clip_paths[0].read_bytes())
                return True
            except Exception as exc:
                logger.warning("[Clapperboard] single clip copy failed: %s", exc)
                return False

        output_path.parent.mkdir(parents=True, exist_ok=True)
        list_file = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix="_concat.txt", delete=False, encoding="utf-8") as f:
                list_file = Path(f.name)
                for path in clip_paths:
                    escaped = str(path).replace("'", "'\\''")
                    f.write(f"file '{escaped}'\n")

            cmd = [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output_path),
            ]
            return FFmpegHelper.run_ffmpeg(cmd)
        except Exception as exc:
            logger.warning("[Clapperboard] concat videos failed: %s", exc)
            return False
        finally:
            if list_file and list_file.exists():
                try:
                    list_file.unlink()
                except Exception:
                    pass

    @staticmethod
    def escape_drawtext(text: str) -> str:
        """Escape text for ffmpeg drawtext filter."""
        return (
            (text or "")
            .replace("\\", "\\\\")
            .replace(":", "\\:")
            .replace("'", "\\'")
            .replace("%", "\\%")
            .replace(",", "\\,")
        )

from __future__ import annotations

import json
import logging
import os
import platform
import subprocess
from datetime import timedelta
from pathlib import Path
from typing import Any

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

# 项目根目录
REPO_ROOT = DATA_DIR.parent

def _which(cmd: str) -> str | None:
    """查找系统命令的完整路径"""
    try:
        result = subprocess.run(["which", cmd], capture_output=True, text=True)
        if result.returncode == 0:
            path = result.stdout.strip()
            return path if path else None
    except Exception:
        pass
    return None


# 本地 FFmpeg 路径（优先使用系统安装的 FFmpeg，其次使用 Remotion 自带的）
def _get_ffmpeg_paths() -> tuple[str, str, str | None]:
    """获取 FFmpeg 和 FFprobe 的路径，以及库目录（macOS/Linux需要）
    
    优先级：
    1. 系统本地安装的 ffmpeg（通过 which 查找）
    2. Remotion 自带的 ffmpeg
    
    Returns:
        (ffmpeg_path, ffprobe_path, lib_dir) 其中 lib_dir 是动态库目录（可选）
    """
    system = platform.system()
    arch = platform.machine()
    
    lib_dir = None
    
    # 第一步：尝试查找系统本地安装的 FFmpeg
    system_ffmpeg = _which("ffmpeg")
    system_ffprobe = _which("ffprobe")
    
    if system_ffmpeg:
        ffmpeg_path = system_ffmpeg
        ffprobe_path = system_ffprobe if system_ffprobe else "ffprobe"
        logger.info("[FFmpeg] Using system installed FFmpeg: %s", ffmpeg_path)
        return ffmpeg_path, ffprobe_path, lib_dir
    
    # 第二步：使用 Remotion 内置的 FFmpeg
    if system == "Darwin":
        if arch == "arm64":
            compositor_dir = REPO_ROOT / "remotion" / "node_modules" / "@remotion" / "compositor-darwin-arm64"
        else:
            compositor_dir = REPO_ROOT / "remotion" / "node_modules" / "@remotion" / "compositor-darwin-x64"
    elif system == "Linux":
        compositor_dir = REPO_ROOT / "remotion" / "node_modules" / "@remotion" / "compositor-linux-x64"
    elif system == "Windows":
        compositor_dir = REPO_ROOT / "remotion" / "node_modules" / "@remotion" / "compositor-win32-x64"
    else:
        compositor_dir = None
    
    if compositor_dir:
        remotion_ffmpeg = compositor_dir / "ffmpeg"
        remotion_ffprobe = compositor_dir / "ffprobe"
        
        if system == "Windows":
            remotion_ffmpeg = compositor_dir / "ffmpeg.exe"
            remotion_ffprobe = compositor_dir / "ffprobe.exe"
        
        if remotion_ffmpeg.exists():
            ffmpeg_path = str(remotion_ffmpeg)
            ffprobe_path = str(remotion_ffprobe) if remotion_ffprobe.exists() else "ffprobe"
            # 对于 macOS/Linux，需要设置库路径
            if system in ("Darwin", "Linux"):
                lib_dir = str(compositor_dir)
            logger.info("[FFmpeg] Using Remotion bundled FFmpeg: %s", ffmpeg_path)
            return ffmpeg_path, ffprobe_path, lib_dir
    
    # 最后回退到 PATH 中的 ffmpeg（可能不存在）
    logger.warning("[FFmpeg] No FFmpeg found, falling back to 'ffmpeg' command")
    return "ffmpeg", "ffprobe", None


def _get_ffmpeg_env() -> dict[str, str]:
    """获取运行 FFmpeg 所需的环境变量"""
    env = os.environ.copy()
    _, _, lib_dir = _get_ffmpeg_paths()
    
    if lib_dir:
        system = platform.system()
        if system == "Darwin":
            # macOS: 设置 DYLD_LIBRARY_PATH
            env["DYLD_LIBRARY_PATH"] = lib_dir
        elif system == "Linux":
            # Linux: 设置 LD_LIBRARY_PATH
            env["LD_LIBRARY_PATH"] = lib_dir
    
    return env


def _to_srt_time(value_ms: float) -> str:
    """Convert milliseconds to SRT time format (HH:MM:SS,mmm)."""
    ms = int(value_ms)
    td = timedelta(milliseconds=ms)
    total = int(td.total_seconds())
    hours = total // 3600
    minutes = (total % 3600) // 60
    seconds = total % 60
    millis = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


class FFmpegService:
    def __init__(self) -> None:
        self._ffmpeg_path, self._ffprobe_path, self._lib_dir = _get_ffmpeg_paths()
        logger.info("[FFmpegService] Initialized: ffmpeg=%s, ffprobe=%s, lib_dir=%s", self._ffmpeg_path, self._ffprobe_path, self._lib_dir)

    def clip_video(self, video_path: Path, start_ms: float, end_ms: float, output_path: Path) -> None:
        """Clip video from start_ms to end_ms (both in milliseconds)."""
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            # Convert milliseconds to seconds for ffmpeg
            start_sec = start_ms / 1000.0
            end_sec = end_ms / 1000.0
            duration = max(0.0, end_sec - start_sec)
            cmd = [
                self._ffmpeg_path,
                "-y",
                "-ss",
                str(start_sec),
                "-i",
                str(video_path),
                "-t",
                str(duration),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                str(output_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, env=_get_ffmpeg_env())
            if proc.returncode != 0:
                logger.error("ffmpeg clip failed: %s %.3f-%.3f", video_path, start_sec, end_sec)
                raise RuntimeError(f"ffmpeg clip failed: {proc.stderr}")
            logger.debug("video clipped: %.3fs-%.3fs", start_sec, end_sec)
        except Exception as exc:
            logger.exception("clip_video failed: video=%s", video_path)
            raise

    def write_simple_srt(self, subtitle_path: Path, text: str, duration_ms: float) -> None:
        """Write SRT subtitle file. duration_ms is in milliseconds."""
        try:
            subtitle_path.parent.mkdir(parents=True, exist_ok=True)
            subtitle_path.write_text(
                f"1\n{_to_srt_time(0)} --> {_to_srt_time(duration_ms)}\n{text}\n",
                encoding="utf-8",
            )
            logger.debug("srt written: %.0fms", duration_ms)
        except Exception as exc:
            logger.exception("write_simple_srt failed: path=%s", subtitle_path)
            raise

    def get_video_resolution(self, video_path: Path) -> dict[str, Any] | None:
        """Get video resolution using ffprobe.
        
        Returns:
            Dict with width, height, and aspect_ratio, or None if failed.
        """
        try:
            cmd = [
                self._ffprobe_path,
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "json",
                str(video_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=_get_ffmpeg_env())
            if proc.returncode != 0:
                logger.error("ffprobe failed: %s", proc.stderr)
                return None
            
            data = json.loads(proc.stdout)
            streams = data.get("streams", [])
            if not streams:
                return None
            
            stream = streams[0]
            width = int(stream.get("width", 0))
            height = int(stream.get("height", 0))
            
            if width == 0 or height == 0:
                return None
            
            # Calculate aspect ratio
            aspect_ratio = width / height
            
            # Determine orientation
            if aspect_ratio > 1.2:
                orientation = "landscape"  # 横屏 (16:9, 4:3, etc.)
            elif aspect_ratio < 0.9:
                orientation = "portrait"   # 竖屏 (9:16, etc.)
            else:
                orientation = "square"     # 接近方形
            
            return {
                "width": width,
                "height": height,
                "aspect_ratio": aspect_ratio,
                "orientation": orientation,
            }
        except Exception as exc:
            logger.exception("get_video_resolution failed: %s", video_path)
            return None

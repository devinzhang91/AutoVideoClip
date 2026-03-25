from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from app.services.ffmpeg_service import _get_ffmpeg_paths, _get_ffmpeg_env


logger = logging.getLogger(__name__)


class AudioService:
    def __init__(self) -> None:
        self._ffmpeg_path, self._ffprobe_path, _ = _get_ffmpeg_paths()
        logger.info("[AudioService] Initialized: ffmpeg=%s, ffprobe=%s", self._ffmpeg_path, self._ffprobe_path)

    def extract_wav_16k_mono(self, video_path: Path, output_path: Path) -> None:
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            cmd = [
                self._ffmpeg_path,
                "-y",
                "-i",
                str(video_path),
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                str(output_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, env=_get_ffmpeg_env())
            if proc.returncode != 0:
                logger.error("ffmpeg extract audio failed: %s", video_path)
                raise RuntimeError(f"ffmpeg extract audio failed: {proc.stderr}")
            logger.debug("audio extracted: %s", output_path)
        except Exception as exc:
            logger.exception("extract_wav_16k_mono failed: video_path=%s", video_path)
            raise

    def probe_duration(self, media_path: Path) -> float:
        try:
            cmd = [
                self._ffprobe_path,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, env=_get_ffmpeg_env())
            if proc.returncode != 0:
                logger.warning("ffprobe failed: %s", media_path)
                return 0.0
            duration = float(proc.stdout.strip())
            pass  # duration logged at info level above
            return duration
        except ValueError as exc:
            logger.error("probe_duration parse failed: media_path=%s stdout=%s", media_path, proc.stdout if proc else "n/a")
            return 0.0
        except Exception as exc:
            logger.exception("probe_duration failed: media_path=%s", media_path)
            return 0.0

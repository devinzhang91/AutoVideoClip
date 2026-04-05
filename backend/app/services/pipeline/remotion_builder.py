"""Remotion input builder."""

import logging
from pathlib import Path
from typing import Any

from app.services.ffmpeg_service import FFmpegService
from app.services.export_data_service import ExportDataService
from app.utils.file_manager import TaskFileManager

logger = logging.getLogger(__name__)


class RemotionBuilder:
    """Builds Remotion input configuration."""

    def __init__(
        self,
        fm: TaskFileManager,
        ffmpeg_service: FFmpegService,
        system_config: dict[str, Any],
        export_data_service: ExportDataService,
    ) -> None:
        self.fm = fm
        self.ffmpeg_service = ffmpeg_service
        self.system_config = system_config
        self.export_data_service = export_data_service

    def build(
        self,
        task_id: str,
        clips: list[dict[str, Any]],
        subtitle_tracks: list[dict[str, Any]],
        chapters_data: dict[str, Any],
        original_videos: list[dict[str, Any]] | None = None,
        alignment_segments: list[dict[str, Any]] | None = None,
        clapperboard_cfg: dict[str, Any] | None = None,
        cover_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build complete Remotion input."""
        fps = int(self.system_config.get("video", {}).get("default_fps", 30))
        width, height = self._detect_resolution(task_id, original_videos)

        cover_data = cover_info or {}
        cover_enabled = bool(cover_data.get("enabled", False))
        cover_completed = str(cover_data.get("status", "")).lower() == "completed"
        cover_path = str(cover_data.get("cover_path", "") or "")
        cover_frame_ms = self._parse_cover_frame_ms(cover_data.get("frame_ms", 30))
        cover_frames = max(1, int(round(cover_frame_ms * fps / 1000.0)))
        insert_cover = cover_enabled and cover_completed and bool(cover_path)

        current_frame = cover_frames if insert_cover else 0
        timeline_ms = 0.0
        video_tracks: list[dict[str, Any]] = []

        if insert_cover:
            video_tracks.append({
                "id": "cover_frame",
                "type": "image",
                "src": cover_path,
                "start_frame": 0,
                "duration_frames": cover_frames,
                "chapter_index": -1,
            })

        for clip in clips:
            clip_id = clip.get("id", "clip")
            duration_ms = max(0.0, float(clip["time_range"]["end"]) - float(clip["time_range"]["start"]))
            raw_start_frame = int(round(timeline_ms * fps / 1000.0))
            raw_end_frame = int(round((timeline_ms + duration_ms) * fps / 1000.0))
            frames = max(1, raw_end_frame - raw_start_frame)
            start_frame = raw_start_frame + (cover_frames if insert_cover else 0)

            video_tracks.append({
                "id": f"track_{clip_id}",
                "type": "video",
                "src": str(self.fm.task_dir(task_id) / "segments" / f"{clip_id}.mp4"),
                "start_frame": start_frame,
                "duration_frames": frames,
                "video_index": clip.get("video_index"),
                "chapter_index": clip.get("chapter_index", 0),
            })
            current_frame = max(current_frame, start_frame + frames)
            timeline_ms += duration_ms

        self._update_subtitle_tracks(subtitle_tracks, video_tracks)

        main_chapters = chapters_data.get("main_chapters", []) or chapters_data.get("chapters", [])
        sub_chapters = chapters_data.get("sub_chapters", [])

        for i, ch in enumerate(main_chapters):
            ch["chapter_index"] = i
        for i, sch in enumerate(sub_chapters):
            sch["sub_chapter_index"] = i

        sentence_timing_map = self._build_sentence_timing_map(alignment_segments)

        return {
            "task_id": task_id,
            "composition": {
                "width": width,
                "height": height,
                "fps": fps,
                "duration_in_frames": current_frame,
            },
            "tracks": {
                "video_main": video_tracks,
                "video_pip": [],
                "video": video_tracks,
                "subtitles": subtitle_tracks,
                "chapters": main_chapters,
                "sub_chapters": sub_chapters,
            },
            "layout": {
                "pip": {
                    "enabled": bool((clapperboard_cfg or {}).get("enabled", False)),
                    "position": (clapperboard_cfg or {}).get("pip_position", "bottom-right"),
                    "width_ratio": float((clapperboard_cfg or {}).get("pip_scale", 0.24) or 0.24),
                    "margin_right": int((clapperboard_cfg or {}).get("pip_margin_right", 48) or 48),
                    "margin_bottom": int((clapperboard_cfg or {}).get("pip_margin_bottom", 48) or 48),
                }
            },
            "cover": {
                "enabled": cover_enabled,
                "inserted": insert_cover,
                "duration_frames": cover_frames if insert_cover else 0,
                "cover_path": cover_path if insert_cover else "",
            },
            "sentence_timing_map": sentence_timing_map,
            "styles": {
                "subtitle": self._get_subtitle_style(),
            },
        }

    def _detect_resolution(
        self, task_id: str, original_videos: list[dict[str, Any]] | None
    ) -> tuple[int, int]:
        """Detect video resolution from first video."""
        width, height = 1920, 1080
        if not original_videos:
            return width, height

        first_video = original_videos[0]
        video_path = self.fm.task_dir(task_id) / first_video.get("original_path", "")
        if not video_path.exists():
            logger.warning("[Remotion] Video not found: %s", video_path)
            return width, height

        resolution = self.ffmpeg_service.get_video_resolution(video_path)
        if resolution:
            width = resolution["width"]
            height = resolution["height"]
            logger.debug("[Remotion] Resolution: %dx%d (%s)", width, height, resolution.get("orientation", ""))
        else:
            logger.warning("[Remotion] Failed to detect resolution, using default")

        return width, height

    def _parse_cover_frame_ms(self, frame_ms: Any) -> int:
        """Parse cover frame duration in ms."""
        try:
            return int(frame_ms or 30)
        except (TypeError, ValueError):
            return 30

    def _update_subtitle_tracks(
        self, subtitle_tracks: list[dict[str, Any]], video_tracks: list[dict[str, Any]]
    ) -> None:
        """Update subtitle tracks with frame information from video tracks."""
        clip_to_track = {track["id"].replace("track_", ""): track for track in video_tracks}

        for sub_track in subtitle_tracks:
            clip_id = sub_track.get("clip_id")
            if clip_id and clip_id in clip_to_track:
                video_track = clip_to_track[clip_id]
                sub_track["start_frame"] = video_track["start_frame"]
                sub_track["duration_frames"] = video_track["duration_frames"]
                sub_track["end_frame"] = video_track["start_frame"] + video_track["duration_frames"]
                sub_track["chapter_index"] = video_track.get("chapter_index")

                clip_start_time = float(sub_track.get("clip_start_time", 0))
                for seg in sub_track.get("segments", []):
                    if isinstance(seg, dict):
                        abs_start = float(seg.get("start_time", 0))
                        abs_end = float(seg.get("end_time", 0))
                        seg["start_time"] = max(0, abs_start - clip_start_time)
                        seg["end_time"] = max(0, abs_end - clip_start_time)

    def _build_sentence_timing_map(
        self, alignment_segments: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        """Build sentence timing map from alignment segments."""
        timing_map = {}
        if alignment_segments:
            for seg in alignment_segments:
                seg_id = seg.get("id")
                if seg_id:
                    timing_map[seg_id] = {
                        "start_time": seg.get("start_time"),
                        "end_time": seg.get("end_time"),
                        "video_index": seg.get("video_index"),
                    }
        return timing_map

    def _get_subtitle_style(self) -> dict[str, Any]:
        """Get subtitle style configuration."""
        from app.config import load_subtitle_style_config
        return load_subtitle_style_config().get("default_style", {})

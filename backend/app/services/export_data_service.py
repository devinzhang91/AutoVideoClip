from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.services.clapperboard_orchestrator_service import ClapperboardOrchestratorService
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json


logger = logging.getLogger(__name__)

# Constants
MAX_IMAGE_MODE_DURATION_MS = 5000  # 5 seconds max for image mode


class ExportDataService:
    """导出数据服务：负责聚合导出所需的数据，计算时间线映射和场景分片。

    所有方法均为纯数据转换，不调用任何外部 service。
    与 PipelineService 通过 JSON 文件解耦。
    """

    def __init__(
        self,
        fm: TaskFileManager,
        system_config: dict[str, Any],
    ) -> None:
        self.fm = fm
        self.system_config = system_config

    def _read_if_exists(self, path: Path) -> dict[str, Any]:
        try:
            return read_json(path)
        except Exception:
            return {}

    # -------------------------------------------------------------------------
    # Public: 供 TaskService 导出方法调用
    # -------------------------------------------------------------------------

    def get_clipping_data(self, task_id: str) -> dict[str, Any]:
        """聚合剪辑、对齐、章节、字幕、cover 等所有导出所需数据。"""
        clipping_data = self._read_if_exists(self.fm.clipping_file(task_id))
        alignment_data = self._read_if_exists(self.fm.alignment_file(task_id))
        chapters_data = self._read_if_exists(self.fm.chapters_file(task_id))
        config_data = self._read_if_exists(self.fm.config_file(task_id))

        enable_chapters = config_data.get("enable_chapters", True)

        clips = clipping_data.get("clips", [])
        subtitle_tracks = []

        segments = alignment_data.get("segments", [])
        for clip in clips:
            clip_id = clip.get("id", "")
            source_segment_ids = clip.get("source_segments", [])
            clip_subtitle_segments = []

            for seg_id in source_segment_ids:
                seg = next((s for s in segments if s.get("id") == seg_id), None)
                if seg and seg.get("corrected_text"):
                    marks = seg.get("marks", [])
                    has_remove = any(
                        m.get("suggestion") == "remove" for m in marks if isinstance(m, dict)
                    )
                    if not has_remove:
                        clip_subtitle_segments.append(
                            {
                                "id": seg_id,
                                "text": seg.get("corrected_text", ""),
                                "start_time": seg.get("start_time", 0),
                                "end_time": seg.get("end_time", 0),
                            }
                        )

            subtitle_tracks.append(
                {
                    "clip_id": clip_id,
                    "segments": clip_subtitle_segments,
                    "text": clip.get("text", ""),
                }
            )

        if not enable_chapters:
            return {
                "clips": clips,
                "subtitle_tracks": subtitle_tracks,
                "chapters": [],
                "sub_chapters": [],
                "reference_clips": self._build_clapperboard_reference_clips(task_id, clips),
                "scene_video_clips": self._build_clapperboard_scene_video_clips(task_id, clips),
                "cover": self._read_if_exists(self.fm.cover_status_file(task_id)),
                "videos": config_data.get("videos", []),
                "script": config_data.get("script", ""),
                "enable_chapters": False,
            }

        return {
            "clips": clips,
            "subtitle_tracks": subtitle_tracks,
            "chapters": chapters_data.get("main_chapters", chapters_data.get("chapters", [])),
            "sub_chapters": chapters_data.get("sub_chapters", []),
            "reference_clips": self._build_clapperboard_reference_clips(task_id, clips),
            "scene_video_clips": self._build_clapperboard_scene_video_clips(task_id, clips),
            "cover": self._read_if_exists(self.fm.cover_status_file(task_id)),
            "videos": config_data.get("videos", []),
            "script": config_data.get("script", ""),
            "enable_chapters": True,
        }

    def build_pip_tracks(
        self,
        task_id: str,
        fps: int,
        clips: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """构建 Remotion PiP 分镜轨道，供 PipelineService._build_remotion_input 调用。"""
        return self._build_clapperboard_pip_tracks(task_id, fps, clips)

    # -------------------------------------------------------------------------
    # 时间线映射 helpers
    # -------------------------------------------------------------------------

    def _build_clip_timeline_segments(
        self, clips: list[dict[str, Any]]
    ) -> list[dict[str, float | int]]:
        """从合并后的片段建立 source→timeline 映射表。"""
        timeline_segments: list[dict[str, float | int]] = []
        timeline_cursor_ms = 0.0

        for clip in clips:
            time_range = clip.get("time_range", {}) if isinstance(clip, dict) else {}
            video_index = int(clip.get("video_index", 0) or 0) if isinstance(clip, dict) else 0
            src_start = float(time_range.get("start", 0.0) or 0.0)
            src_end = float(time_range.get("end", src_start) or src_start)
            if src_end <= src_start:
                continue

            duration = src_end - src_start
            timeline_segments.append(
                {
                    "video_index": video_index,
                    "source_start_ms": src_start,
                    "source_end_ms": src_end,
                    "timeline_start_ms": timeline_cursor_ms,
                    "timeline_end_ms": timeline_cursor_ms + duration,
                }
            )
            timeline_cursor_ms += duration

        return timeline_segments

    def _map_source_interval_to_timeline(
        self,
        *,
        video_index: int,
        start_ms: float,
        end_ms: float,
        timeline_segments: list[dict[str, float | int]],
    ) -> list[tuple[float, float]]:
        """将源视频时间区间映射到 timeline 位置。"""
        if end_ms <= start_ms:
            return []

        mapped: list[tuple[float, float]] = []
        for seg in timeline_segments:
            if int(seg.get("video_index", 0)) != int(video_index):
                continue

            src_start = float(seg.get("source_start_ms", 0.0) or 0.0)
            src_end = float(seg.get("source_end_ms", src_start) or src_start)
            if src_end <= src_start:
                continue

            overlap_start = max(start_ms, src_start)
            overlap_end = min(end_ms, src_end)
            if overlap_end <= overlap_start:
                continue

            tl_start = float(seg.get("timeline_start_ms", 0.0) or 0.0)
            mapped_start = tl_start + (overlap_start - src_start)
            mapped_end = tl_start + (overlap_end - src_start)
            if mapped_end > mapped_start:
                mapped.append((mapped_start, mapped_end))

        mapped.sort(key=lambda x: x[0])
        merged: list[tuple[float, float]] = []
        for start, end in mapped:
            if not merged or start > merged[-1][1]:
                merged.append((start, end))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        return merged

    def _map_source_point_to_timeline_nearest(
        self,
        *,
        video_index: int,
        source_ms: float,
        timeline_segments: list[dict[str, float | int]],
    ) -> float | None:
        """将源视频单个时间点映射到 timeline 最近位置。"""
        best_pos: float | None = None
        best_dist: float | None = None

        for seg in timeline_segments:
            if int(seg.get("video_index", 0) or 0) != int(video_index):
                continue

            src_start = float(seg.get("source_start_ms", 0.0) or 0.0)
            src_end = float(seg.get("source_end_ms", src_start) or src_start)
            tl_start = float(seg.get("timeline_start_ms", 0.0) or 0.0)
            tl_end = float(seg.get("timeline_end_ms", tl_start) or tl_start)
            if src_end <= src_start or tl_end <= tl_start:
                continue

            if src_start <= source_ms <= src_end:
                pos = tl_start + (source_ms - src_start)
                dist = 0.0
            elif source_ms < src_start:
                pos = tl_start
                dist = src_start - source_ms
            else:
                pos = tl_end
                dist = source_ms - src_end

            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_pos = pos

        return best_pos

    def _extract_scene_timeline_spans(
        self,
        scene_item: dict[str, Any],
        timeline_segments: list[dict[str, float | int]],
    ) -> list[tuple[float, float]]:
        """提取单个分镜在 timeline 上的时间跨度。"""
        subtitles = scene_item.get("aligned_asr_subtitles", []) if isinstance(scene_item, dict) else []
        source_intervals: list[tuple[int, float, float]] = []

        for sub in subtitles:
            if not isinstance(sub, dict):
                continue
            video_index = int(sub.get("video_index", 0) or 0)
            start_ms = float(sub.get("start_time", 0.0) or 0.0)
            end_ms = float(sub.get("end_time", start_ms) or start_ms)
            if end_ms > start_ms:
                source_intervals.append((video_index, start_ms, end_ms))

        if not source_intervals:
            fallback_start = float(scene_item.get("start_time", 0.0) or 0.0)
            fallback_end = float(scene_item.get("end_time", fallback_start) or fallback_start)
            if fallback_end > fallback_start:
                fallback_video_index = 0
                if subtitles and isinstance(subtitles[0], dict):
                    fallback_video_index = int(subtitles[0].get("video_index", 0) or 0)
                source_intervals.append((fallback_video_index, fallback_start, fallback_end))

        if not source_intervals:
            return []

        clip_windows: list[tuple[float, float]] = []
        seen: set[tuple[float, float]] = set()
        for seg in timeline_segments:
            seg_video = int(seg.get("video_index", 0) or 0)
            src_start = float(seg.get("source_start_ms", 0.0) or 0.0)
            src_end = float(seg.get("source_end_ms", src_start) or src_start)
            if src_end <= src_start:
                continue

            overlaps = False
            for video_index, start_ms, end_ms in source_intervals:
                if seg_video != video_index:
                    continue
                if min(src_end, end_ms) > max(src_start, start_ms):
                    overlaps = True
                    break

            if not overlaps:
                continue

            tl_start = float(seg.get("timeline_start_ms", 0.0) or 0.0)
            tl_end = float(seg.get("timeline_end_ms", tl_start) or tl_start)
            key = (tl_start, tl_end)
            if tl_end > tl_start and key not in seen:
                seen.add(key)
                clip_windows.append(key)

        clip_windows.sort(key=lambda x: x[0])
        return clip_windows

    def _scene_anchor_start_timeline_ms(
        self,
        scene_item: dict[str, Any],
        timeline_segments: list[dict[str, float | int]],
    ) -> float | None:
        """通过第一个对齐字幕的起始时间找到分镜在 timeline 上的锚点。"""
        subtitles = scene_item.get("aligned_asr_subtitles", []) if isinstance(scene_item, dict) else []
        if not subtitles:
            return None

        first = subtitles[0]
        if not isinstance(first, dict):
            return None

        video_index = int(first.get("video_index", 0) or 0)
        start_ms = float(first.get("start_time", 0.0) or 0.0)
        mapped = self._map_source_interval_to_timeline(
            video_index=video_index,
            start_ms=start_ms,
            end_ms=start_ms + 1.0,
            timeline_segments=timeline_segments,
        )
        if not mapped:
            return None
        return float(mapped[0][0])

    def _assign_clip_windows_to_scenes(
        self,
        align_items: list[dict[str, Any]],
        timeline_segments: list[dict[str, float | int]],
    ) -> dict[str, list[tuple[float, float]]]:
        """将每个剪辑时间窗分配给归属的分镜。"""
        scene_ranges: list[dict[str, Any]] = []
        for item in align_items:
            scene_id = str(item.get("scene_id", ""))
            if not scene_id:
                continue
            subtitles = item.get("aligned_asr_subtitles", []) if isinstance(item, dict) else []
            video_index = 0
            if subtitles and isinstance(subtitles[0], dict):
                video_index = int(subtitles[0].get("video_index", 0) or 0)
            start_ms = float(item.get("start_time", 0.0) or 0.0)
            end_ms = float(item.get("end_time", start_ms) or start_ms)
            if end_ms < start_ms:
                end_ms = start_ms
            scene_ranges.append(
                {
                    "scene_id": scene_id,
                    "video_index": video_index,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                }
            )

        scene_ranges.sort(key=lambda x: (int(x.get("video_index", 0)), float(x.get("start_ms", 0.0))))
        out: dict[str, list[tuple[float, float]]] = {str(x.get("scene_id")): [] for x in scene_ranges}

        for seg in timeline_segments:
            seg_video = int(seg.get("video_index", 0) or 0)
            src_start = float(seg.get("source_start_ms", 0.0) or 0.0)
            src_end = float(seg.get("source_end_ms", src_start) or src_start)
            tl_start = float(seg.get("timeline_start_ms", 0.0) or 0.0)
            tl_end = float(seg.get("timeline_end_ms", tl_start) or tl_start)
            if src_end <= src_start or tl_end <= tl_start:
                continue

            mid = (src_start + src_end) / 2.0
            candidates = [r for r in scene_ranges if int(r.get("video_index", 0)) == seg_video]
            if not candidates:
                continue

            chosen = None
            for rng in candidates:
                if float(rng.get("start_ms", 0.0)) <= mid <= float(rng.get("end_ms", 0.0)):
                    chosen = rng
                    break

            if chosen is None:
                chosen = min(
                    candidates,
                    key=lambda r: min(
                        abs(mid - float(r.get("start_ms", 0.0))),
                        abs(mid - float(r.get("end_ms", 0.0))),
                    ),
                )

            scene_id = str(chosen.get("scene_id", ""))
            if scene_id:
                out.setdefault(scene_id, []).append((tl_start, tl_end))

        for scene_id, spans in out.items():
            spans.sort(key=lambda x: x[0])
            merged: list[tuple[float, float]] = []
            for start_ms, end_ms in spans:
                if not merged or start_ms > merged[-1][1]:
                    merged.append((start_ms, end_ms))
                else:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], end_ms))
            out[scene_id] = merged

        return out

    def _build_scene_display_windows(
        self,
        align_items: list[dict[str, Any]],
        timeline_segments: list[dict[str, float | int]],
    ) -> list[dict[str, Any]]:
        """为每个分镜构建显示窗口，并对齐到下一个分镜的起始时间。"""
        windows: list[dict[str, Any]] = []
        for order, item in enumerate(align_items, start=1):
            scene_id = str(item.get("scene_id", ""))
            if not scene_id:
                continue

            spans = self._extract_scene_timeline_spans(item, timeline_segments)
            if not spans:
                subtitles = item.get("aligned_asr_subtitles", []) if isinstance(item, dict) else []
                fallback_video_index = 0
                if subtitles and isinstance(subtitles[0], dict):
                    fallback_video_index = int(subtitles[0].get("video_index", 0) or 0)

                src_start = float(item.get("start_time", 0.0) or 0.0)
                src_end = float(item.get("end_time", src_start) or src_start)
                if src_end <= src_start:
                    src_end = src_start + 200.0

                mapped_start = self._map_source_point_to_timeline_nearest(
                    video_index=fallback_video_index,
                    source_ms=src_start,
                    timeline_segments=timeline_segments,
                )
                mapped_end = self._map_source_point_to_timeline_nearest(
                    video_index=fallback_video_index,
                    source_ms=src_end,
                    timeline_segments=timeline_segments,
                )

                if mapped_start is None and mapped_end is None:
                    continue
                if mapped_start is None:
                    mapped_start = float(mapped_end or 0.0)
                if mapped_end is None:
                    mapped_end = float(mapped_start)
                if mapped_end <= mapped_start:
                    mapped_end = mapped_start + 200.0

                spans = [(float(mapped_start), float(mapped_end))]

            anchor_start = self._scene_anchor_start_timeline_ms(item, timeline_segments)
            if anchor_start is not None:
                first_start, first_end = spans[0]
                if first_start <= anchor_start < first_end:
                    spans[0] = (anchor_start, first_end)

            start_ms = float(spans[0][0])
            end_ms = float(spans[-1][1])
            if end_ms <= start_ms:
                end_ms = start_ms + 200.0

            windows.append(
                {
                    "scene_id": scene_id,
                    "scene_index": int(item.get("index", order) or order),
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                }
            )

        windows.sort(key=lambda x: (float(x.get("start_ms", 0.0)), int(x.get("scene_index", 0))))
        for i in range(len(windows) - 1):
            cur = windows[i]
            nxt = windows[i + 1]
            cur_start = float(cur.get("start_ms", 0.0))
            next_start = float(nxt.get("start_ms", cur_start))
            if next_start <= cur_start:
                cur["end_ms"] = cur_start + 1.0
            else:
                cur["end_ms"] = next_start

        for w in windows:
            start_ms = float(w.get("start_ms", 0.0))
            end_ms = float(w.get("end_ms", start_ms))
            if end_ms <= start_ms:
                end_ms = start_ms + 1.0
            w["start_ms"] = start_ms
            w["end_ms"] = end_ms
            w["duration_ms"] = max(1.0, end_ms - start_ms)

        return windows

    # -------------------------------------------------------------------------
    # Clapperboard 导出数据构建
    # -------------------------------------------------------------------------

    def _build_clapperboard_pip_tracks(
        self,
        task_id: str,
        fps: int,
        clips: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """构建 Remotion PiP 分镜轨道。"""
        align = self._read_if_exists(self.fm.clapperboard_alignment_file(task_id))
        imgs = self._read_if_exists(self.fm.clapperboard_images_file(task_id))
        vids = self._read_if_exists(self.fm.clapperboard_videos_file(task_id))
        cb_cfg = self._read_if_exists(self.fm.clapperboard_config_file(task_id))
        pip_mode = str(cb_cfg.get("pip_mode", "pip"))
        image_only = bool(cb_cfg.get("image_only", True))
        img_by_scene = {str(v.get("scene_id")): v for v in imgs.get("items", [])}
        vid_by_scene = {str(v.get("scene_id")): v for v in vids.get("items", [])}
        timeline_segments = self._build_clip_timeline_segments(clips)
        if not timeline_segments:
            # 没有剪辑数据时返回空，调用方应自行 fallback
            return []
        windows = self._build_scene_display_windows(align.get("items", []) or [], timeline_segments)

        out: list[dict[str, Any]] = []
        for item in windows:
            scene_id = str(item.get("scene_id", ""))
            image = img_by_scene.get(scene_id)
            video = vid_by_scene.get(scene_id)

            start_ms = float(item.get("start_ms", 0.0) or 0.0)
            end_ms = float(item.get("end_ms", start_ms) or start_ms)
            window_duration_ms = max(1.0, end_ms - start_ms)

            image_src = str((image or {}).get("image_path", ""))
            if image_src:
                img_duration_ms = window_duration_ms
                if pip_mode == "image":
                    img_duration_ms = min(img_duration_ms, MAX_IMAGE_MODE_DURATION_MS)
                out.append(
                    {
                        "id": f"pip_{scene_id}_img",
                        "type": "image_pip",
                        "src": image_src,
                        "start_frame": int(round(start_ms * fps / 1000.0)),
                        "duration_frames": max(1, int(round(img_duration_ms * fps / 1000.0))),
                        "scene_id": scene_id,
                        "pip_mode": pip_mode,
                    }
                )

            if not image_only:
                video_path = str((video or {}).get("video_path", ""))
                if video_path and Path(video_path).exists():
                    actual_ms = float((video or {}).get("actual_duration_ms", 5000.0) or 5000.0)
                    vid_duration_ms = max(1.0, actual_ms)
                    out.append(
                        {
                            "id": f"pip_{scene_id}_vid",
                            "type": "video_pip",
                            "src": video_path,
                            "start_frame": int(round(start_ms * fps / 1000.0)),
                            "duration_frames": max(1, int(round(vid_duration_ms * fps / 1000.0))),
                            "scene_id": scene_id,
                            "pip_mode": pip_mode,
                        }
                    )

        out.sort(key=lambda x: (int(x.get("start_frame", 0) or 0), str(x.get("scene_id", ""))))
        return out

    def _build_clapperboard_reference_clips(
        self, task_id: str, clips: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        """返回用于剪映参考轨的图片素材列表（始终输出图片）。"""
        align = self._read_if_exists(self.fm.clapperboard_alignment_file(task_id))
        imgs = self._read_if_exists(self.fm.clapperboard_images_file(task_id))
        cb_cfg = self._read_if_exists(self.fm.clapperboard_config_file(task_id))
        pip_mode = str(cb_cfg.get("pip_mode", "pip"))
        img_by_scene = {str(v.get("scene_id")): v for v in imgs.get("items", [])}
        clipping_data = self._read_if_exists(self.fm.clipping_file(task_id))
        timeline_segments = self._build_clip_timeline_segments(
            clips if clips is not None else clipping_data.get("clips", [])
        )
        out: list[dict[str, Any]] = []

        if not timeline_segments:
            for item in align.get("items", []) or []:
                scene_id = str(item.get("scene_id", ""))
                image = img_by_scene.get(scene_id)
                media_path = str((image or {}).get("image_path", ""))
                if not media_path:
                    continue
                start_ms = float(item.get("start_time", 0.0) or 0.0)
                end_ms = float(item.get("end_time", start_ms) or start_ms)
                if end_ms < start_ms:
                    end_ms = start_ms
                duration_ms = max(200.0, end_ms - start_ms)
                if pip_mode == "image":
                    duration_ms = min(duration_ms, MAX_IMAGE_MODE_DURATION_MS)
                out.append(
                    {
                        "scene_id": scene_id,
                        "media_type": "image",
                        "media_path": media_path,
                        "start_ms": start_ms,
                        "end_ms": start_ms + duration_ms,
                        "duration_ms": duration_ms,
                    }
                )
            return out

        windows = self._build_scene_display_windows(align.get("items", []) or [], timeline_segments)
        for item in windows:
            scene_id = str(item.get("scene_id", ""))
            image = img_by_scene.get(scene_id)
            media_path = str((image or {}).get("image_path", ""))
            if not media_path:
                continue
            start_ms = float(item.get("start_ms", 0.0) or 0.0)
            end_ms = float(item.get("end_ms", start_ms) or start_ms)
            duration_ms = max(1.0, end_ms - start_ms)
            if pip_mode == "image":
                duration_ms = min(duration_ms, MAX_IMAGE_MODE_DURATION_MS)
            out.append(
                {
                    "scene_id": scene_id,
                    "scene_part": 1,
                    "media_type": "image",
                    "media_path": media_path,
                    "start_ms": start_ms,
                    "end_ms": start_ms + duration_ms,
                    "duration_ms": duration_ms,
                }
            )
        out.sort(key=lambda x: (float(x.get("start_ms", 0.0) or 0.0), str(x.get("scene_id", ""))))
        return out

    def _build_clapperboard_scene_video_clips(
        self, task_id: str, clips: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        """返回用于剪映视频覆盖轨的场景视频素材列表（image_only=false 时输出）。"""
        cb_cfg = self._read_if_exists(self.fm.clapperboard_config_file(task_id))
        if bool(cb_cfg.get("image_only", True)):
            return []
        align = self._read_if_exists(self.fm.clapperboard_alignment_file(task_id))
        vids = self._read_if_exists(self.fm.clapperboard_videos_file(task_id))
        vid_by_scene = {str(v.get("scene_id")): v for v in vids.get("items", [])}
        clipping_data = self._read_if_exists(self.fm.clipping_file(task_id))
        timeline_segments = self._build_clip_timeline_segments(
            clips if clips is not None else clipping_data.get("clips", [])
        )
        out: list[dict[str, Any]] = []

        def _append_video(scene_id: str, start_ms: float, video: dict | None) -> None:
            video_path = str((video or {}).get("video_path", ""))
            if not video_path or not Path(video_path).exists():
                return
            actual_ms = float((video or {}).get("actual_duration_ms", 5000.0) or 5000.0)
            duration_ms = max(200.0, actual_ms)
            out.append(
                {
                    "scene_id": scene_id,
                    "media_type": "video",
                    "media_path": video_path,
                    "start_ms": start_ms,
                    "end_ms": start_ms + duration_ms,
                    "duration_ms": duration_ms,
                }
            )

        if not timeline_segments:
            for item in align.get("items", []) or []:
                scene_id = str(item.get("scene_id", ""))
                start_ms = float(item.get("start_time", 0.0) or 0.0)
                _append_video(scene_id, start_ms, vid_by_scene.get(scene_id))
            return out

        windows = self._build_scene_display_windows(align.get("items", []) or [], timeline_segments)
        for item in windows:
            scene_id = str(item.get("scene_id", ""))
            start_ms = float(item.get("start_ms", 0.0) or 0.0)
            _append_video(scene_id, start_ms, vid_by_scene.get(scene_id))
        out.sort(key=lambda x: (float(x.get("start_ms", 0.0) or 0.0), str(x.get("scene_id", ""))))
        return out

"""
剪映草稿生成服务
基于 pyJianYingDraft 工具生成剪映草稿
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from app.config import DATA_DIR
from app.services.ffmpeg_service import _get_ffmpeg_paths, _get_ffmpeg_env

logger = logging.getLogger(__name__)

# Constants
DEFAULT_VIDEO_WIDTH = 1920
DEFAULT_VIDEO_HEIGHT = 1080
TIME_TOLERANCE_MS = 1.0

# 尝试导入 pyJianYingDraft
try:
    # 尝试从项目根目录导入
    repo_root = DATA_DIR.parent
    pyjianying_path = repo_root / "pyJianYingDraft"
    if str(pyjianying_path) not in sys.path:
        sys.path.insert(0, str(pyjianying_path))
    
    import pyJianYingDraft as draft
    from pyJianYingDraft import Platform
    PYJIANYING_AVAILABLE = True
    logger.info("[JianyingService] pyJianYingDraft loaded successfully")
except ImportError as e:
    PYJIANYING_AVAILABLE = False
    logger.warning(f"[JianyingService] pyJianYingDraft not available: {e}")


class JianyingService:
    """剪映草稿生成服务"""
    
    def __init__(self, config: dict | None = None):
        """初始化服务"""
        self.config = config or {}
        
        # 获取剪映平台设置，默认为 macOS
        platform_str = self.config.get("platform", "macos").lower()
        if PYJIANYING_AVAILABLE:
            if platform_str == "windows":
                self.platform = Platform.WINDOWS
            else:
                self.platform = Platform.MACOS
        else:
            self.platform = None
        
        # 剪映草稿文件夹路径（用于设置素材路径）
        self.jianying_draft_folder = self.config.get("draft_folder", "")
        
        logger.info(f"[JianyingService] Platform: {platform_str}, Available: {PYJIANYING_AVAILABLE}")
    
    def is_available(self) -> bool:
        """检查服务是否可用"""
        return PYJIANYING_AVAILABLE
    
    def generate_draft(
        self,
        task_id: str,
        clips: list[dict],
        subtitle_tracks: list[dict],
        chapters: list[dict],
        videos: list[dict],
        script: str = "",
        sub_chapters: list[dict] | None = None,
        reference_clips: list[dict] | None = None,
        scene_video_clips: list[dict] | None = None,
        cover_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        生成剪映草稿到剪映草稿目录
        
        Args:
            task_id: 任务ID
            clips: 剪辑片段列表
            subtitle_tracks: 字幕轨道列表
            chapters: 章节列表（大章节）
            videos: 原始视频列表
            script: 脚本/文案
            sub_chapters: 小章节列表（可选）
            
        Returns:
            包含草稿路径和状态的字典
        """
        if not PYJIANYING_AVAILABLE:
            return {
                "success": False,
                "error": "pyJianYingDraft not available. Please install it first.",
            }
        
        # 检查是否配置了剪映草稿目录
        if not self.jianying_draft_folder:
            return {
                "success": False,
                "error": "未配置剪映草稿目录，请在设置中配置剪映草稿路径",
            }
        
        try:
            task_dir = DATA_DIR / "tasks" / task_id
            
            # 草稿名称
            draft_name = f"{task_id}_jianying"
            
            logger.info(f"[JianyingService] Generating draft: {draft_name}")
            logger.debug(f"[JianyingService] Clips: {len(clips)}, Subtitles: {len(subtitle_tracks)}")
            logger.info(f"[JianyingService] Target draft folder: {self.jianying_draft_folder}")
            
            # 目标草稿目录（剪映草稿目录）
            draft_path = os.path.join(self.jianying_draft_folder, draft_name)
            
            # 如果已存在，先删除
            if os.path.exists(draft_path):
                logger.info(f"[JianyingService] Removing existing draft: {draft_path}")
                shutil.rmtree(draft_path)
            
            # 创建草稿目录
            os.makedirs(draft_path, exist_ok=True)
            materials_folder = os.path.join(draft_path, "materials")
            os.makedirs(materials_folder, exist_ok=True)
            
            # 创建草稿文件夹管理器
            draft_folder = draft.DraftFolder(self.jianying_draft_folder, platform=self.platform)
            
            # 创建草稿（16:9横屏，1920x1080 或根据原视频）
            # 获取第一个视频的分辨率
            width, height = DEFAULT_VIDEO_WIDTH, DEFAULT_VIDEO_HEIGHT
            if videos:
                first_video = videos[0]
                # 尝试从视频中获取分辨率
                video_path = task_dir / first_video.get("original_path", "")
                if video_path.exists():
                    width, height = self._get_video_resolution(video_path)
            
            script_obj = draft_folder.create_draft(
                draft_name,
                width=width,
                height=height,
                fps=30,
                allow_replace=True,
            )
            
            # create_draft 可能会重新创建草稿目录，需要确保 materials 文件夹存在
            if not os.path.exists(materials_folder):
                os.makedirs(materials_folder, exist_ok=True)
                logger.info(f"[JianyingService] Created materials folder: {materials_folder}")
            
            # 添加轨道
            # 主视频轨道（自带音频）
            script_obj.add_track(draft.TrackType.video, track_name="video", absolute_index=0)
            # 参考图片轨道（clapperboard 分镜图）
            script_obj.add_track(draft.TrackType.video, track_name="video_reference", absolute_index=1)
            # 参考视频覆盖轨道（clapperboard 分镜视频，覆盖在图片之上）
            script_obj.add_track(draft.TrackType.video, track_name="video_reference_scene_video", absolute_index=2)
            # 文本轨道（字幕）
            script_obj.add_track(draft.TrackType.text, track_name="subtitles", absolute_index=3)
            # 文本轨道（章节标题）
            script_obj.add_track(draft.TrackType.text, track_name="chapters", absolute_index=4)
            
            # 处理每个片段
            current_time_us = 0  # 当前时间轴位置（微秒）
            SEC = draft.SEC  # 1秒 = 1000000微秒

            # 独立封面首帧（默认30ms）插入到主轨道最前
            cover_payload = cover_info or {}
            cover_enabled = bool(cover_payload.get("enabled", False))
            cover_completed = str(cover_payload.get("status", "")).lower() == "completed"
            cover_path = str(cover_payload.get("cover_path", "") or "")
            if cover_enabled and cover_completed and cover_path:
                cover_file = Path(cover_path)
                if cover_file.exists() and cover_file.is_file():
                    try:
                        cover_suffix = cover_file.suffix.lower() or ".png"
                        cover_filename = f"cover_frame{cover_suffix}"
                        local_cover_path = os.path.join(materials_folder, cover_filename)
                        if not os.path.exists(local_cover_path):
                            shutil.copy2(cover_file, local_cover_path)

                        cover_material = draft.VideoMaterial(local_cover_path)
                        if self.jianying_draft_folder:
                            jianying_cover_path = os.path.join(
                                self.jianying_draft_folder, draft_name, "materials", cover_filename
                            )
                            cover_material.path = jianying_cover_path

                        try:
                            frame_ms = int(cover_payload.get("frame_ms", 30) or 30)
                        except (TypeError, ValueError):
                            frame_ms = 30
                        cover_duration_us = max(1000, frame_ms * 1000)

                        cover_segment = draft.VideoSegment(
                            cover_material,
                            draft.trange(0, cover_duration_us),
                        )
                        script_obj.add_segment(cover_segment, track_name="video")
                        current_time_us += cover_duration_us
                    except Exception as cover_exc:
                        logger.warning("[JianyingService] Failed to insert cover frame: %s", cover_exc)
            
            # 片段间隔（微秒）
            clip_gap_ms = float(self.config.get("clip_gap_ms", 0.0) or 0.0)
            clip_gap_us = int(max(0.0, clip_gap_ms) * 1000)
            
            # 记录每个章节对应的开始时间
            chapter_start_times: dict[int, int] = {}
            # 主视频素材缓存：同一个原视频仅复制一次到 materials。
            video_material_cache: dict[int, Any] = {}
            
            for idx, clip in enumerate(clips):
                clip_id = clip.get("id", f"clip_{idx}")
                video_index = int(clip.get("video_index", 0))
                chapter_index = int(clip.get("chapter_index", 0))
                time_range = clip.get("time_range", {})
                start_ms = float(time_range.get("start", 0))
                end_ms = float(time_range.get("end", 0))
                duration_ms = max(0.0, end_ms - start_ms)
                
                # 记录章节开始时间
                if chapter_index not in chapter_start_times:
                    chapter_start_times[chapter_index] = current_time_us
                
                # 获取对应的原视频
                src_video = next((v for v in videos if v["index"] == video_index), None)
                if not src_video:
                    logger.warning(f"[JianyingService] Video not found for index {video_index}")
                    continue
                
                video_path = task_dir / src_video["original_path"]
                if not video_path.exists():
                    logger.warning(f"[JianyingService] Video not found: {video_path}")
                    continue

                # 复用同源素材，避免为每个 clip 复制一份完全相同的文件。
                if video_index not in video_material_cache:
                    suffix = video_path.suffix.lower() or ".mp4"
                    video_filename = f"source_video_{video_index:03d}{suffix}"
                    local_video_path = os.path.join(materials_folder, video_filename)
                    if not os.path.exists(local_video_path):
                        shutil.copy2(video_path, local_video_path)

                    video_material = draft.VideoMaterial(local_video_path)
                    if self.jianying_draft_folder:
                        jianying_video_path = os.path.join(
                            self.jianying_draft_folder, draft_name, "materials", video_filename
                        )
                        video_material.path = jianying_video_path
                    video_material_cache[video_index] = video_material

                video_material = video_material_cache[video_index]
                
                # 剪映素材时长单位是微秒，按源素材剩余时长裁剪，避免越界。
                source_start_us = int(start_ms * 1000)
                requested_video_duration_us = int(duration_ms * 1000)
                available_video_duration_us = max(0, int(video_material.duration) - source_start_us)
                video_duration_us = min(requested_video_duration_us, available_video_duration_us)

                if video_duration_us <= 0:
                    logger.warning(
                        "[JianyingService] Skip clip %s: start=%s ms exceeds source duration=%s us",
                        clip_id,
                        start_ms,
                        video_material.duration,
                    )
                    continue

                effective_clip_end_ms = start_ms + (video_duration_us / 1000.0)
                
                video_segment = draft.VideoSegment(
                    video_material,
                    draft.trange(current_time_us, video_duration_us),
                    source_timerange=draft.trange(source_start_us, video_duration_us),
                )
                
                # 添加到视频轨道（视频自带音频，不分离音轨）
                script_obj.add_segment(video_segment, track_name="video")
                
                # 处理字幕
                subtitle_track = next(
                    (st for st in subtitle_tracks if st.get("clip_id") == clip_id),
                    None
                )
                
                if subtitle_track and subtitle_track.get("segments"):
                    self._add_subtitles(
                        script_obj,
                        subtitle_track["segments"],
                        current_time_us,
                        {
                            "start": start_ms,
                            "end": effective_clip_end_ms,
                        },
                        materials_folder,
                        draft_name,
                    )
                
                # 更新时间轴
                current_time_us += video_duration_us + clip_gap_us

            # 添加参考轨（clapperboard 分镜图片）
            if reference_clips:
                self._add_reference_video_track(
                    script_obj=script_obj,
                    reference_clips=reference_clips,
                    materials_folder=materials_folder,
                    draft_name=draft_name,
                    track_name="video_reference",
                )
            # 添加分镜视频覆盖轨（覆盖在图片之上）
            if scene_video_clips:
                self._add_reference_video_track(
                    script_obj=script_obj,
                    reference_clips=scene_video_clips,
                    materials_folder=materials_folder,
                    draft_name=draft_name,
                    track_name="video_reference_scene_video",
                )
            
            # 添加章节标题字幕
            self._add_chapter_titles(
                script_obj,
                chapters,
                sub_chapters or [],
                chapter_start_times,
                current_time_us,  # 总时长
                materials_folder,
                draft_name,
            )
            
            # 保存草稿
            script_obj.save()
            
            logger.info(f"[JianyingService] Draft generated at: {draft_path}")
            
            return {
                "success": True,
                "draft_path": draft_path,
                "draft_name": draft_name,
                "message": "剪映草稿生成成功",
            }
            
        except Exception as e:
            logger.exception(f"[JianyingService] Failed to generate draft: {e}")
            return {
                "success": False,
                "error": str(e),
            }

    def _add_reference_video_track(
        self,
        script_obj,
        reference_clips: list[dict],
        materials_folder: str,
        draft_name: str,
        track_name: str = "video_reference",
    ) -> None:
        """将 clapperboard 参考素材写入指定轨道（支持图片/视频）。"""
        if not reference_clips:
            return

        ordered_refs = sorted(
            reference_clips,
            key=lambda item: float(item.get("start_ms", 0.0) or 0.0),
        )

        # pyJianYingDraft 对同轨道时间重叠非常敏感，做微秒级去重叠保护。
        min_gap_us = 1000  # 1ms
        last_end_us = -1

        # 同一路径的参考素材仅复制一次，后续 segment 复用同一 material。
        reference_material_cache: dict[str, Any] = {}

        for idx, ref in enumerate(ordered_refs):
            path = ref.get("media_path", "") or ref.get("video_path", "")
            if not path:
                continue
            src = Path(path)
            if not src.exists():
                logger.warning("[JianyingService] Reference media missing: %s", path)
                continue

            start_ms = float(ref.get("start_ms", 0.0) or 0.0)
            end_ms = float(ref.get("end_ms", start_ms) or start_ms)
            if end_ms < start_ms:
                end_ms = start_ms
            duration_ms = float(ref.get("duration_ms", max(200.0, end_ms - start_ms)) or max(200.0, end_ms - start_ms))
            if duration_ms <= 0:
                continue

            cache_key = str(src.resolve())
            if cache_key not in reference_material_cache:
                ext = src.suffix.lower() or ".png"
                dst_name = f"ref_shared_{len(reference_material_cache):03d}{ext}"
                dst_path = os.path.join(materials_folder, dst_name)
                if not os.path.exists(dst_path):
                    shutil.copy2(src, dst_path)

                video_material = draft.VideoMaterial(dst_path)
                if self.jianying_draft_folder:
                    jianying_video_path = os.path.join(
                        self.jianying_draft_folder, draft_name, "materials", dst_name
                    )
                    video_material.path = jianying_video_path
                reference_material_cache[cache_key] = video_material

            video_material = reference_material_cache[cache_key]

            timeline_start_us = int(start_ms * 1000)
            timeline_duration_us = int(duration_ms * 1000)

            # 防止由于浮点取整或窗口拼接造成的轻微重叠。
            if timeline_start_us <= last_end_us:
                shifted_start_us = last_end_us + min_gap_us
                shrink = shifted_start_us - timeline_start_us
                timeline_start_us = shifted_start_us
                timeline_duration_us -= shrink

            if timeline_duration_us <= min_gap_us:
                logger.debug(
                    "[JianyingService] Skip overlapped reference clip: scene=%s start_us=%d duration_us=%d",
                    ref.get("scene_id", ""),
                    timeline_start_us,
                    timeline_duration_us,
                )
                continue

            source_duration_us = int(video_material.duration)
            source_use_us = min(source_duration_us, timeline_duration_us)
            if source_use_us <= 0:
                continue

            video_segment = draft.VideoSegment(
                video_material,
                draft.trange(timeline_start_us, timeline_duration_us),
                source_timerange=draft.trange(0, source_use_us),
                volume=0.0 if track_name == "video_reference_scene_video" else 1.0,
            )
            script_obj.add_segment(video_segment, track_name=track_name)
            last_end_us = timeline_start_us + timeline_duration_us
    
    def _add_subtitles(
        self,
        script_obj,
        segments: list[dict],
        clip_start_time_us: int,
        clip_time_range: dict,
        materials_folder: str,
        draft_name: str,
    ):
        """添加字幕到草稿"""
        SEC = draft.SEC
        clip_start_ms = float(clip_time_range.get("start", 0))
        clip_end_ms = float(clip_time_range.get("end", 0))
        clip_duration_ms = clip_end_ms - clip_start_ms
        
        logger.info(f"[_add_subtitles] clip_start_time_us={clip_start_time_us}, clip_time_range=[{clip_start_ms}, {clip_end_ms}]")
        
        # 容差值（毫秒）- 用于处理浮点数精度问题
        tolerance = TIME_TOLERANCE_MS
        
        # 过滤和排序字幕
        valid_segments = []
        for seg in segments:
            text = seg.get("text", "").strip()
            if not text:
                continue
            
            seg_start_ms = float(seg.get("start_time", 0))
            seg_end_ms = float(seg.get("end_time", 0))
            
            # 只保留在片段时间范围内的字幕（使用容差值处理浮点数精度问题）
            if seg_start_ms < clip_start_ms - tolerance or seg_end_ms > clip_end_ms + tolerance:
                logger.debug(f"  Skip seg: start={seg_start_ms}, end={seg_end_ms}, text={text[:20]}...")
                continue
            
            # 限制字幕时间在片段范围内
            seg_start_ms = max(seg_start_ms, clip_start_ms)
            seg_end_ms = min(seg_end_ms, clip_end_ms)
            
            valid_segments.append({
                "text": text,
                "start_ms": seg_start_ms,
                "end_ms": seg_end_ms,
            })
        
        # 按开始时间排序
        valid_segments.sort(key=lambda x: x["start_ms"])

        # 合并重叠字幕，但禁止跨文本拼接成长句。
        merged_segments = self._merge_subtitle_segments(valid_segments)
        
        # 添加字幕到轨道
        for i, seg in enumerate(merged_segments):
            relative_start_ms = seg["start_ms"] - clip_start_ms
            start_us = clip_start_time_us + int(relative_start_ms * 1000)
            duration_ms = seg["end_ms"] - seg["start_ms"]
            duration_us = int(duration_ms * 1000)
            
            if duration_us <= 0:
                continue
            
            max_duration_us = int(clip_duration_ms * 1000)
            if start_us + duration_us > clip_start_time_us + max_duration_us:
                duration_us = int(clip_start_time_us + max_duration_us - start_us)
            
            if duration_us <= 0:
                continue
            
            logger.debug(f"  Add subtitle {i}: start_us={start_us}, duration_us={duration_us}, text={seg['text'][:30]}...")
            
            try:
                text_segment = draft.TextSegment(
                    seg["text"],
                    draft.trange(int(start_us), int(duration_us)),
                    font=draft.FontType.文轩体,
                    style=draft.TextStyle(
                        size=15.0,
                        color=(1.0, 1.0, 1.0),
                        alpha=1.0,
                        auto_wrapping=True,
                        align=1,
                    ),
                    background=draft.TextBackground(
                        color="#000000",
                        alpha=0.8,
                        style=1,
                        round_radius=0.1,
                        height=0.14,
                        width=0.14,
                    ),
                    clip_settings=draft.ClipSettings(transform_x=0.0, transform_y=-0.7),
                )
                
                script_obj.add_segment(text_segment, track_name="subtitles")
            except Exception as e:
                logger.warning(f"[JianyingService] Failed to add subtitle segment: {e}")

    def _merge_subtitle_segments(self, segments: list[dict[str, float | str]]) -> list[dict[str, float | str]]:
        """Merge overlap safely without concatenating unrelated subtitle texts."""
        if not segments:
            return []

        ordered = sorted(segments, key=lambda x: float(x.get("start_ms", 0.0) or 0.0))
        merged: list[dict[str, float | str]] = []

        for raw in ordered:
            seg = {
                "text": str(raw.get("text", "")),
                "start_ms": float(raw.get("start_ms", 0.0) or 0.0),
                "end_ms": float(raw.get("end_ms", 0.0) or 0.0),
            }
            if seg["end_ms"] <= seg["start_ms"]:
                continue

            if not merged:
                merged.append(seg)
                continue

            last = merged[-1]
            last_end = float(last["end_ms"])
            cur_start = float(seg["start_ms"])
            cur_end = float(seg["end_ms"])

            if cur_start < last_end:
                # Same text overlap can be safely extended.
                if str(seg["text"]) == str(last.get("text", "")):
                    last["end_ms"] = max(last_end, cur_end)
                    continue

                # Keep both segments by trimming the later one to start at last_end.
                adjusted_start = last_end
                if cur_end <= adjusted_start:
                    logger.debug(
                        "[JianyingService] Drop fully overlapped subtitle: text=%s start=%s end=%s",
                        seg["text"],
                        cur_start,
                        cur_end,
                    )
                    continue

                seg["start_ms"] = adjusted_start
                merged.append(seg)
                continue

            merged.append(seg)

        return merged
    
    def _add_chapter_titles(
        self,
        script_obj,
        chapters: list[dict],
        sub_chapters: list[dict],
        chapter_start_times: dict[int, int],
        total_duration_us: int,
        materials_folder: str,
        draft_name: str,
    ):
        """添加章节标题字幕到草稿"""
        SEC = draft.SEC
        
        logger.info(f"[_add_chapter_titles] chapters={len(chapters)}, sub_chapters={len(sub_chapters)}")
        
        # 尝试导入动画类型
        try:
            from pyJianYingDraft.metadata import TextIntro, TextOutro
            HAS_ANIMATION = True
        except ImportError:
            HAS_ANIMATION = False
            logger.warning("[JianyingService] Text animation not available")
        
        for i, chapter in enumerate(chapters):
            title = chapter.get("title", f"章节 {i+1}")
            subtitle = chapter.get("subtitle", "")
            has_sub_chapters = chapter.get("has_sub_chapters", False)
            
            # 获取章节开始时间
            start_time_us = chapter_start_times.get(i, 0)
            
            # 大章节显示2秒
            duration_us = int(2 * SEC)
            
            # 只使用标题，不使用副标题（避免换行问题）
            display_text = title
            
            logger.debug(f"  Add main chapter {i}: start={start_time_us/SEC}s, text={display_text[:30]}...")
            
            try:
                # 大章节样式 - 中间1/3区域，调整后的字体和背景
                chapter_segment = draft.TextSegment(
                    display_text,
                    draft.trange(int(start_time_us), int(duration_us)),
                    font=draft.FontType.文轩体,
                    style=draft.TextStyle(
                        size=12.0,  # 减小字体，避免超出屏幕
                        bold=True,
                        color=(1.0, 1.0, 1.0),
                        alpha=1.0,
                        auto_wrapping=True,
                        align=1,  # 居中
                        max_line_width=0.75,  # 限制最大行宽
                    ),
                    background=draft.TextBackground(
                        color="#000000",
                        alpha=0.70,  # 大章节背景
                        style=1,
                        round_radius=0.12,
                        height=0.30,  # 大章节占约1/3
                        width=0.80,  # 限制宽度避免超出
                        vertical_offset=0.5,  # 中间位置
                    ),
                    clip_settings=draft.ClipSettings(transform_x=0.0, transform_y=0.0),
                )
                
                # 添加淡入淡出动画
                if HAS_ANIMATION:
                    try:
                        # 淡入动画 - 0.3秒
                        chapter_segment.add_animation(TextIntro.渐显, tim("0.3s"))
                        # 淡出动画 - 0.3秒
                        chapter_segment.add_animation(TextOutro.渐隐, tim("0.3s"))
                    except Exception as anim_err:
                        logger.debug(f"[JianyingService] Animation add failed: {anim_err}")
                
                script_obj.add_segment(chapter_segment, track_name="chapters")
                
                # 如果有副标题，单独添加为第二个字幕片段（可选）
                if subtitle and len(subtitle) < 30:  # 只处理较短的副标题
                    subtitle_start_us = start_time_us + int(0.3 * SEC)  # 稍微延迟
                    subtitle_duration_us = int(1.5 * SEC)
                    
                    subtitle_segment = draft.TextSegment(
                        subtitle,
                        draft.trange(int(subtitle_start_us), int(subtitle_duration_us)),
                        font=draft.FontType.文轩体,
                        style=draft.TextStyle(
                            size=8.0,  # 副标题更小
                            bold=False,
                            color=(0.9, 0.9, 0.9),
                            alpha=1.0,
                            auto_wrapping=True,
                            align=1,
                            max_line_width=0.75,
                        ),
                        background=draft.TextBackground(
                            color="#000000",
                            alpha=0.0,  # 无背景
                            style=1,
                            round_radius=0.0,
                            height=0.10,
                            width=0.80,
                            vertical_offset=0.5,
                        ),
                        clip_settings=draft.ClipSettings(transform_x=0.0, transform_y=0.35),  # 放在标题下方
                    )
                    
                    if HAS_ANIMATION:
                        try:
                            subtitle_segment.add_animation(TextIntro.渐显, tim("0.3s"))
                            subtitle_segment.add_animation(TextOutro.渐隐, tim("0.3s"))
                        except Exception:
                            pass
                    
                    script_obj.add_segment(subtitle_segment, track_name="chapters")
                    
            except Exception as e:
                logger.warning(f"[JianyingService] Failed to add main chapter title: {e}")
            
            # 处理小章节
            if has_sub_chapters and sub_chapters:
                sub_chapter_indices = chapter.get("sub_chapter_indices", [])
                for sub_idx in sub_chapter_indices:
                    sub_chapter = next((sc for sc in sub_chapters if sc.get("index") == sub_idx), None)
                    if not sub_chapter:
                        continue
                    
                    sub_title = sub_chapter.get("title", "")
                    display_style = sub_chapter.get("display_style", "numbered")
                    
                    # 简化标题（去掉序号前缀）
                    if display_style == "numbered" and "." in sub_title:
                        parts = sub_title.split(".", 1)
                        if parts[0].strip().isdigit():
                            sub_title = parts[1].strip()
                    
                    # 估算小章节的开始时间
                    sub_start_time_us = start_time_us + int((sub_idx + 1) * 3 * SEC)
                    
                    # 确保不超过视频总时长
                    if sub_start_time_us >= total_duration_us:
                        continue
                    
                    # 小章节显示1.5秒
                    sub_duration_us = int(1.5 * SEC)
                    if sub_start_time_us + sub_duration_us > total_duration_us:
                        sub_duration_us = total_duration_us - sub_start_time_us
                    
                    if sub_duration_us <= 0:
                        continue
                    
                    logger.debug(f"  Add sub chapter {sub_idx}: start={sub_start_time_us/SEC}s, text={sub_title[:30]}...")
                    
                    try:
                        # 小章节样式 - 1/5区域，调整后的字体
                        sub_chapter_segment = draft.TextSegment(
                            sub_title,
                            draft.trange(int(sub_start_time_us), int(sub_duration_us)),
                            font=draft.FontType.文轩体,
                            style=draft.TextStyle(
                                size=10.0,  # 减小字体
                                bold=True,
                                color=(1.0, 1.0, 1.0),
                                alpha=1.0,
                                auto_wrapping=True,
                                align=1,
                                max_line_width=0.70,
                            ),
                            background=draft.TextBackground(
                                color="#000000",
                                alpha=0.55,  # 小章节背景较浅
                                style=1,
                                round_radius=0.10,
                                height=0.18,  # 约1/5
                                width=0.70,
                                vertical_offset=0.5,
                            ),
                            clip_settings=draft.ClipSettings(transform_x=0.0, transform_y=0.0),
                        )
                        
                        # 添加淡入淡出动画
                        if HAS_ANIMATION:
                            try:
                                sub_chapter_segment.add_animation(TextIntro.渐显, tim("0.25s"))
                                sub_chapter_segment.add_animation(TextOutro.渐隐, tim("0.25s"))
                            except Exception:
                                pass
                        
                        script_obj.add_segment(sub_chapter_segment, track_name="chapters")
                    except Exception as e:
                        logger.warning(f"[JianyingService] Failed to add sub chapter title: {e}")
    
    def _get_video_resolution(self, video_path: Path) -> tuple[int, int]:
        """获取视频分辨率"""
        try:
            _, ffprobe_path, _ = _get_ffmpeg_paths()
            
            import subprocess
            cmd = [
                ffprobe_path,
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "json",
                str(video_path),
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True, env=_get_ffmpeg_env())
            if result.returncode == 0:
                data = json.loads(result.stdout)
                streams = data.get("streams", [])
                if streams:
                    width = int(streams[0].get("width", 1920))
                    height = int(streams[0].get("height", 1080))
                    return width, height
        except Exception as e:
            logger.error(f"[JianyingService] Failed to get video resolution: {e}")
        
        return DEFAULT_VIDEO_WIDTH, DEFAULT_VIDEO_HEIGHT


# 辅助函数
def tim(time_str: str) -> int:
    """将时间字符串转换为微秒"""
    if isinstance(time_str, (int, float)):
        return int(time_str)
    
    time_str = str(time_str).strip()
    
    if time_str.endswith("ms"):
        return int(float(time_str[:-2]) * 1000)
    elif time_str.endswith("s"):
        return int(float(time_str[:-1]) * 1000000)
    elif time_str.endswith("m"):
        return int(float(time_str[:-1]) * 60 * 1000000)
    else:
        # 默认认为是秒
        return int(float(time_str) * 1000000)

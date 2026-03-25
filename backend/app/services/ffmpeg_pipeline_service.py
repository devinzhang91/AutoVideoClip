"""
FFmpeg 视频处理管道服务
直接使用 FFmpeg 拼接视频、烧录字幕，输出 MP4
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.config import DATA_DIR
from app.services.ffmpeg_service import _get_ffmpeg_paths, _get_ffmpeg_env

logger = logging.getLogger(__name__)


class FFmpegPipelineService:
    """FFmpeg 视频处理管道服务"""
    
    def __init__(self, config: dict | None = None):
        """初始化服务"""
        self.config = config or {}
        self.ffmpeg_path, self.ffprobe_path, _ = _get_ffmpeg_paths()
        logger.info(f"[FFmpegPipelineService] ffmpeg={self.ffmpeg_path}")
    
    def generate_video(
        self,
        task_id: str,
        clips: list[dict],
        subtitle_tracks: list[dict],
        videos: list[dict],
        chapters: list[dict] | None = None,
        sub_chapters: list[dict] | None = None,
        script: str = "",
    ) -> dict[str, Any]:
        """
        使用 FFmpeg 直接生成视频
        
        Args:
            task_id: 任务ID
            clips: 剪辑片段列表
            subtitle_tracks: 字幕轨道列表
            videos: 原始视频列表
            chapters: 章节列表（大章节，可选）
            sub_chapters: 小章节列表（可选）
            script: 脚本/文案
            
        Returns:
            包含视频路径和状态的字典
        """
        try:
            task_dir = DATA_DIR / "tasks" / task_id
            output_dir = task_dir / "ffmpeg_output"
            output_dir.mkdir(parents=True, exist_ok=True)
            
            logger.info(f"[FFmpegPipelineService] Generating video for task: {task_id}")
            logger.debug(f"[FFmpegPipelineService] Clips: {len(clips)}, Subtitles: {len(subtitle_tracks)}")
            
            # 第一步：提取并裁剪每个片段
            segment_files = []
            logger.info(f"[FFmpegPipelineService] Processing {len(clips)} clips")
            
            # 记录每个章节对应的片段索引
            chapter_clip_mapping: dict[int, int] = {}
            for idx, clip in enumerate(clips):
                chapter_index = clip.get("chapter_index", 0)
                if chapter_index not in chapter_clip_mapping:
                    chapter_clip_mapping[chapter_index] = idx
            
            for idx, clip in enumerate(clips):
                clip_id = clip.get("id", f"clip_{idx}")
                video_index = int(clip.get("video_index", 0))
                chapter_index = clip.get("chapter_index", 0)
                time_range = clip.get("time_range", {})
                start_ms = float(time_range.get("start", 0))
                end_ms = float(time_range.get("end", 0))
                
                logger.info(f"[FFmpegPipelineService] Processing clip {idx+1}/{len(clips)}: {clip_id}")
                
                # 获取对应的原视频
                src_video = next((v for v in videos if v["index"] == video_index), None)
                if not src_video:
                    logger.warning(f"[FFmpegPipelineService] Video not found for index {video_index}")
                    continue
                
                video_path = task_dir / src_video["original_path"]
                if not video_path.exists():
                    logger.warning(f"[FFmpegPipelineService] Video file not found: {video_path}")
                    continue
                
                # 裁剪视频片段（包含字幕）
                output_segment = output_dir / f"segment_{idx:03d}.mp4"
                
                # 获取对应的字幕轨道
                subtitle_track = next(
                    (st for st in subtitle_tracks if st.get("clip_id") == clip_id),
                    None
                )
                
                # 检查是否是这个章节的第一个片段（用于添加章节标题）
                is_chapter_start = chapter_clip_mapping.get(chapter_index) == idx
                chapter_info = None
                sub_chapter_infos = []
                
                if is_chapter_start and chapters:
                    chapter_info = next((c for c in chapters if c.get("index") == chapter_index or c.get("chapter_index") == chapter_index), None)
                    
                    # 获取该章节的小章节
                    if chapter_info and chapter_info.get("has_sub_chapters") and sub_chapters:
                        sub_chapter_indices = chapter_info.get("sub_chapter_indices", [])
                        for sub_idx in sub_chapter_indices:
                            sub_ch = next((sc for sc in sub_chapters if sc.get("index") == sub_idx), None)
                            if sub_ch:
                                sub_chapter_infos.append(sub_ch)
                
                success = self._clip_segment_with_subtitles(
                    video_path,
                    start_ms,
                    end_ms,
                    output_segment,
                    clip_id,
                    subtitle_track.get("segments") if subtitle_track else [],
                    chapter_info,
                    sub_chapter_infos,
                )
                
                if success and output_segment.exists():
                    segment_files.append(str(output_segment))
                    logger.info(f"[FFmpegPipelineService] Segment {idx+1} created: {output_segment}")
                else:
                    logger.error(f"[FFmpegPipelineService] Segment {idx+1} failed")
            
            logger.info(f"[FFmpegPipelineService] Successfully created {len(segment_files)} segments")
            
            if not segment_files:
                return {
                    "success": False,
                    "error": "No segments were successfully processed",
                }
            
            # 第二步：合并所有片段
            final_output = output_dir / "final_video.mp4"
            success = self._concatenate_segments(segment_files, final_output)
            
            if not success:
                return {
                    "success": False,
                    "error": "Failed to concatenate segments",
                }
            
            logger.info(f"[FFmpegPipelineService] Video generated: {final_output}")
            
            return {
                "success": True,
                "video_path": str(final_output),
                "video_url": f"/api/tasks/{task_id}/export/ffmpeg/video",
                "message": "视频生成成功",
            }
            
        except Exception as e:
            logger.exception(f"[FFmpegPipelineService] Failed to generate video: {e}")
            return {
                "success": False,
                "error": str(e),
            }
    
    def _clip_segment_with_subtitles(
        self,
        video_path: Path,
        start_ms: float,
        end_ms: float,
        output_path: Path,
        clip_id: str,
        segments: list[dict],
        chapter_info: dict | None = None,
        sub_chapter_infos: list[dict] | None = None,
    ) -> bool:
        """
        裁剪视频片段并烧录字幕（包含章节标题）
        """
        try:
            start_sec = start_ms / 1000.0
            duration = (end_ms - start_ms) / 1000.0
            
            # 生成 ASS 字幕文件
            ass_path = output_path.with_suffix(".ass")
            self._generate_ass_subtitle_with_chapters(
                segments,
                ass_path,
                start_ms,
                end_ms,
                chapter_info,
                sub_chapter_infos,
            )
            
            # 使用 FFmpeg 烧录字幕
            cmd = [
                self.ffmpeg_path,
                "-y",
                "-ss", str(start_sec),
                "-t", str(duration),
                "-i", str(video_path),
                "-vf", f"ass={ass_path}",
                "-c:v", "libx264",
                "-preset", "medium",
                "-crf", "23",
                "-c:a", "aac",
                "-b:a", "128k",
                str(output_path),
            ]
            
            logger.info(f"[FFmpegPipelineService] Running FFmpeg: {' '.join(cmd[:10])}...")
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=_get_ffmpeg_env())
            
            if result.returncode != 0:
                logger.error(f"[FFmpegPipelineService] Clip failed for {clip_id}: {result.stderr[:500]}")
                return False
            
            logger.debug(f"[FFmpegPipelineService] Clip succeeded: {output_path}")
            return True
            
        except Exception as e:
            logger.error(f"[FFmpegPipelineService] Failed to clip segment: {e}")
            return False
    
    def _generate_ass_subtitle_with_chapters(
        self,
        segments: list[dict],
        ass_path: Path,
        clip_start_ms: float,
        clip_end_ms: float,
        chapter_info: dict | None = None,
        sub_chapter_infos: list[dict] | None = None,
    ):
        """生成 ASS 字幕文件（包含普通字幕和章节标题）"""
        try:
            clip_duration_ms = clip_end_ms - clip_start_ms
            
            # ASS 文件头 - 使用更小的字体
            # 大章节：64px字体，小章节：48px字体，普通字幕：54px字体
            ass_header = """[Script Info]
Title: Auto-generated subtitles with chapters
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans SC,54,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,2.5,1,2,100,100,90,1
Style: MainChapter,Noto Sans SC,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,3,0,0.5,8,150,150,380,1
Style: SubChapter,Noto Sans SC,48,&H00FFFFFF,&H000000FF,&H00000000,&H60000000,1,0,0,0,100,100,0,0,3,0,0.3,8,150,150,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
            events = []
            
            # 添加大章节标题（如果有）
            if chapter_info:
                chapter_title = chapter_info.get("title", "")
                
                if chapter_title:
                    # 转义ASS特殊字符（但不要处理\n，因为我们不使用换行）
                    display_text = self._escape_ass_text(chapter_title)
                    
                    # 大章节显示2秒，使用淡入淡出效果 \fad(300,300) 表示淡入300ms，淡出300ms
                    chapter_duration_ms = min(2000, int(clip_duration_ms * 0.3))
                    start_time = self._ms_to_ass_time(0)
                    end_time = self._ms_to_ass_time(chapter_duration_ms)
                    
                    # 添加淡入淡出效果 \fad(300,300)
                    styled_text = f"{{\\fad(300,300)\\fs64\\b1\\shad0.5\\bord0\\c&HFFFFFF&\\3c&H000000&}}{display_text}"
                    events.append(f"Dialogue: 0,{start_time},{end_time},MainChapter,,0,0,0,,{styled_text}")
                    
                    logger.debug(f"[FFmpegPipelineService] Added main chapter: {chapter_title}")
            
            # 添加小章节标题（如果有）
            if sub_chapter_infos:
                current_time_ms = 2500  # 小章节开始时间（大章节之后）
                
                for sub_ch in sub_chapter_infos:
                    sub_title = sub_ch.get("title", "")
                    if not sub_title:
                        continue
                    
                    # 简化标题（去掉序号前缀）
                    if "." in sub_title:
                        parts = sub_title.split(".", 1)
                        if parts[0].strip().isdigit():
                            sub_title = parts[1].strip()
                    
                    # 转义ASS特殊字符
                    sub_title = self._escape_ass_text(sub_title)
                    
                    # 小章节显示1.5秒
                    sub_duration_ms = 1500
                    
                    # 确保不超出片段时长
                    if current_time_ms + sub_duration_ms > clip_duration_ms:
                        break
                    
                    start_time = self._ms_to_ass_time(current_time_ms)
                    end_time = self._ms_to_ass_time(current_time_ms + sub_duration_ms)
                    
                    # 小章节样式 - 使用淡入淡出
                    styled_text = f"{{\\fad(250,250)\\fs48\\b1\\shad0.3\\bord0\\c&HFFFFFF&\\3c&H000000&}}{sub_title}"
                    events.append(f"Dialogue: 0,{start_time},{end_time},SubChapter,,0,0,0,,{styled_text}")
                    
                    current_time_ms += sub_duration_ms + 1000  # 间隔1秒
            
            # 添加普通字幕
            for seg in segments:
                text = seg.get("text", "").strip()
                if not text:
                    continue
                
                start_ms = float(seg.get("start_time", 0))
                end_ms = float(seg.get("end_time", 0))
                
                # 转换为相对于片段的时间
                relative_start = start_ms - clip_start_ms
                relative_end = end_ms - clip_start_ms
                
                if relative_start < 0:
                    relative_start = 0
                
                start_time = self._ms_to_ass_time(int(relative_start))
                end_time = self._ms_to_ass_time(int(relative_end))
                
                # 转义 ASS 特殊字符
                text = self._escape_ass_text(text)
                
                events.append(f"Dialogue: 0,{start_time},{end_time},Default,,0,0,0,,{text}")
            
            ass_content = ass_header + "\n".join(events)
            ass_path.write_text(ass_content, encoding="utf-8")
            
        except Exception as e:
            logger.error(f"[FFmpegPipelineService] Failed to generate ASS: {e}")
    
    def _escape_ass_text(self, text: str) -> str:
        """转义 ASS 特殊字符"""
        # ASS特殊字符：{ } 需要转义为 \{ \}
        # 注意：\n 是真正的换行，不应该被转义
        # 首先替换 \ 为 \\
        text = text.replace("\\", "\\\\")
        # 然后替换 { 为 \{
        text = text.replace("{", "\\{")
        # 然后替换 } 为 \}
        text = text.replace("}", "\\}")
        return text
    
    def _ms_to_ass_time(self, ms: int) -> str:
        """将毫秒转换为 ASS 时间格式 H:MM:SS.cc"""
        hours = ms // 3600000
        ms %= 3600000
        minutes = ms // 60000
        ms %= 60000
        seconds = ms // 1000
        centiseconds = (ms % 1000) // 10
        return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"
    
    def _concatenate_segments(self, segment_files: list[str], output_path: Path) -> bool:
        """合并多个视频片段"""
        try:
            # 创建 concat 文件列表
            with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
                for segment in segment_files:
                    f.write(f"file '{os.path.abspath(segment)}'\n")
                concat_file = f.name
            
            try:
                logger.info(f"[FFmpegPipelineService] Concatenating {len(segment_files)} segments")
                cmd = [
                    self.ffmpeg_path,
                    "-y",
                    "-f", "concat",
                    "-safe", "0",
                    "-i", concat_file,
                    "-c:v", "libx264",
                    "-preset", "medium",
                    "-crf", "23",
                    "-c:a", "aac",
                    "-b:a", "128k",
                    str(output_path),
                ]
                
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=_get_ffmpeg_env())
                
                if result.returncode != 0:
                    logger.error(f"[FFmpegPipelineService] Concat failed: {result.stderr[:500]}")
                    return False
                
                logger.info(f"[FFmpegPipelineService] Concat succeeded: {output_path}")
                return True
            finally:
                try:
                    os.unlink(concat_file)
                except:
                    pass
        except Exception as e:
            logger.error(f"[FFmpegPipelineService] Failed to concatenate: {e}")
            return False

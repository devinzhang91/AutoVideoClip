"""Remotion 项目生成服务

根据 remotion_input.json 自动生成完整的 Remotion 工程项目
使用共享依赖模式，所有项目共用 remotion/ 目录下的依赖
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

# 共享依赖路径
REPO_ROOT = DATA_DIR.parent
SHARED_REMOTION_DIR = REPO_ROOT / "remotion"
SHARED_NODE_MODULES = SHARED_REMOTION_DIR / "node_modules"
SHARED_TEMPLATES = SHARED_REMOTION_DIR / "templates"


class RemotionGeneratorService:
    """生成 Remotion 工程项目的核心服务（共享依赖模式）"""

    def __init__(self) -> None:
        self._ensure_shared_deps()

    def _ensure_shared_deps(self) -> None:
        """确保共享依赖已安装"""
        if not SHARED_NODE_MODULES.exists():
            logger.warning("[RemotionGen] 共享依赖未安装，请先运行: cd remotion && npm install")

    def project_dir(self, task_id: str) -> Path:
        """获取指定任务的 remotion 项目目录（放在 task 目录下）"""
        return DATA_DIR / "tasks" / task_id / "remotion_project"

    def generate_project(self, task_id: str, remotion_input: dict[str, Any]) -> Path:
        """生成完整的 Remotion 项目
        
        Args:
            task_id: 任务 ID
            remotion_input: remotion 输入配置
            
        Returns:
            生成的项目目录路径
        """
        project_dir = self.project_dir(task_id)
        
        composition = remotion_input.get("composition", {})
        tracks = remotion_input.get("tracks", {})
        logger.info("[RemotionGen] Generating: task=%s tracks=%d subtitles=%d",
            task_id, len(tracks.get("video", [])), len(tracks.get("subtitles", [])))
        
        # 清理旧项目（如果存在）
        if project_dir.exists():
            logger.debug("[RemotionGen] Cleaning up existing project...")
            shutil.rmtree(project_dir)
        project_dir.mkdir(parents=True, exist_ok=True)
        
        # 1. 生成 package.json
        self._write_package_json(project_dir)
        
        # 2. 生成 remotion.config.ts
        self._write_remotion_config(project_dir, remotion_input)
        
        # 3. 生成 tsconfig.json
        self._write_tsconfig(project_dir)
        
        # 4. 生成 src 目录结构
        src_dir = project_dir / "src"
        src_dir.mkdir(exist_ok=True)
        
        # 生成 Root.tsx
        self._write_root_component(src_dir, remotion_input)
        
        # 生成 VideoComposition.tsx
        self._write_video_composition(src_dir, remotion_input)
        
        # 生成 index.ts
        self._write_index_ts(src_dir)
        
        # 5. 创建 public 目录（用于静态资源）
        public_dir = project_dir / "public"
        public_dir.mkdir(exist_ok=True)
        
        # 6. 复制视频片段到 public 目录
        self._setup_video_assets(project_dir, remotion_input)
        
        # 7. 创建共享 node_modules 符号链接（节省磁盘空间）
        self._link_shared_node_modules(project_dir)
        
        # 8. 保存 remotion_input.json 到项目目录供参考
        (project_dir / "remotion_input.json").write_text(
            json.dumps(remotion_input, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        
        logger.info("[RemotionGen] Generated: %s", project_dir)
        
        return project_dir

    def _write_package_json(self, project_dir: Path) -> None:
        """生成 package.json"""
        package_json = {
            "name": "ai-video-editor-remotion",
            "version": "1.0.0",
            "private": True,
            "scripts": {
                "dev": "remotion studio",
                "build": "remotion render VideoComposition out/video.mp4",
                "preview": "remotion preview VideoComposition",
                "upgrade": "remotion upgrade"
            },
            "dependencies": {
                "remotion": "^4.0.280",
                "@remotion/player": "^4.0.280",
                "@remotion/cli": "^4.0.280",
                "react": "^18.0.0",
                "react-dom": "^18.0.0"
            },
            "devDependencies": {
                "@types/react": "^18.0.0",
                "@types/web": "^0.0.143",
                "typescript": "^5.4.0"
            }
        }
        (project_dir / "package.json").write_text(
            json.dumps(package_json, indent=2),
            encoding="utf-8"
        )

    def _write_remotion_config(self, project_dir: Path, remotion_input: dict[str, Any]) -> None:
        """生成 remotion.config.ts"""
        public_dir = str(project_dir / "public")
        config_content = f'''import {{Config}} from '@remotion/cli/config';
import path from 'path';

export const config: Config = {{
  // 视频设置
  setBrowserExecutable: null,
  setPort: 3001,
  
  // 渲染设置
  setConcurrency: 4,
  setImageFormat: 'jpeg',
  setQuality: 80,
  setOverwriteOutput: true,
  
  // 预览设置
  setMaxTimelineTracks: 20,
  
  // Public 目录设置
  setPublicDir: path.join(__dirname, 'public'),
}};

export default config;
'''
        (project_dir / "remotion.config.ts").write_text(config_content, encoding="utf-8")

    def _write_tsconfig(self, project_dir: Path) -> None:
        """生成 tsconfig.json"""
        tsconfig = {
            "compilerOptions": {
                "target": "ES2020",
                "module": "ESNext",
                "lib": ["ES2020", "DOM", "DOM.Iterable"],
                "jsx": "react-jsx",
                "strict": True,
                "esModuleInterop": True,
                "skipLibCheck": True,
                "forceConsistentCasingInFileNames": True,
                "moduleResolution": "node",
                "resolveJsonModule": True,
                "isolatedModules": True,
                "noEmit": True,
                "declaration": True,
                "declarationMap": True
            },
            "include": ["src/**/*"],
            "exclude": ["node_modules"]
        }
        (project_dir / "tsconfig.json").write_text(
            json.dumps(tsconfig, indent=2),
            encoding="utf-8"
        )

    def _write_root_component(self, src_dir: Path, remotion_input: dict[str, Any]) -> None:
        """生成 Root.tsx - Remotion 根组件"""
        composition = remotion_input.get("composition", {})
        width = composition.get("width", 1920)
        height = composition.get("height", 1080)
        fps = composition.get("fps", 30)
        duration_frames = composition.get("duration_in_frames", 300)
        
        root_content = f'''import React from 'react';
import {{Composition}} from 'remotion';
import {{VideoComposition}} from './VideoComposition';

export const RemotionRoot: React.FC = () => {{
  return (
    <>
      <Composition
        id="VideoComposition"
        component={{VideoComposition}}
        durationInFrames={{{duration_frames}}}
        fps={{{fps}}}
        width={{{width}}}
        height={{{height}}}
        defaultProps={{{{}}}}
      />
    </>
  );
}};
'''
        (src_dir / "Root.tsx").write_text(root_content, encoding="utf-8")

    def _write_video_composition(self, src_dir: Path, remotion_input: dict[str, Any]) -> None:
        """生成 VideoComposition.tsx - 主视频编排组件"""
        composition = remotion_input.get("composition", {})
        width = composition.get("width", 1920)
        height = composition.get("height", 1080)
        fps = composition.get("fps", 30)
        
        tracks = remotion_input.get("tracks", {})
        video_main_tracks = tracks.get("video_main", tracks.get("video", []))
        video_pip_tracks = tracks.get("video_pip", [])
        subtitle_tracks = tracks.get("subtitles", [])
        main_chapters = tracks.get("chapters", [])
        sub_chapters = tracks.get("sub_chapters", [])
        layout_cfg = remotion_input.get("layout", {})
        pip_cfg = layout_cfg.get("pip", {})
        styles = remotion_input.get("styles", {})
        subtitle_style = styles.get("subtitle", {})
        sentence_timing_map = remotion_input.get("sentence_timing_map", {})
        
        # 构建视频序列代码
        video_sequences = self._build_video_sequences(video_main_tracks, fps)
        pip_sequences = self._build_pip_video_sequences(video_pip_tracks, pip_cfg)
        subtitle_elements = self._build_subtitle_elements(subtitle_tracks, subtitle_style, fps)
        chapter_elements = self._build_chapter_sequences(main_chapters, sub_chapters, video_main_tracks, fps, width, height, sentence_timing_map)
        
        composition_content = f'''import React from 'react';
import {{
  AbsoluteFill,
  Sequence,
  Video,
  Img,
  staticFile,
  useCurrentFrame,
  interpolate,
  Easing,
}} from 'remotion';

// 字幕样式
const subtitleStyle: React.CSSProperties = {{
  position: 'absolute',
  bottom: '{subtitle_style.get("position", {}).get("y_offset", 80)}px',
  left: '50%',
  transform: 'translateX(-50%)',
  textAlign: 'center',
  fontFamily: '{subtitle_style.get("font_family", "Noto Sans SC")}',
  fontSize: '{subtitle_style.get("font_size", 96)}px',
  fontWeight: '{subtitle_style.get("font_weight", "bold")}',
  color: '{subtitle_style.get("color", "#FFFFFF")}',
  textShadow: '{(subtitle_style.get("stroke", {}).get("enabled", True) and "-2px -2px 0 #000, 2px -2px 0 #000, -2px 2px 0 #000, 2px 2px 0 #000, " or "")}2px 2px 4px rgba(0,0,0,0.8)',
  padding: '10px 20px',
  borderRadius: '8px',
  maxWidth: '90%',
  wordWrap: 'break-word',
  zIndex: 100,
}};

// ========== 大章节样式 - 中间1/3区域 ==========
const mainChapterContainerStyle: React.CSSProperties = {{
  position: 'absolute',
  top: '33.33%',
  left: 0,
  width: '100%',
  height: '33.33%',
  display: 'flex',
  flexDirection: 'column',
  justifyContent: 'center',
  alignItems: 'center',
  backgroundColor: 'rgba(0,0,0,0.75)',
  zIndex: 50,
}};

const mainChapterTitleStyle: React.CSSProperties = {{
  fontFamily: 'Noto Sans SC, sans-serif',
  fontSize: '48px',
  fontWeight: 'bold',
  color: '#FFFFFF',
  textAlign: 'center',
  textShadow: '2px 2px 8px rgba(0,0,0,0.9), 0 0 20px rgba(0,0,0,0.5)',
  marginBottom: '12px',
  padding: '0 80px',
  maxWidth: '100%',
  lineHeight: '1.3',
}};

const mainChapterSubtitleStyle: React.CSSProperties = {{
  fontFamily: 'Noto Sans SC, sans-serif',
  fontSize: '28px',
  fontWeight: 'normal',
  color: '#EEEEEE',
  textAlign: 'center',
  textShadow: '1px 1px 4px rgba(0,0,0,0.9)',
  padding: '0 80px',
  maxWidth: '100%',
  lineHeight: '1.4',
}};

// ========== 小章节样式 - 1/5区域（用于列举1、2、3） ==========
const subChapterContainerStyle: React.CSSProperties = {{
  position: 'absolute',
  top: '40%',
  left: 0,
  width: '100%',
  height: '20%',
  display: 'flex',
  flexDirection: 'column',
  justifyContent: 'center',
  alignItems: 'center',
  backgroundColor: 'rgba(0,0,0,0.6)',
  zIndex: 45,
}};

const subChapterTitleStyle: React.CSSProperties = {{
  fontFamily: 'Noto Sans SC, sans-serif',
  fontSize: '36px',
  fontWeight: 'bold',
  color: '#FFFFFF',
  textAlign: 'center',
  textShadow: '2px 2px 6px rgba(0,0,0,0.9)',
  padding: '0 100px',
  maxWidth: '100%',
  lineHeight: '1.3',
}};

const subChapterNumberStyle: React.CSSProperties = {{
  fontFamily: 'Noto Sans SC, sans-serif',
  fontSize: '52px',
  fontWeight: 'bold',
  color: '#FFD700',
  textAlign: 'center',
  textShadow: '2px 2px 8px rgba(0,0,0,0.9)',
  marginBottom: '6px',
}};

// ========== 大章节卡片组件 ==========
interface MainChapterCardProps {{
  title: string;
  subtitle: string;
  transitionDuration: number;
  displayDuration: number;
}}

const MainChapterCard: React.FC<MainChapterCardProps> = ({{ title, subtitle, transitionDuration, displayDuration }}) => {{
  const frame = useCurrentFrame();
  const totalDuration = Math.max(1, transitionDuration + displayDuration);
  
  // 确保所有时间点严格递增
  const t1 = 0;
  const t2 = Math.max(1, Math.floor(transitionDuration * 0.5));
  const t3 = Math.max(t2 + 1, transitionDuration);
  const t4 = Math.max(t3 + 1, totalDuration - Math.max(1, Math.floor(transitionDuration * 0.5)));
  const t5 = Math.max(t4 + 1, totalDuration);
  
  const opacity = interpolate(
    frame,
    [t1, t2, t3, t4, t5],
    [0, 0.8, 1, 1, 0],
    {{
      easing: Easing.inOut(Easing.ease),
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }}
  );

  const scale = interpolate(
    frame,
    [t1, t3, t4, t5],
    [0.9, 1, 1, 0.95],
    {{
      easing: Easing.out(Easing.ease),
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }}
  );

  return (
    <div style={{{{ ...mainChapterContainerStyle, opacity, transform: `scale(${{scale}})` }}}}>
      <div style={{mainChapterTitleStyle}}>
        {{title}}
      </div>
      {{subtitle && (
        <div style={{mainChapterSubtitleStyle}}>
          {{subtitle}}
        </div>
      )}}
    </div>
  );
}};

// ========== 小章节卡片组件（用于列举） ==========
interface SubChapterCardProps {{
  title: string;
  number: string;
  transitionDuration: number;
  displayDuration: number;
}}

const SubChapterCard: React.FC<SubChapterCardProps> = ({{ title, number, transitionDuration, displayDuration }}) => {{
  const frame = useCurrentFrame();
  const totalDuration = Math.max(1, transitionDuration + displayDuration);
  
  // 确保所有时间点严格递增
  const t1 = 0;
  const t2 = Math.max(1, Math.floor(transitionDuration * 0.3));
  const t3 = Math.max(t2 + 1, Math.floor(transitionDuration * 0.8));
  const t4 = Math.max(t3 + 1, totalDuration - Math.max(1, Math.floor(transitionDuration * 0.3)));
  const t5 = Math.max(t4 + 1, totalDuration);
  
  const opacity = interpolate(
    frame,
    [t1, t2, t4, t5],
    [0, 0.9, 1, 0],
    {{
      easing: Easing.inOut(Easing.ease),
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }}
  );

  const translateY = interpolate(
    frame,
    [t1, t3, t4, t5],
    [20, 0, 0, -10],
    {{
      easing: Easing.out(Easing.ease),
      extrapolateLeft: 'clamp',
      extrapolateRight: 'clamp',
    }}
  );

  return (
    <div style={{{{ ...subChapterContainerStyle, opacity, transform: `translateY(${{translateY}}px)` }}}}>
      {{number && (
        <div style={{subChapterNumberStyle}}>
          {{number}}
        </div>
      )}}
      <div style={{subChapterTitleStyle}}>
        {{title}}
      </div>
    </div>
  );
}};

export const VideoComposition: React.FC = () => {{
  return (
    <AbsoluteFill style={{{{ backgroundColor: '#000' }}}}>
      {{/* 视频轨道 */}}
      {video_sequences}

      {{/* 右下角参考画中画 */}}
      {pip_sequences}
      
      {{/* 章节标题轨道 */}}
      {chapter_elements}
      
      {{/* 字幕轨道 */}}
      {subtitle_elements}
    </AbsoluteFill>
  );
}};
'''
        (src_dir / "VideoComposition.tsx").write_text(composition_content, encoding="utf-8")

    def _build_video_sequences(self, video_tracks: list[dict], fps: int) -> str:
        """构建视频序列代码"""
        if not video_tracks:
            return "{/* 无视频片段 */}"
        
        sequences = []
        for track in video_tracks:
            track_id = track.get("id", "track")
            src = track.get("src", "")
            track_type = str(track.get("type", "video"))
            start_frame = track.get("start_frame", 0)
            duration_frames = track.get("duration_frames", 30)
            
            # 使用相对于 public 目录的路径
            video_basename = Path(src).name
            src_line = '{staticFile("' + video_basename + '")}'  # JSX 表达式
            media_node = (
                f"<Img src={src_line} style={{{{ width: '100%', height: '100%', objectFit: 'cover' }}}} />"
                if track_type == "image"
                else f"<Video src={src_line} style={{{{ width: '100%', height: '100%', objectFit: 'cover' }}}} />"
            )
            sequences.append(f'''
      <Sequence
        key="{track_id}"
        from={{{start_frame}}}
        durationInFrames={{{duration_frames}}}
      >
        {media_node}
      </Sequence>''')
        
        return "\n".join(sequences)

    def _build_pip_video_sequences(self, pip_tracks: list[dict], pip_cfg: dict[str, Any] | None = None) -> str:
        """Build bottom-right PiP video layer for reference clapperboard track."""
        if not pip_tracks:
            return "{/* 无画中画轨道 */}"

        cfg = pip_cfg or {}
        enabled = bool(cfg.get("enabled", True))
        if not enabled:
            return "{/* 画中画已禁用 */}"

        width_ratio = float(cfg.get("width_ratio", 0.24) or 0.24)
        margin_right = int(cfg.get("margin_right", 48) or 48)
        margin_bottom = int(cfg.get("margin_bottom", 48) or 48)

        sequences = []
        for track in pip_tracks:
            track_id = track.get("id", "pip")
            src = track.get("src", "")
            track_type = str(track.get("type", "video_pip"))
            start_frame = int(track.get("start_frame", 0) or 0)
            duration_frames = int(track.get("duration_frames", 1) or 1)
            video_basename = Path(src).name
            src_line = '{staticFile("' + video_basename + '")}'

            # 图片在下层(zIndex 10)，视频在上层(zIndex 20)覆盖图片
            z_index = 20 if track_type == "video_pip" else 10

            media_node = (
                f"<Img src={src_line} style={{{{ width: '100%', height: '100%', objectFit: 'cover' }}}} />"
                if track_type == "image_pip"
                else f"<Video src={src_line} muted style={{{{ width: '100%', height: '100%', objectFit: 'cover' }}}} />"
            )

            sequences.append(f'''
      <Sequence
        key="{track_id}"
        from={{{start_frame}}}
        durationInFrames={{{duration_frames}}}
      >
        <div style={{{{ position: 'absolute', right: '{margin_right}px', bottom: '{margin_bottom}px', width: '{width_ratio * 100:.2f}%', aspectRatio: '9 / 16', borderRadius: '18px', overflow: 'hidden', border: '4px solid rgba(255,255,255,0.9)', boxShadow: '0 18px 50px rgba(0,0,0,0.45)', zIndex: {z_index}, backgroundColor: '#000' }}}}>
          {media_node}
        </div>
      </Sequence>''')

        return "\n".join(sequences)

    def _build_subtitle_elements(self, subtitle_tracks: list[dict], subtitle_style: dict, fps: int) -> str:
        """构建字幕元素代码 - 按 segment 时间逐个显示"""
        if not subtitle_tracks:
            return "{/* 无字幕 */}"
        
        # Build subtitle sequences based on segment timing
        subtitle_sequences = []
        
        for track in subtitle_tracks:
            clip_start_frame = track.get("start_frame", 0)
            clip_start_time = track.get("clip_start_time", 0)  # ms in original video
            clip_duration_frames = int(track.get("duration_frames", 0) or 0)
            clip_end_frame = clip_start_frame + clip_duration_frames if clip_duration_frames > 0 else None
            clip_duration_ms = (clip_duration_frames * 1000.0 / fps) if clip_duration_frames > 0 else 0.0
            segments = track.get("segments", [])
            
            for seg in segments:
                text = seg.get("text", "").strip()
                if not text:
                    continue
                
                # Segment times may be relative-to-clip or original-video absolute (legacy).
                seg_start_in_original = seg.get("start_time", 0)  # ms
                seg_end_in_original = seg.get("end_time", 0)      # ms
                
                # Convert to frames and preserve edge subtitles:
                # start uses floor, end uses ceil; then clamp within clip range.
                seg_start_val = float(seg_start_in_original or 0.0)
                seg_end_val = float(seg_end_in_original or 0.0)
                if seg_end_val <= seg_start_val:
                    continue

                is_relative_time = (
                    clip_duration_ms > 0
                    and seg_start_val >= 0
                    and seg_end_val >= 0
                    and seg_end_val <= clip_duration_ms + 20.0
                )
                if is_relative_time:
                    rel_start_sec = seg_start_val / 1000.0
                    rel_end_sec = seg_end_val / 1000.0
                else:
                    rel_start_sec = (seg_start_val - clip_start_time) / 1000.0
                    rel_end_sec = (seg_end_val - clip_start_time) / 1000.0

                seg_start_frame = clip_start_frame + math.floor(rel_start_sec * fps)
                seg_end_frame = clip_start_frame + math.ceil(rel_end_sec * fps)

                if clip_end_frame is not None:
                    seg_start_frame = max(seg_start_frame, clip_start_frame)
                    seg_end_frame = min(seg_end_frame, clip_end_frame)

                if seg_end_frame <= seg_start_frame:
                    continue

                seg_duration = seg_end_frame - seg_start_frame
                
                subtitle_sequences.append({
                    "text": text,
                    "start_frame": seg_start_frame,
                    "duration": seg_duration,
                })
        
        if not subtitle_sequences:
            return "{/* 无字幕 */}"

        # Keep output deterministic for easier debugging.
        subtitle_sequences.sort(key=lambda s: (s["start_frame"], s["duration"]))
        
        # Generate Sequence components for each subtitle
        sequences_code = []
        for i, sub in enumerate(subtitle_sequences):
            # Escape special characters for JSX
            text_escaped = sub["text"].replace('"', '\\"').replace("\n", " ")
            sequences_code.append(f'''
      <Sequence
        key="subtitle_{i}"
        from={{{sub['start_frame']}}}
        durationInFrames={{{sub['duration']}}}
      >
        <div style={{subtitleStyle}}>
          {text_escaped}
        </div>
      </Sequence>''')
        
        return "\n".join(sequences_code)

    def _build_chapter_sequences(self, main_chapters: list[dict], sub_chapters: list[dict], video_tracks: list[dict], fps: int, width: int, height: int, sentence_timing_map: dict | None = None) -> str:
        """构建章节标题序列代码 - 支持大章节和小章节"""
        if not main_chapters or not video_tracks:
            return "{/* 无章节 */}"
        
        chapter_sequences = []
        sentence_timing_map = sentence_timing_map or {}
        
        # 构建视频轨道索引到开始帧的映射
        chapter_start_frames = {}
        for track in video_tracks:
            chapter_index = track.get("chapter_index")
            if chapter_index is not None and chapter_index not in chapter_start_frames:
                chapter_start_frames[chapter_index] = track.get("start_frame", 0)
        
        # 构建 video_index -> 第一个视频轨道的映射，用于计算相对时间
        video_track_by_chapter = {}
        for track in video_tracks:
            chapter_index = track.get("chapter_index")
            if chapter_index is not None and chapter_index not in video_track_by_chapter:
                video_track_by_chapter[chapter_index] = track
        
        # 处理大章节
        for i, chapter in enumerate(main_chapters):
            title = chapter.get("title", f"Chapter {i+1}")
            subtitle = chapter.get("subtitle", "")
            transition_type = chapter.get("transition_type", "fade_in")
            transition_duration_ms = chapter.get("transition_duration_ms", 500)
            has_sub_chapters = chapter.get("has_sub_chapters", False)
            
            # 计算章节开始帧
            chapter_start_frame = chapter_start_frames.get(i, 0)
            
            # Transition duration in frames (至少3帧确保动画正常)
            transition_frames = max(3, int(transition_duration_ms / 1000 * fps))
            display_frames = int(2 * fps)  # 大章节显示2秒
            total_duration = transition_frames + display_frames
            
            # Escape text for JSX
            title_escaped = title.replace('"', '\\"')
            subtitle_escaped = subtitle.replace('"', '\\"') if subtitle else ""
            
            # 大章节使用 MainChapterCard
            chapter_sequences.append(f'''
      <Sequence
        key="main_chapter_{i}"
        from={{{chapter_start_frame}}}
        durationInFrames={{{total_duration}}}
      >
        <MainChapterCard
          title="{title_escaped}"
          subtitle="{subtitle_escaped}"
          transitionDuration={{{transition_frames}}}
          displayDuration={{{display_frames}}}
        />
      </Sequence>''')
            
            # 如果大章节有小章节，处理小章节
            if has_sub_chapters and sub_chapters:
                sub_chapter_indices = chapter.get("sub_chapter_indices", [])
                # 获取当前大章节的视频轨道，用于计算时间偏移
                current_video_track = video_track_by_chapter.get(i)
                clip_start_frame = current_video_track.get("start_frame", 0) if current_video_track else chapter_start_frame
                
                for sub_idx in sub_chapter_indices:
                    sub_chapter = next((sc for sc in sub_chapters if sc.get("index") == sub_idx), None)
                    if not sub_chapter:
                        continue
                    
                    sub_title = sub_chapter.get("title", "")
                    display_style = sub_chapter.get("display_style", "numbered")
                    sub_sentence_id = sub_chapter.get("sentence_id")
                    
                    # 提取序号（如果是数字格式如"1. xxx"）
                    number = ""
                    if display_style == "numbered":
                        # 尝试提取数字
                        parts = sub_title.split(".", 1)
                        if parts[0].strip().isdigit():
                            number = parts[0].strip()
                            sub_title = parts[1].strip() if len(parts) > 1 else sub_title
                    
                    # 根据 sentence_id 的实际时间计算小章节开始帧
                    sub_start_frame = None
                    if sub_sentence_id and sub_sentence_id in sentence_timing_map:
                        timing = sentence_timing_map[sub_sentence_id]
                        sentence_start_ms = timing.get("start_time", 0)
                        # 计算相对于大章节开始的帧偏移
                        # 需要找到该句子所在clip的开始时间
                        sub_video_index = timing.get("video_index", 0)
                        # 找到对应的视频轨道
                        for track in video_tracks:
                            if track.get("video_index") == sub_video_index:
                                track_start_frame = track.get("start_frame", 0)
                                # sentence_start_ms 是绝对时间，需要找到对应clip的相对时间
                                # 简单处理：使用绝对时间转换为帧
                                sub_start_frame = int(sentence_start_ms / 1000 * fps)
                                break
                    
                    # 如果无法计算，使用估算位置
                    if sub_start_frame is None:
                        sub_start_frame = chapter_start_frame + int((sub_idx + 1) * fps * 3)
                    
                    sub_transition_frames = max(3, int(0.3 * fps))  # 小章节过渡时间短
                    sub_display_frames = int(1.5 * fps)  # 小章节显示1.5秒
                    sub_total_duration = sub_transition_frames + sub_display_frames
                    
                    sub_title_escaped = sub_title.replace('"', '\\"')
                    
                    chapter_sequences.append(f'''
      <Sequence
        key="sub_chapter_{sub_idx}"
        from={{{sub_start_frame}}}
        durationInFrames={{{sub_total_duration}}}
      >
        <SubChapterCard
          title="{sub_title_escaped}"
          number="{number}"
          transitionDuration={{{sub_transition_frames}}}
          displayDuration={{{sub_display_frames}}}
        />
      </Sequence>''')
        
        return "\n".join(chapter_sequences)

    def _write_index_ts(self, src_dir: Path) -> None:
        """生成 index.ts - Remotion 入口文件（必须包含 registerRoot）"""
        index_content = '''import {registerRoot} from 'remotion';
import {RemotionRoot} from './Root';

registerRoot(RemotionRoot);
'''
        (src_dir / "index.ts").write_text(index_content, encoding="utf-8")

    def _setup_video_assets(self, project_dir: Path, remotion_input: dict[str, Any]) -> None:
        """设置媒体资源（复制视频/图片到 public 目录）"""
        public_dir = project_dir / "public"
        tracks = remotion_input.get("tracks", {})
        media_tracks = []
        media_tracks.extend(tracks.get("video", []))
        media_tracks.extend(tracks.get("video_main", []))
        media_tracks.extend(tracks.get("video_pip", []))

        for track in media_tracks:
            src_path = track.get("src", "")
            if not src_path:
                continue
                
            src = Path(src_path)
            if not src.exists():
                logger.warning("[remotion_gen] video not found: %s", src)
                continue
            
            dest = public_dir / src.name
            
            # 直接复制文件（软链接在 Remotion 渲染时可能有问题）
            try:
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
                shutil.copy2(src, dest)
                logger.debug("[RemotionGen] Media copied: %s", src.name)
            except Exception as copy_err:
                logger.error("[RemotionGen] Failed to copy media: %s", str(copy_err)[:100])

    def _link_shared_node_modules(self, project_dir: Path) -> None:
        """创建共享 node_modules 符号链接"""
        target = project_dir / "node_modules"
        
        # 如果已存在，先删除
        if target.exists() or target.is_symlink():
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        
        # 创建符号链接
        try:
            if SHARED_NODE_MODULES.exists():
                os.symlink(SHARED_NODE_MODULES, target)
                logger.debug("[RemotionGen] Linked shared node_modules")
            else:
                logger.debug("[RemotionGen] Shared node_modules not found")
        except Exception as e:
            logger.debug("[RemotionGen] Failed to link node_modules: %s", e)

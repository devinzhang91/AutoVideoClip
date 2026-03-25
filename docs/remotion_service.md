# Remotion服务设计

## 服务架构

Remotion服务是一个独立的Node.js HTTP服务，负责接收渲染请求并输出最终视频。

```
┌────────────────────────────────────────────────────────────────┐
│                    Remotion Service (Node.js)                   │
│                         Port: 3001                              │
├────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                     Express/Fastify 路由                  │  │
│  │                                                           │  │
│  │  POST /api/render          - 主渲染接口                   │  │
│  │  POST /api/preview         - 生成预览数据（不渲染）       │  │
│  │  GET  /api/health          - 健康检查                     │  │
│  └──────────────────────────────────────────────────────────┘  │
│                              │                                   │
│                              ▼                                   │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                    Remotion Root.tsx                      │  │
│  │                                                           │  │
│  │  动态加载 Composition：                                    │  │
│  │  - 根据输入数据动态构建视频轨道                           │  │
│  │  - VideoSequence: 视频片段序列                            │  │
│  │  - SubtitleSequence: 字幕轨道                             │  │
│  │  - TransitionSequence: 过场动画层                         │  │
│  └──────────────────────────────────────────────────────────┘  │
│                              │                                   │
│                              ▼                                   │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                    Remotion Renderer                      │  │
│  │                                                           │  │
│  │  @remotion/renderer 包进行服务端渲染                      │  │
│  │  输出: MP4 文件                                           │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                  │
└────────────────────────────────────────────────────────────────┘
```

---

## API 接口定义

### 1. 渲染接口

**Endpoint**: `POST /api/render`

**Request Body**:
```json
{
  "task_id": "task_20240314120000_abc123",
  "composition": {
    "width": 1920,
    "height": 1080,
    "fps": 30,
    "duration_in_frames": 246
  },
  "tracks": {
    "video": [...],
    "subtitle": [...],
    "transitions": [...]
  },
  "output": {
    "filename": "final_video.mp4",
    "output_path": "/absolute/path/to/output/"
  }
}
```

**Response**:
```json
{
  "success": true,
  "task_id": "task_20240314120000_abc123",
  "output_file": "/absolute/path/to/output/final_video.mp4",
  "render_time_ms": 15000,
  "composition": {
    "width": 1920,
    "height": 1080,
    "duration_in_frames": 246,
    "duration_in_seconds": 8.2
  }
}
```

### 2. 预览数据接口

**Endpoint**: `POST /api/preview`

用于前端实时预览，不执行实际渲染，只返回播放器配置。

**Response**:
```json
{
  "success": true,
  "player_config": {
    "component": "VideoEditor",
    "inputProps": {...},
    "duration_in_frames": 246,
    "fps": 30,
    "composition_width": 1920,
    "composition_height": 1080
  }
}
```

---

## Remotion组件设计

### 目录结构

```
remotion/
├── src/
│   ├── index.tsx                 # 入口文件
│   ├── Root.tsx                  # Remotion Root，动态注册Composition
│   ├── api/
│   │   ├── server.ts             # Express服务
│   │   └── render.ts             # 渲染逻辑
│   ├── components/
│   │   ├── VideoEditor.tsx       # 主编辑器组件
│   │   ├── VideoTrack.tsx        # 视频轨道组件
│   │   ├── SubtitleTrack.tsx     # 字幕轨道组件
│   │   └── transitions/
│   │       ├── FadeIn.tsx        # 淡入效果
│   │       ├── ChapterCard.tsx   # 章节卡片
│   │       └── index.ts          # 导出所有过场组件
│   ├── hooks/
│   │   └── useVideoConfig.ts     # 配置解析Hook
│   ├── types/
│   │   └── index.ts              # TypeScript类型定义
│   └── utils/
│       └── frameCalculator.ts    # 时间/帧转换工具
├── public/
│   └── fonts/                    # 字体文件
├── package.json
└── tsconfig.json
```

### 核心组件

#### 1. VideoEditor (主组件)

```typescript
// 接收从Python传来的完整配置
interface VideoEditorProps {
  composition: {
    width: number;
    height: number;
    fps: number;
    duration_in_frames: number;
  };
  tracks: {
    video: VideoClip[];
    subtitle: SubtitleClip[];
    transitions: TransitionClip[];
  };
}

// 组件结构：
// <AbsoluteFill>
//   <VideoTrack clips={tracks.video} />
//   <SubtitleTrack clips={tracks.subtitle} />
//   <TransitionTrack clips={tracks.transitions} />
// </AbsoluteFill>
```

#### 2. SubtitleTrack (字幕轨道)

```typescript
interface SubtitleClip {
  id: string;
  start_frame: number;
  duration_frames: number;
  text: string;
  style: {
    font_family: string;
    font_size: number;
    color: string;
    stroke_color?: string;
    stroke_width?: number;
    position: 'bottom_center' | 'top_center' | 'center';
    y_offset: number;
  };
}

// 使用绝对定位放置字幕
// 支持描边、阴影等效果
```

#### 3. 过场组件

**FadeIn**:
- 参数：duration（帧数）
- 效果：从透明度0渐变到1

**ChapterCard**:
- 参数：title, subtitle, duration, animation, background
- 动画选项：
  - `scale_up`: 标题从0.8倍放大到1倍
  - `slide_from_bottom`: 从底部滑入
  - `fade_in`: 简单淡入
  - `typewriter`: 打字机效果
- 背景选项：
  - `gradient_blue`: 蓝色渐变
  - `gradient_purple`: 紫色渐变
  - `gradient_orange`: 橙色渐变
  - `solid_dark`: 深色纯色

---

## 与Python后端的交互流程

```
Python后端                                  Remotion服务
    │                                            │
    │  1. POST /api/render                       │
    │     (remotion_input.json)                  │
    │ ──────────────────────────────────────────>│
    │                                            │
    │                                            │  2. 解析输入数据
    │                                            │  3. 动态创建Composition
    │                                            │  4. 调用 @remotion/renderer
    │                                            │  5. 生成MP4文件
    │                                            │
    │  6. 返回结果                               │
    │ <──────────────────────────────────────────│
    │     {success, output_file, render_time}    │
```

---

## 部署说明

1. **Node.js版本**: 18+
2. **依赖安装**:
   ```bash
   cd remotion
   npm install
   npm install @remotion/renderer remotion
   ```
3. **字体处理**: 需要安装中文字体（Noto Sans CJK）
4. **FFmpeg**: Remotion需要FFmpeg进行视频编码

---

## 需要确认的问题

1. **字体版权**：计划使用 Google Noto Sans CJK，是否接受？
2. **渲染性能**：如果视频较长（>5分钟），同步渲染可能导致超时，是否需要：
   - 增加超时时间
   - 改为异步渲染（Python提交任务 → 轮询状态 → 下载结果）
3. **Remotion许可证**：Remotion需要许可证用于商业用途，是否已了解？


# AI Video Editor - AI 工具使用指南

## 项目简介

AI Video Editor 是一个自动化视频编辑工具，通过 AI 技术实现：
- 语音识别（ASR）
- 文本校正（LLM）
- 字幕时间轴对齐
- 智能章节分段
- 视频片段自动剪辑
- **停顿检测与分割**（自动识别明显停顿并分割片段）
- **安全时间预留**（剪辑时预留前后缓冲时间）
- 多平台导出（Remotion 预览、剪映草稿、FFmpeg 直出）

## 项目结构

```
.
├── frontend/           # 前端界面（纯 HTML/JS）
│   ├── index.html     # 主页面
│   └── static/js/     # JS 模块
├── backend/           # FastAPI 后端
│   └── app/
│       ├── api/       # API 路由和模型
│       ├── services/  # 业务服务
│       └── utils/     # 工具函数
├── pyJianYingDraft/   # 剪映草稿生成库
├── remotion/          # Remotion 视频渲染项目
├── configs/           # 配置文件
├── prompts/           # LLM Prompt 模板
├── data/              # 任务数据存储
├── runtime/           # 运行时日志
├── start.sh           # 启动脚本
└── stop.sh            # 停止脚本
```

## 快速开始

### 1. 启动服务

```bash
./start.sh
```

服务启动后：
- 前端访问：http://localhost:5480
- API 地址：http://localhost:5481

### 2. 基本工作流程

```
创建任务 → 上传视频 → 自动处理 → 预览/导出
```

详细步骤：
1. **创建任务**：输入视频文案/脚本
2. **上传视频**：支持 MP4 等格式
3. **自动处理**：
   - 提取音频
   - ASR 语音识别
   - LLM 文本校正
   - 字幕时间轴对齐
   - 智能章节分段
   - 片段合并（自动检测停顿并分割）
   - 视频剪辑（预留安全时间）
   - 生成预览项目
4. **预览/导出**：
   - 启动 Remotion 预览
   - 渲染最终视频
   - 导出剪映草稿
   - 导出 FFmpeg 视频

## API 参考

### 任务管理

| 方法 | 端点 | 说明 |
|------|------|------|
| POST | `/api/tasks/create` | 创建任务 |
| POST | `/api/upload?task_id={id}` | 上传视频文件 |
| POST | `/api/tasks/{id}/process` | 开始处理任务 |
| GET | `/api/tasks/{id}/status` | 获取任务状态 |
| GET | `/api/tasks/{id}/artifacts` | 获取处理结果 |

### 预览和渲染

| 方法 | 端点 | 说明 |
|------|------|------|
| GET | `/api/tasks/{id}/preview/info` | 获取预览信息 |
| POST | `/api/tasks/{id}/preview/start` | 启动预览服务器 |
| POST | `/api/tasks/{id}/render` | 渲染视频 |
| GET | `/api/tasks/{id}/video` | 下载渲染好的视频 |

### 导出功能

| 方法 | 端点 | 说明 |
|------|------|------|
| POST | `/api/tasks/{id}/export/jianying` | 导出剪映草稿 |
| GET | `/api/tasks/{id}/export/jianying/download` | 下载剪映草稿 |
| POST | `/api/tasks/{id}/export/ffmpeg` | 导出 FFmpeg 视频 |
| GET | `/api/tasks/{id}/export/ffmpeg/video` | 下载 FFmpeg 视频 |

### 服务管理

| 方法 | 端点 | 说明 |
|------|------|------|
| GET | `/api/service/status` | 获取服务状态 |
| POST | `/api/service/stop` | 紧急停止当前任务 |
| POST | `/api/service/clear` | 清除已完成任务 |
| GET | `/api/service/restore` | 恢复会话状态 |

### 配置管理

| 方法 | 端点 | 说明 |
|------|------|------|
| GET | `/api/config` | 获取所有配置 |
| GET | `/api/config/{name}` | 获取配置 |
| POST | `/api/config/{name}` | 保存配置 |
| GET | `/api/config/prompt/{name}` | 获取 Prompt 模板 |
| POST | `/api/config/prompt/{name}` | 保存 Prompt 模板 |

## 常用操作示例

### 创建并处理任务

```javascript
// 1. 创建任务
const task = await fetch('http://localhost:5481/api/tasks/create', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ 
    script: '你的视频文案',
    smart_editing_strategy: 'none',  // 智能剪辑策略: none/optimize/condense
    vibe_mode: false,                // Vibe模式（单次LLM请求）
    enable_chapters: true,           // 启用章节分段
    pause_threshold: 0.8,            // 停顿检测阈值（秒），默认0.8
    safety_margin: 0.1               // 剪辑安全时间（秒），默认0.1
  })
}).then(r => r.json());

// 2. 上传视频
const form = new FormData();
form.append('files', videoFile);
await fetch(`http://localhost:5481/api/upload?task_id=${task.task_id}`, {
  method: 'POST',
  body: form
});

// 3. 开始处理
await fetch(`http://localhost:5481/api/tasks/${task.task_id}/process`, {
  method: 'POST'
});

// 4. 轮询状态
const status = await fetch(`http://localhost:5481/api/tasks/${task.task_id}/status`)
  .then(r => r.json());
```

### 获取处理结果

```javascript
// 获取所有中间结果
const artifacts = await fetch(
  `http://localhost:5481/api/tasks/${taskId}/artifacts`
).then(r => r.json());

// 结果包含：
// - config: 任务配置
// - status: 当前状态
// - asr_results: ASR 识别结果
// - llm_correction: LLM 校正结果
// - subtitle_alignment: 字幕对齐结果
// - llm_chapters: 章节分段结果
// - remotion_input: Remotion 配置
```

### 启动预览和渲染

```javascript
// 启动预览
const preview = await fetch(
  `http://localhost:5481/api/tasks/${taskId}/preview/start`,
  { method: 'POST' }
).then(r => r.json());

// 预览 URL: preview.preview_url

// 渲染视频
const render = await fetch(
  `http://localhost:5481/api/tasks/${taskId}/render`,
  { method: 'POST' }
).then(r => r.json());
```

### 导出剪映草稿

```javascript
// 导出
const result = await fetch(
  `http://localhost:5481/api/tasks/${taskId}/export/jianying`,
  { method: 'POST' }
).then(r => r.json());

// 下载
window.open(`http://localhost:5481/api/tasks/${taskId}/export/jianying/download`);
```

## 配置说明

### 系统配置 (configs/system.json)

```json
{
  "asr": {
    "provider": "volcano",      // ASR 提供商: volcano/funasr
    "fallback_to_local": false
  },
  "video": {
    "supported_formats": [".mp4", ".mov"],
    "default_fps": 30
  },
  "remotion": {
    "enabled": true,
    "preview_port": 3001
  },
  "editing": {
    "pause_threshold": 0.8,     // 停顿检测阈值（秒）
    "safety_margin": 0.1        // 剪辑安全时间（秒）
  }
}
```

### LLM 配置 (configs/llm_config.json)

```json
{
  "providers": {
    "openai": {
      "api_key": "your-key",
      "model": "gpt-4"
    },
    "volcano": {
      "api_key": "your-key",
      "model": "doubao-pro"
    }
  },
  "subtitle_alignment": {
    "strategy": "C",          // 对齐策略: A/B/C
    "low_conf_threshold": 0.72
  }
}
```

### 字幕样式 (configs/subtitle_style.json)

```json
{
  "default_style": {
    "font_family": "Noto Sans SC",
    "font_size": 96,
    "color": "#FFFFFF",
    "position": { "y_offset": 80 }
  }
}
```

## 任务状态说明

| 状态 | 说明 |
|------|------|
| `idle` | 空闲，可以开始新任务 |
| `running` | 任务运行中 |
| `completed` | 任务完成，可以导出 |
| `failed` | 任务失败 |

## 处理步骤说明

| 步骤 | 进度 | 说明 |
|------|------|------|
| `created` | 0% | 任务创建 |
| `extract_audio` | 10% | 提取音频 |
| `asr` | 30% | 语音识别 |
| `llm_correction` | 50% | 文本校正 |
| `subtitle_alignment` | 52-58% | 字幕对齐 |
| `llm_chapters` | 60-68% | 章节分段 |
| `chapter_merge` | 70-78% | 片段合并（停顿检测+安全时间） |
| `ffmpeg_clip` | 80-85% | 视频剪辑 |
| `build_remotion` | 85% | 构建合成配置 |
| `generate_remotion_project` | 90% | 生成预览项目 |
| `completed` | 100% | 完成 |

## 停顿检测功能

系统支持自动检测视频中的明显停顿，并在停顿处分割片段，提升剪辑质量。

### 工作原理

1. **检测停顿**：比较前后字幕的时间戳间隔
   - 间隔 ≥ `pause_threshold`（默认0.8秒）视为明显停顿
   - 停顿点前后的片段会被分割成不同的 clip

2. **片段分割**：在片段合并阶段，遇到停顿标记会分割当前组合并开始新组
   - 章节边界始终是硬切割点
   - 停顿点也成为硬切割点

3. **安全时间**：剪辑时预留前后缓冲时间
   - 公式：`start = first_seg.start - padding - safety_margin`
   - 公式：`end = last_seg.end + padding + safety_margin`
   - 确保剪辑点不会切得太紧

### 配置方式

**方式1：任务级别（推荐）**
在创建任务时指定参数：
```json
{
  "pause_threshold": 0.8,   // 停顿阈值（秒），范围 0.1~5.0
  "safety_margin": 0.1      // 安全时间（秒），范围 0.0~1.0
}
```

**方式2：全局默认**
在 `configs/system.json` 的 `editing` 节配置：
```json
{
  "editing": {
    "pause_threshold": 0.8,
    "safety_margin": 0.1
  }
}
```

**方式3：Web界面**
- 主界面的"⏱️ 停顿检测设置"区域
- 设置模态框的"剪辑设置"标签页

### 推荐设置

| 场景 | pause_threshold | safety_margin | 说明 |
|------|-----------------|---------------|------|
| 正常对话 | 0.8s | 0.1s | 默认值，适合大多数情况 |
| 快节奏视频 | 0.5s | 0.05s | 减少停顿分割，更紧凑 |
| 慢节奏/教学 | 1.0s | 0.2s | 保留更多自然停顿 |
| 精准剪辑 | 0.3s | 0.0s | 最大化保留原始内容 |

## 注意事项

1. **并发限制**：ASR 服务有并发限制，默认使用信号量控制
2. **内存使用**：大视频文件处理需要足够内存
3. **磁盘空间**：Remotion 项目和片段会占用磁盘空间
4. **Chrome 路径**：Remotion 渲染需要 Chrome/Chromium
5. **剪映路径**：导出剪映草稿需要配置正确的剪映草稿文件夹路径

## 故障排除

### 服务无法启动
- 检查端口 5480/5481/3001 是否被占用
- 检查 Python 虚拟环境是否正确配置
- 查看 runtime/logs/backend.log

### ASR 失败
- 检查 API Key 是否正确配置
- 检查音频文件是否损坏
- 查看是否为并发配额限制

### 渲染失败
- 检查 Chrome 路径配置
- 检查磁盘空间
- 查看 Remotion 项目目录是否正确生成

### 剪映导出失败
- 检查 pyJianYingDraft 是否正确安装
- 检查剪映草稿文件夹路径配置
- 检查视频文件路径是否正确

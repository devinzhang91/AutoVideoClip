# AI 视频编辑器

基于 AI 的自动视频剪辑工具，通过 ASR 语音识别、LLM 智能分析和 Remotion 渲染，实现从原始口播视频到成片的自动化流程。

## 核心功能

| 功能 | 说明 |
|------|------|
| **多视频支持** | 支持上传多个 MP4 视频，自动排序合并 |
| **智能 ASR** | 支持多种语音识别引擎（Qwen、FunASR、火山引擎） |
| **AI 文本校正** | LLM 自动校正识别错误，标记语气词和重复内容 |
| **智能剪辑** | 基于 AI 分析自动决策保留/删除内容片段 |
| **停顿检测** | 自动检测明显停顿并分割片段，支持自定义阈值 |
| **章节分段** | 自动设计 3-5 个章节，生成过场动画 |
| **字幕生成** | 自动生成带时间轴的字幕，样式可配置 |
| **视频渲染** | 基于 Remotion 生成最终视频 |

## 技术架构

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│   Frontend  │────▶│   Backend   │────▶│   Remotion  │
│  (HTML/JS)  │◀────│  (FastAPI)  │◀────│  (Node.js)  │
└─────────────┘     └──────┬──────┘     └─────────────┘
                           │
           ┌───────────────┼───────────────┐
           ▼               ▼               ▼
      ┌─────────┐    ┌─────────┐    ┌──────────┐
      │   ASR   │    │   LLM   │    │  FFmpeg  │
      │ (Local/ │    │ (Local/ │    │          │
      │  Cloud) │    │  Cloud) │    │          │
      └─────────┘    └─────────┘    └──────────┘
```

| 组件 | 技术 |
|------|------|
| 前端 | 原生 HTML + JavaScript |
| 后端 | Python 3.11 + FastAPI |
| 视频渲染 | Remotion + React |
| ASR | Qwen-ASR / FunASR / 火山引擎 |
| LLM | Ollama (本地) / 火山引擎 (云端) |
| 视频处理 | FFmpeg |

## 快速开始

### 1. 环境要求

- **Python**: 3.11+
- **Node.js**: 18+ (用于 Remotion)
- **FFmpeg**: 已安装并添加到 PATH
- **Git**: 用于克隆仓库

### 2. 克隆项目

```bash
git clone <repository-url>
cd ai_video_editor
```

### 3. 配置环境变量

```bash
cp .env.example .env
```

编辑 `.env` 文件，配置你的 API keys 和模型路径：

```bash
# 本地 LLM (Ollama)
OLLAMA_BASE_URL=http://localhost:11434/v1
OLLAMA_API_KEY=ollama
OLLAMA_MODEL=qwen2.5:14b

# 云端 LLM (火山引擎) - 可选
VOLCANO_API_KEY=your-api-key
VOLCANO_LLM_MODEL=doubao-seed-2-0-lite-260215

# 本地 ASR (Qwen)
QWER_ASR_MODEL_PATH=/path/to/Qwen3-ASR-0.6B
QWER_ALIGNER_MODEL_PATH=/path/to/Qwen3-ForcedAligner-0.6B

# 云端 ASR (火山引擎) - 可选
VOLCANO_ASR_APP_KEY=your-app-key
VOLCANO_ASR_ACCESS_KEY=your-access-key

# 本地图像生成 (ComfyUI) - 可选
COMFYUI_BASE_URL=http://127.0.0.1:8000
COMFYUI_IO_CONFIG_PATH=configs/comfyui_workflows/image_z_image_turbo_io_config.json

# 云端图像生成 (火山引擎) - 可选
VOLCANO_IMAGE_MODEL=doubao-seedream-4-5-251128

# 本地模型并发控制配置
# cross_type_sequential=true: 所有本地模型(LLM/ASR/Image)完全串行
# cross_type_sequential=false(默认): 同类型串行,不同类型可并行
LOCAL_MODEL_CROSS_TYPE_SEQUENTIAL=false
```

### 本地模型并发控制

当使用本地模型(Ollama/ComfyUI/Qwen-ASR)时,由于计算资源有限,并发请求可能导致超时。
系统提供并发控制机制:

**配置方式** (`.env`):
```bash
# 同类型串行,不同类型并行 (默认)
# - LLM 请求逐个执行
# - ASR 请求逐个执行  
# - Image 请求逐个执行
# - 但 LLM 和 Image 可以同时执行
LOCAL_MODEL_CROSS_TYPE_SEQUENTIAL=false

# 完全串行模式
# - 所有本地模型请求逐个执行
# - LLM 全部完成后再执行 Image
LOCAL_MODEL_CROSS_TYPE_SEQUENTIAL=true
```

**适用场景**:
- GPU 内存有限,多个模型同时加载会 OOM
- CPU 核心有限,并行计算反而更慢
- 希望优先保证稳定性而非吞吐量

### 4. 一键启动

```bash
./start.sh
```

脚本会自动完成：
- 创建 Python 虚拟环境 (`.venv`)
- 安装 Python 依赖
- 安装 Remotion 依赖
- 启动后端服务 (端口 5481)
- 启动前端服务 (端口 5480)

启动完成后访问：**http://localhost:5480**

### 5. 停止服务

```bash
./stop.sh
```

## 配置说明

### 选择 AI 服务提供商

编辑 `configs/model_state.json` 切换本地/云端服务：

```json
{
  "llm_provider": "ollama",      // 可选: "ollama" | "volcano"
  "asr_provider": "qwen",        // 可选: "qwen" | "funasr" | "volcano"
  "image_provider": "comfyui"    // 可选: "comfyui" | "volcano"
}
```

**本地模式** (无需联网，免费):
- LLM: Ollama + Qwen/Gemma 等本地模型
- ASR: Qwen-ASR 或 FunASR
- Image: ComfyUI 本地文生图

**云端模式** (需要 API Key，按量付费):
- LLM: 火山引擎豆包大模型
- ASR: 火山引擎语音识别
- Image: 火山引擎图像生成

### ComfyUI 工作流配置

使用 ComfyUI 进行本地图像生成时，需要配置工作流：

1. **在 ComfyUI 中设计好工作流**，点击 **Workflow > Export (API)** 导出 JSON
2. **将工作流文件放入** `configs/comfyui_workflows/`
3. **创建 IO 配置文件**（定义输入输出节点映射）：

```json
// configs/comfyui_workflows/my_workflow_io_config.json
{
  "name": "my_workflow",
  "workflow_file": "my_workflow.json",
  "node_mappings": {
    "prompt_node": "5",
    "size_node": "10",
    "seed_node": "15",
    "output_node": "20"
  }
}
```

4. **在 `.env` 中指定 IO 配置路径**：

```bash
COMFYUI_IO_CONFIG_PATH=configs/comfyui_workflows/my_workflow_io_config.json
```

### 其他配置文件

| 配置文件 | 说明 |
|----------|------|
| `configs/model_state.json` | AI 服务提供商选择（LLM/ASR/Image） |
| `configs/subtitle_style.json` | 字幕样式（字体、颜色、位置） |
| `configs/transition_config.json` | 过场动画配置 |
| `configs/system.json` | 系统参数（端口、超时等） |
| `configs/comfyui_workflows/*.json` | ComfyUI 工作流定义 |
| `configs/comfyui_workflows/*_io_config.json` | ComfyUI 工作流输入输出配置 |

## 使用流程

### 1. 上传视频

在前端页面上传 MP4 视频文件，支持多选。

### 2. 输入文案（可选）

粘贴原始口播文案，用于提高 ASR 识别准确率。

### 3. 启动任务

点击"开始处理"，系统自动执行：

```
视频上传
    ↓
音频提取 (FFmpeg)
    ↓
语音识别 (ASR) → 生成字幕文本
    ↓
LLM 文本校正 → 标记错误/语气词/重复
    ↓
段落分段排序 → 按文案逻辑重组
    ↓
字幕对齐 → 生成时间轴
    ↓
LLM 剪辑决策 → 决定保留/删除片段
    ↓
片段合并 → 按章节组织
    ↓
封面生成 (可选)
    ↓
生成 Remotion 配置
    ↓
视频渲染 (Remotion)
    ↓
导出成片
```

### 4. 预览与下载

任务完成后，在前端预览最终视频并下载。

## 项目结构

```
ai_video_editor/
├── backend/              # Python FastAPI 后端
│   ├── app/
│   │   ├── main.py       # FastAPI 入口
│   │   ├── api/          # API 路由
│   │   ├── services/     # 业务服务
│   │   │   ├── asr/      # ASR 服务 (多提供商)
│   │   │   ├── llm/      # LLM 服务 (多提供商)
│   │   │   ├── text2image/  # 文生图服务
│   │   │   └── text2video/  # 文生视频服务
│   │   └── core/         # 核心配置
│   └── requirements.txt
│
├── frontend/             # 前端页面
│   ├── index.html        # 主页面
│   └── static/           # JS/CSS 资源
│
├── remotion/             # Remotion 视频渲染服务
│   ├── src/              # React 组件
│   └── package.json
│
├── configs/              # 配置文件
│   ├── model_state.json  # 当前使用的模型
│   ├── subtitle_style.json
│   └── system.json
│
├── prompts/              # LLM Prompt 模板
│   ├── correction_prompt.json
│   ├── clipping_prompt.json
│   └── chapter_prompt.json
│
├── data/                 # 任务数据存储
├── start.sh              # 一键启动脚本
├── stop.sh               # 停止服务脚本
└── .env                  # 环境变量配置
```

## API 接口

### 提交任务

```bash
curl -X POST "http://localhost:5481/api/tasks" \
  -H "Content-Type: multipart/form-data" \
  -F "videos=@video1.mp4" \
  -F "videos=@video2.mp4" \
  -F "script=原始文案内容"
```

### 查询任务状态

```bash
curl "http://localhost:5481/api/tasks/{task_id}"
```

### 获取结果

```bash
curl "http://localhost:5481/api/tasks/{task_id}/result" \
  --output output.mp4
```

## 常见问题

### Q: 本地模型和云端模型哪个更好？

**本地模型** (Ollama + Qwen-ASR):
- 优点：无需联网、免费、数据隐私
- 缺点：需要较高配置、速度较慢

**云端模型** (火山引擎):
- 优点：速度快、效果稳定
- 缺点：需要 API Key、产生费用

### Q: 如何切换模型提供商？

1. 编辑 `configs/model_state.json` 修改 provider
2. 确保 `.env` 中对应提供商的配置正确
3. 重启服务生效

### Q: 任务失败如何排查？

查看日志文件：
- 后端日志：`runtime/logs/backend.log`
- 任务详情：`data/tasks/{task_id}/status.json`

### Q: 支持哪些视频格式？

目前仅支持 MP4 格式（H.264 编码）。

## 开发文档

- [架构设计](./docs/architecture.md)
- [数据结构](./docs/data_structure.md)
- [配置说明](./docs/config_structure.md)
- [Prompt 设计](./docs/prompt_design.md)
- [项目结构](./docs/project_structure.md)

## 许可证

MIT License

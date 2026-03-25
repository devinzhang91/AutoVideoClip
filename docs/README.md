# AI视频编辑器 - 实现方案文档

## 项目概述

一个基于AI的视频自动剪辑工具，通过ASR、LLM和Remotion实现从原始视频到成片的自动化流程。

## 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | React + TypeScript |
| 后端 | Python + FastAPI |
| 视频渲染 | Remotion (Node.js) |
| ASR | FunASR (阿里) |
| LLM | Ollama (本地) / OpenAI接口兼容 |
| 视频处理 | FFmpeg |

## 核心特性

1. **多视频支持**：支持上传多个MP4视频，自动排序
2. **智能ASR**：使用FunASR进行中英文语音识别，带时间戳
3. **AI校正**：LLM校正识别错误，标记语气词和重复
4. **智能剪辑**：基于标记自动决策保留/删除内容
5. **停顿检测**：自动检测明显停顿并分割片段，支持自定义阈值
6. **安全时间**：剪辑时预留前后缓冲时间，确保过渡自然
7. **章节分段**：自动设计3-5个章节，生成过场动画
8. **样式配置**：字幕样式、过场动画可配置
9. **Remotion预览**：前端实时预览剪辑效果

## 文档索引

| 文档 | 内容 |
|------|------|
| [architecture.md](./architecture.md) | 系统架构设计 |
| [data_structure.md](./data_structure.md) | 核心数据结构 |
| [config_structure.md](./config_structure.md) | 配置文件结构 |
| [prompt_design.md](./prompt_design.md) | LLM Prompt设计 |
| [remotion_service.md](./remotion_service.md) | Remotion服务设计 |
| [workflow.md](./workflow.md) | 完整处理流程 |
| [project_structure.md](./project_structure.md) | 项目目录结构 |
| [verification_checklist.md](./verification_checklist.md) | 待确认问题清单 |

## 快速理解

### 数据处理流程

```
用户上传视频+文案
    ↓
提取音频 → FunASR识别
    ↓
LLM校正（标记错误、语气词、重复）
    ↓
LLM剪辑决策（生成精确时间戳）
    ↓
ffmpeg剪辑 + 字幕生成
    ↓
LLM分段设计（3-5个章节）
    ↓
生成Remotion配置
    ↓
Remotion渲染最终视频
```

### 关键设计

1. **多视频标记**：使用 `video_index` 贯穿整个流程，支持视频重排序
2. **Prompt独立**：所有LLM Prompt存为JSON文件，便于调试
3. **配置外置**：字幕样式、过场动画配置独立成JSON
4. **数据可追溯**：每个步骤的输出都保存为JSON，便于排查问题

## 项目状态

当前状态：**方案设计完成，待确认细节**

下一步：
1. 用户确认 [verification_checklist.md](./verification_checklist.md) 中的问题
2. 根据确认结果调整方案
3. 开始编码实现


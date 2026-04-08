# Configuration Guide

This document explains how to configure AI models and manage sensitive information securely.

## Overview

AI Video Editor loads configuration **directly from environment variables** (set via `.env` file). This means:

- ✅ No JSON files contain sensitive information
- ✅ API keys exist only in `.env` file
- ✅ Configuration changes only require editing `.env` and restarting

## File Structure

```
├── .env                          # Environment variables (NOT committed)
├── .gitignore                    # Ignores .env and model_state.json
├── configs/
│   ├── model_state.json          # Active provider state (runtime generated)
│   ├── subtitle_style.json       # Subtitle styling configuration
│   ├── transition_config.json    # Transition animation configuration
│   └── comfyui_workflows/        # ComfyUI workflow definitions
└── docs/
    └── CONFIGURATION.md          # This file
```

## Quick Setup

### 1. The `.env` file already exists

The `.env` file has been created with sensible defaults. Edit it to customize:

```bash
# Edit the file
open .env
```

### 2. Current Configuration (Local Models)

Current default configuration uses **local models only**:

| Service | Provider | Status |
|---------|----------|--------|
| LLM | Ollama (本地) | ✅ 已配置 |
| ASR | Qwen (本地) | ✅ 已配置 |
| Image Gen | ComfyUI (本地) | ✅ 已配置 (可选) |
| Image Gen | Volcano (火山) | ⏸️ 未配置 (可选) |
| Video Gen | Volcano (火山) | ⏸️ 未配置 (可选) |

### 3. To Enable Cloud Services

Uncomment and fill in the 火山引擎 configuration in `.env`:

```bash
# 取消注释并填入你的 API key
VOLCANO_API_KEY=your_actual_api_key_here
VOLCANO_ASR_APP_KEY=your_asr_app_key_here
VOLCANO_ASR_ACCESS_KEY=your_asr_access_key_here
```

Then switch providers in the application or edit `configs/model_state.json`:

```json
{
  "llm_provider": "volcano",
  "asr_provider": "volcano",
  "image_provider": "volcano"
}
```

## Environment Variable Reference

### LLM Configuration

| Variable | Default | Required For | Description |
|----------|---------|--------------|-------------|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama | Ollama server URL |
| `OLLAMA_API_KEY` | `ollama` | Ollama | API key (usually not needed) |
| `OLLAMA_MODEL` | `qwen2.5:14b` | Ollama | Model name |
| `VOLCANO_API_KEY` | - | Volcano | 火山引擎 API key |
| `VOLCANO_BASE_URL` | `https://ark.cn-beijing.volces.com/api/v3` | Volcano | API base URL |
| `VOLCANO_LLM_MODEL` | `doubao-seed-2-0-lite-260215` | Volcano | LLM model ID |

### ASR Configuration

| Variable | Default | Required For | Description |
|----------|---------|--------------|-------------|
| `QWER_ASR_MODEL_PATH` | `/path/to/Qwen3-ASR-0.6B` | Qwen | ASR model path |
| `QWER_ALIGNER_MODEL_PATH` | `/path/to/Qwen3-ForcedAligner-0.6B` | Qwen | ForcedAligner model path |
| `VOLCANO_ASR_APP_KEY` | - | Volcano | ASR application key |
| `VOLCANO_ASR_ACCESS_KEY` | - | Volcano | ASR access key |
| `VOLCANO_ASR_RESOURCE_ID` | `volc.bigasr.sauc.duration` | Volcano | Resource ID |
| `VOLCANO_ASR_WS_URL` | (WebSocket URL) | Volcano | WebSocket endpoint |

### Image/Video Generation

| Variable | Default | Description |
|----------|---------|-------------|
| `VOLCANO_IMAGE_MODEL` | `doubao-seedream-4-5-251128` | Image generation model |
| `VOLCANO_VIDEO_MODEL` | `doubao-seedance-1-5-pro-251215` | Video generation model |
| `IMAGE_SIZE` | `2K` | Image size: `2K` (1536x2730), `1080x1920`, or `WxH` format |

### ComfyUI Configuration (Local Image Generation)

| Variable | Default | Description |
|----------|---------|-------------|
| `COMFYUI_BASE_URL` | `http://127.0.0.1:8000` | ComfyUI server URL |
| `COMFYUI_IO_CONFIG_PATH` | `configs/comfyui_workflows/...json` | Workflow IO config path |

ComfyUI allows using custom workflows for image generation:

1. Design your workflow in ComfyUI, then **Export (API)**
2. Place the workflow JSON in `configs/comfyui_workflows/`
3. Create an IO config file mapping node IDs:

```json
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

### Concurrency Control (Local Models)

When using local models (Ollama, ComfyUI, Qwen-ASR), concurrent requests can cause timeouts due to limited compute resources.

| Variable | Default | Description |
|----------|---------|-------------|
| `LOCAL_MODEL_CROSS_TYPE_SEQUENTIAL` | `false` | Concurrency mode for local models |

**Modes:**

- `false` (default): Same-type sequential, cross-type parallel
  - LLM requests execute one by one
  - ASR requests execute one by one
  - Image requests execute one by one
  - But LLM and Image can run simultaneously

- `true`: Full sequential mode
  - All local model requests execute sequentially
  - LLM completes before Image starts
  - Use when GPU memory is limited (prevents OOM)

## Switching Providers

### Method 1: Via Web UI

1. Go to Settings → Model Configuration
2. Select the desired provider
3. Click Save

### Method 2: Edit State File

Edit `configs/model_state.json`:

```json
{
  "llm_provider": "ollama",
  "asr_provider": "qwen",
  "image_provider": "comfyui"
}
```

Valid values:
- `llm_provider`: `ollama` or `volcano`
- `asr_provider`: `qwen`, `funasr`, or `volcano`
- `image_provider`: `comfyui` or `volcano`

## Security Best Practices

### ⚠️ Never Commit Sensitive Data

Your `.env` file contains API keys and should never be committed:

```bash
# .gitignore (already configured)
.env
.env.local
.env.*.local
```

### What Gets Committed

✅ **Safe to commit:**
- `configs/model_state.json` (only provider names, no keys)
- `.env.example` (template with placeholder values)
- Source code
- ComfyUI workflow files (no credentials)

❌ **Never commit:**
- `.env` (contains real API keys)
- Any file with `API_KEY`, `ACCESS_KEY`, or similar

## Troubleshooting

### "API key not found" errors

Check that:
1. The `.env` file exists in project root
2. The required variables are uncommented and filled in
3. You've restarted the application after editing `.env`

### Provider not switching

Check `configs/model_state.json` exists and has the correct provider name.

### Local model timeouts

If you experience timeouts with local models (Ollama, ComfyUI):

1. Set `LOCAL_MODEL_CROSS_TYPE_SEQUENTIAL=true` in `.env`
2. Restart the application
3. This ensures models don't compete for GPU/CPU resources

### ComfyUI connection errors

1. Ensure ComfyUI is running on the configured port (default 8000)
2. Check `COMFYUI_BASE_URL` matches your ComfyUI server
3. Verify the workflow IO config path is correct

### Want to reset configuration

Delete `configs/model_state.json` and restart - it will recreate with defaults.

# Configuration Guide

This document explains how to configure AI models and manage sensitive information securely.

## Overview

AI Video Editor now loads configuration **directly from environment variables** (set via `.env` file). This means:

- ✅ No JSON files contain sensitive information
- ✅ API keys exist only in `.env` file
- ✅ Configuration changes only require editing `.env` and restarting

## File Structure

```
├── .env                          # Environment variables (NOT committed)
├── .gitignore                    # Ignores .env and model_state.json
├── configs/
│   └── model_state.json          # Active provider state (runtime generated)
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
| Image Gen | Volcano (火山) | ⏸️ 未配置 (注释) |
| Video Gen | Volcano (火山) | ⏸️ 未配置 (注释) |

### 3. To Enable Cloud Services

Uncomment and fill in the火山引擎 configuration in `.env`:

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
  "asr_provider": "volcano"
}
```

## Environment Variable Reference

### LLM Configuration

| Variable | Default | Required For | Description |
|----------|---------|--------------|-------------|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama | Ollama server URL |
| `OLLAMA_API_KEY` | `ollama` | Ollama | API key (usually not needed) |
| `OLLAMA_MODEL` | `gemma4:e4b` | Ollama | Model name |
| `VOLCANO_API_KEY` | - | Volcano | 火山引擎 API key |
| `VOLCANO_BASE_URL` | `https://ark.cn-beijing.volces.com/api/v3` | Volcano | API base URL |
| `VOLCANO_LLM_MODEL` | `doubao-seed-2-0-lite-260215` | Volcano | LLM model ID |

### ASR Configuration

| Variable | Default | Required For | Description |
|----------|---------|--------------|-------------|
| `QWER_ASR_MODEL_PATH` | `/Users/.../Qwen3-ASR-0.6B` | Qwen | ASR model path |
| `QWER_ALIGNER_MODEL_PATH` | `/Users/.../Qwen3-ForcedAligner-0.6B` | Qwen | ForcedAligner model path |
| `VOLCANO_ASR_APP_KEY` | - | Volcano | ASR application key |
| `VOLCANO_ASR_ACCESS_KEY` | - | Volcano | ASR access key |
| `VOLCANO_ASR_RESOURCE_ID` | `volc.bigasr.sauc.duration` | Volcano | Resource ID |
| `VOLCANO_ASR_WS_URL` | (WebSocket URL) | Volcano | WebSocket endpoint |

### Image/Video Generation

| Variable | Default | Description |
|----------|---------|-------------|
| `VOLCANO_IMAGE_MODEL` | `doubao-seedream-4-5-251128` | Image generation model |
| `VOLCANO_VIDEO_MODEL` | `doubao-seedance-1-5-pro-251215` | Video generation model |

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
  "asr_provider": "qwen"
}
```

Valid values:
- `llm_provider`: `ollama` or `volcano`
- `asr_provider`: `qwen` or `volcano`

## Security Best Practices

### ⚠️ Git History Contains API Keys

Your git history previously contained API keys. You should:

1. **Rotate your API keys** at https://console.volcengine.com/
2. **Update `.env`** with the new keys
3. **Restart the application**

### What Gets Committed

✅ **Safe to commit:**
- `configs/model_state.json` (only provider names, no keys)
- `.env.example` (if you want a template)
- Source code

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

### Want to reset configuration

Delete `configs/model_state.json` and restart - it will recreate with defaults.

# 模型配置指南

## 快速开始

所有模型配置现在统一在 `configs/models.json` 中管理。该文件包含 LLM 和 ASR 的完整配置，支持多 Provider 切换和本地/API 混合模式。

```python
from app.core.model_config import ModelConfig
from app.services.llm_service import LLMService
from app.services.asr_service import ASRService

# 加载配置
config = ModelConfig()

# 创建服务
llm = LLMService(config)
asr = ASRService(model_config=config)
```

## 配置文件结构

`configs/models.json` 采用统一结构管理所有模型配置：

```json
{
  "version": "2.0",
  "llm": {
    "active_provider": "volcano",
    "providers": {
      "ollama": { ... },
      "volcano": { ... }
    }
  },
  "asr": {
    "active_provider": "volcano",
    "providers": {
      "qwen": { ... },
      "volcano": { ... }
    }
  },
  "prompt_files": { ... },
  "subtitle_alignment": { ... }
}
```

### 字段说明

| 字段 | 说明 |
|------|------|
| `version` | 配置版本号，当前为 "2.0" |
| `llm.active_provider` | 当前启用的 LLM Provider |
| `llm.providers` | 所有可用的 LLM Provider 配置 |
| `asr.active_provider` | 当前启用的 ASR Provider |
| `asr.providers` | 所有可用的 ASR Provider 配置 |
| `prompt_files` | Prompt 文件路径配置 |
| `subtitle_alignment` | 字幕对齐策略配置 |

## 切换 Provider

### 切换到本地模型

```json
{
  "llm": {
    "active_provider": "ollama"
  },
  "asr": {
    "active_provider": "qwen"
  }
}
```

### 切换到 API

```json
{
  "llm": {
    "active_provider": "volcano"
  },
  "asr": {
    "active_provider": "volcano"
  }
}
```

### 混合模式

```json
{
  "llm": {
    "active_provider": "ollama"
  },
  "asr": {
    "active_provider": "volcano"
  }
}
```

### 通过代码切换 Provider

```python
from app.core.model_config import ModelConfig

config = ModelConfig()

# 切换 LLM Provider
config.set_provider("llm", "ollama")  # 切换到本地 Ollama
config.set_provider("llm", "volcano")  # 切换到火山引擎 API

# 切换 ASR Provider
config.set_provider("asr", "qwen")     # 切换到本地 Qwen ASR
config.set_provider("asr", "volcano")  # 切换到火山引擎 ASR
```

## 配置本地模型路径

### ASR 模型路径

Qwen ASR Provider 支持配置本地模型路径：

```json
{
  "asr": {
    "active_provider": "qwen",
    "providers": {
      "qwen": {
        "enabled": true,
        "model": "paraformer-zh",
        "punc_model": "ct-punc",
        "language": "zh-CN",
        "model_path": "/path/to/Qwen3-ASR-0.6B",
        "forced_aligner_path": "/path/to/Qwen3-ForcedAligner-0.6B",
        "fallback_to_local": false,
        "max_concurrency": 5
      }
    }
  }
}
```

### 路径配置说明

| 字段 | 说明 | 是否必需 |
|------|------|----------|
| `model_path` | ASR 模型本地路径 | 可选，默认从 HuggingFace 下载 |
| `forced_aligner_path` | 强制对齐器模型路径 | 可选，用于时间戳对齐 |
| `fallback_to_local` | 是否启用本地回退 | 可选，默认 false |

### Ollama 配置

```json
{
  "llm": {
    "providers": {
      "ollama": {
        "enabled": true,
        "base_url": "http://localhost:11434/v1",
        "api_key": "ollama",
        "model": "qwen2.5:14b",
        "timeout": 600,
        "max_tokens": 131072,
        "temperature": 0.3
      }
    }
  }
}
```

## 向后兼容

如果 `configs/models.json` 不存在，系统会自动从以下文件迁移：

- `configs/llm_config.json` → LLM 配置
- `configs/system.json` → ASR 配置

迁移完成后，原配置文件保留作为备份，新的统一配置保存在 `configs/models.json`。

## API 参考

### ModelConfig 类

```python
from app.core.model_config import ModelConfig

config = ModelConfig(config_path="configs/models.json")
```

#### 方法列表

| 方法 | 说明 | 返回值 |
|------|------|--------|
| `get_llm_provider()` | 获取当前 LLM provider | `str` (如 "volcano", "ollama") |
| `get_asr_provider()` | 获取当前 ASR provider | `str` (如 "volcano", "qwen") |
| `get_llm_config()` | 获取当前 LLM 配置 | `Dict[str, Any]` |
| `get_asr_config()` | 获取当前 ASR 配置 | `Dict[str, Any]` |
| `set_provider(type, name)` | 切换 provider | `None` |
| `get_full_config()` | 获取完整配置 | `Dict[str, Any]` |
| `reload()` | 从文件重新加载配置 | `None` |

### 使用示例

```python
from app.core.model_config import ModelConfig
from app.services.llm_service import LLMService
from app.services.asr_service import ASRService

# 加载配置
config = ModelConfig()

# 查看当前配置
print(f"LLM Provider: {config.get_llm_provider()}")
print(f"ASR Provider: {config.get_asr_provider()}")

# 获取详细配置
llm_config = config.get_llm_config()
asr_config = config.get_asr_config()

# 创建服务实例
llm = LLMService(config)
asr = ASRService(model_config=config)

# 动态切换 provider
config.set_provider("llm", "ollama")
config.set_provider("asr", "volcano")

# 重新加载配置（如果手动修改了配置文件）
config.reload()
```

## 配置示例

### 纯本地模式

```json
{
  "version": "2.0",
  "llm": {
    "active_provider": "ollama",
    "providers": {
      "ollama": {
        "enabled": true,
        "base_url": "http://localhost:11434/v1",
        "api_key": "ollama",
        "model": "qwen2.5:14b",
        "timeout": 600,
        "max_tokens": 131072,
        "temperature": 0.3
      },
      "volcano": {
        "enabled": false,
        ...
      }
    }
  },
  "asr": {
    "active_provider": "qwen",
    "providers": {
      "qwen": {
        "enabled": true,
        "model": "paraformer-zh",
        "punc_model": "ct-punc",
        "language": "zh-CN",
        "fallback_to_local": false,
        "max_concurrency": 5
      },
      "volcano": {
        "enabled": false,
        ...
      }
    }
  }
}
```

### 纯 API 模式

```json
{
  "version": "2.0",
  "llm": {
    "active_provider": "volcano",
    "providers": {
      "ollama": {
        "enabled": false,
        ...
      },
      "volcano": {
        "enabled": true,
        "api_style": "responses",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "api_key": "your-api-key",
        "model": "doubao-seed-2-0-lite-260215",
        "image_model": "doubao-seedream-4-5-251128",
        "video_model": "doubao-seedance-1-5-pro-251215",
        "timeout": 1200,
        "max_tokens": 131072,
        "thinking": "disabled"
      }
    }
  },
  "asr": {
    "active_provider": "volcano",
    "providers": {
      "qwen": {
        "enabled": false,
        ...
      },
      "volcano": {
        "enabled": true,
        "app_key": "your-app-key",
        "access_key": "your-access-key",
        "resource_id": "volc.bigasr.sauc.duration",
        "ws_url": "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream",
        "segment_duration_ms": 200,
        "verify_ssl": false,
        "max_concurrency": 5,
        "language": "zh-CN"
      }
    }
  }
}
```

### 混合模式

```json
{
  "version": "2.0",
  "llm": {
    "active_provider": "ollama",
    "providers": {
      "ollama": {
        "enabled": true,
        "base_url": "http://localhost:11434/v1",
        "api_key": "ollama",
        "model": "qwen2.5:14b",
        "timeout": 600,
        "max_tokens": 131072,
        "temperature": 0.3
      },
      "volcano": {
        "enabled": false,
        ...
      }
    }
  },
  "asr": {
    "active_provider": "volcano",
    "providers": {
      "qwen": {
        "enabled": false,
        ...
      },
      "volcano": {
        "enabled": true,
        "app_key": "your-app-key",
        "access_key": "your-access-key",
        "resource_id": "volc.bigasr.sauc.duration",
        "ws_url": "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream",
        "segment_duration_ms": 200,
        "verify_ssl": false,
        "max_concurrency": 5,
        "language": "zh-CN"
      }
    }
  }
}
```

## 故障排除

### Config file not found

如果系统提示找不到配置文件，会自动从旧配置迁移：
- 检查 `configs/llm_config.json` 是否存在
- 检查 `configs/system.json` 是否存在
- 迁移后的配置会保存在 `configs/models.json`

### Provider not found

切换 Provider 时如果提示找不到：
- 检查 provider 名称是否正确（LLM: "ollama", "volcano"；ASR: "qwen", "volcano"）
- 检查 `providers` 中是否包含该 provider 的完整配置
- 使用 `config.get_full_config()` 查看完整配置

### Model path error

配置本地模型路径时出错：
- 检查 `model_path` 指定的路径是否存在
- 检查路径是否有读取权限
- 如果路径为空，系统会尝试从 HuggingFace 自动下载

### Provider 切换不生效

如果调用 `set_provider()` 后配置未改变：
- 检查是否有写入 `configs/models.json` 的权限
- 调用 `config.reload()` 重新加载配置
- 检查是否有其他进程正在修改配置文件

### 迁移后的配置不完整

如果自动迁移后的配置缺少某些字段：
- 手动编辑 `configs/models.json` 补充缺失的配置
- 或删除 `configs/models.json` 让系统重新迁移
- 检查原配置文件 `llm_config.json` 和 `system.json` 是否完整

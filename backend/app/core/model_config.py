"""Model configuration management class.

This module provides unified configuration management for all AI models (LLM + ASR).
Configuration is loaded directly from environment variables (set via .env file).
Sensitive information like API keys never exist in JSON files.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv


class ModelConfig:
    """Unified model configuration manager.

    Manages LLM and ASR provider configurations with support for:
    - Loading from environment variables (.env file)
    - Provider switching and persistence (saved to state file)
    - No sensitive data in JSON files
    """

    # Paths
    DEFAULT_STATE_PATH = Path("configs/model_state.json")
    ENV_PATH = Path(".env")

    # Provider name mappings for normalization
    PROVIDER_ALIASES = {
        "volcano_llm": "volcano",
        "volcano_asr": "volcano",
    }

    def __init__(self, state_path: Optional[str] = None):
        """Initialize ModelConfig.

        Args:
            state_path: Optional path to state file. Defaults to configs/model_state.json
        """
        self.state_path = Path(state_path) if state_path else self.DEFAULT_STATE_PATH

        # Load .env file if it exists
        if self.ENV_PATH.exists():
            load_dotenv(self.ENV_PATH, override=True)

        # Load state (active providers)
        self._state = self._load_state()

    def _load_state(self) -> Dict[str, str]:
        """Load provider state from file."""
        if self.state_path.exists():
            with open(self.state_path, "r", encoding="utf-8") as f:
                return json.load(f)
        return {
            "llm_provider": "ollama",
            "asr_provider": "qwen",
        }

    def _save_state(self) -> None:
        """Save provider state to file."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(self._state, f, indent=2, ensure_ascii=False)

    def _normalize_provider_name(self, provider: str) -> str:
        """Normalize provider name (e.g., volcano_llm -> volcano)."""
        return self.PROVIDER_ALIASES.get(provider, provider)

    def _get_env(self, key: str, default: str = "") -> str:
        """Get environment variable value."""
        return os.environ.get(key, default)

    def get_llm_config(self) -> Dict[str, Any]:
        """Get active LLM provider configuration.

        Returns:
            Dict containing the active LLM provider's configuration
        """
        provider = self.get_llm_provider()

        if provider == "ollama":
            return {
                "enabled": True,
                "base_url": self._get_env("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
                "api_key": self._get_env("OLLAMA_API_KEY", "ollama"),
                "model": self._get_env("OLLAMA_MODEL", "gemma4:e4b"),
                "timeout": 600,
                "max_tokens": 131072,
                "temperature": 0.3,
            }
        elif provider == "volcano":
            return {
                "enabled": True,
                "api_style": "responses",
                "base_url": self._get_env("VOLCANO_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
                "api_key": self._get_env("VOLCANO_API_KEY", ""),
                "model": self._get_env("VOLCANO_LLM_MODEL", "doubao-seed-2-0-lite-260215"),
                "timeout": 1200,
                "max_tokens": 131072,
                "thinking": "disabled",
            }
        return {}

    def get_asr_config(self) -> Dict[str, Any]:
        """Get active ASR provider configuration.

        Returns:
            Dict containing the active ASR provider's configuration
        """
        provider = self.get_asr_provider()

        if provider == "qwen":
            return {
                "enabled": True,
                "model_path": self._get_env("QWER_ASR_MODEL_PATH", "/Users/zhangyoujin/Documents/GitHub/Qwen3-ASR-0.6B"),
                "forced_aligner_path": self._get_env("QWER_ALIGNER_MODEL_PATH", "/Users/zhangyoujin/Documents/GitHub/Qwen3-ForcedAligner-0.6B"),
                "device": "auto",
                "batch_size": 16,
            }
        elif provider == "volcano":
            return {
                "enabled": True,
                "app_key": self._get_env("VOLCANO_ASR_APP_KEY", ""),
                "access_key": self._get_env("VOLCANO_ASR_ACCESS_KEY", ""),
                "resource_id": self._get_env("VOLCANO_ASR_RESOURCE_ID", "volc.bigasr.sauc.duration"),
                "ws_url": self._get_env("VOLCANO_ASR_WS_URL", "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"),
                "segment_duration_ms": 200,
                "verify_ssl": False,
                "request_options": {
                    "model_name": "bigmodel",
                    "enable_itn": True,
                    "enable_punc": True,
                    "enable_ddc": True,
                    "show_utterances": True,
                    "enable_nonstream": False,
                },
                "max_concurrency": 5,
                "language": "zh-CN",
            }
        return {}

    def get_image_config(self) -> Dict[str, Any]:
        """Get active image generation provider configuration."""
        return {
            "enabled": True,
            "api_key": self._get_env("VOLCANO_API_KEY", ""),
            "base_url": self._get_env("VOLCANO_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
            "model": self._get_env("VOLCANO_IMAGE_MODEL", "doubao-seedream-4-5-251128"),
            "endpoint": "/images/generations",
        }

    def get_video_config(self) -> Dict[str, Any]:
        """Get active video generation provider configuration."""
        return {
            "enabled": True,
            "api_key": self._get_env("VOLCANO_API_KEY", ""),
            "base_url": self._get_env("VOLCANO_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
            "model": self._get_env("VOLCANO_VIDEO_MODEL", "doubao-seedance-1-5-pro-251215"),
            "endpoint": "/contents/generations/tasks",
        }

    def get_llm_provider(self) -> str:
        """Get current LLM provider name.

        Returns:
            String name of the active LLM provider (e.g., "ollama", "volcano")
        """
        return self._state.get("llm_provider", "ollama")

    def get_asr_provider(self) -> str:
        """Get current ASR provider name.

        Returns:
            String name of the active ASR provider (e.g., "qwen", "volcano")
        """
        return self._state.get("asr_provider", "qwen")

    def set_provider(self, model_type: str, provider: str) -> None:
        """Switch provider and save state.

        Args:
            model_type: Either "llm" or "asr"
            provider: Provider name to switch to

        Raises:
            ValueError: If model_type is invalid or provider doesn't exist
        """
        if model_type not in ("llm", "asr"):
            raise ValueError(f"Invalid model_type: {model_type}. Must be 'llm' or 'asr'")

        # Normalize provider name
        provider = self._normalize_provider_name(provider)

        # Validate provider
        valid_providers = {
            "llm": ["ollama", "volcano"],
            "asr": ["qwen", "volcano"],
        }
        if provider not in valid_providers[model_type]:
            raise ValueError(f"Unknown {model_type} provider: {provider}. "
                           f"Available: {valid_providers[model_type]}")

        # Update state
        self._state[f"{model_type}_provider"] = provider
        self._save_state()

    def get_full_config(self) -> Dict[str, Any]:
        """Get complete configuration dictionary.

        Returns:
            Dict containing all configuration
        """
        return {
            "version": "2.0",
            "llm": {
                "active_provider": self.get_llm_provider(),
                "providers": {
                    "ollama": self._get_llm_ollama_config(),
                    "volcano": self._get_llm_volcano_config(),
                }
            },
            "asr": {
                "active_provider": self.get_asr_provider(),
                "providers": {
                    "qwen": self._get_asr_qwen_config(),
                    "volcano": self._get_asr_volcano_config(),
                }
            },
            "image": {
                "provider": "volcano",
                "providers": {
                    "volcano": self.get_image_config(),
                }
            },
            "video": {
                "provider": "volcano",
                "providers": {
                    "volcano": self.get_video_config(),
                }
            },
        }

    def _get_llm_ollama_config(self) -> Dict[str, Any]:
        """Get Ollama LLM config (for full config export)."""
        return {
            "enabled": self.get_llm_provider() == "ollama",
            "base_url": self._get_env("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
            "api_key": self._get_env("OLLAMA_API_KEY", "ollama"),
            "model": self._get_env("OLLAMA_MODEL", "gemma4:e4b"),
            "timeout": 600,
            "max_tokens": 131072,
            "temperature": 0.3,
        }

    def _get_llm_volcano_config(self) -> Dict[str, Any]:
        """Get Volcano LLM config (for full config export)."""
        return {
            "enabled": self.get_llm_provider() == "volcano",
            "api_style": "responses",
            "base_url": self._get_env("VOLCANO_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
            "api_key": self._get_env("VOLCANO_API_KEY", ""),
            "model": self._get_env("VOLCANO_LLM_MODEL", "doubao-seed-2-0-lite-260215"),
            "timeout": 1200,
            "max_tokens": 131072,
            "thinking": "disabled",
        }

    def _get_asr_qwen_config(self) -> Dict[str, Any]:
        """Get Qwen ASR config (for full config export)."""
        return {
            "enabled": self.get_asr_provider() == "qwen",
            "model_path": self._get_env("QWER_ASR_MODEL_PATH", "/Users/zhangyoujin/Documents/GitHub/Qwen3-ASR-0.6B"),
            "forced_aligner_path": self._get_env("QWER_ALIGNER_MODEL_PATH", "/Users/zhangyoujin/Documents/GitHub/Qwen3-ForcedAligner-0.6B"),
            "device": "auto",
            "batch_size": 16,
        }

    def _get_asr_volcano_config(self) -> Dict[str, Any]:
        """Get Volcano ASR config (for full config export)."""
        return {
            "enabled": self.get_asr_provider() == "volcano",
            "app_key": self._get_env("VOLCANO_ASR_APP_KEY", ""),
            "access_key": self._get_env("VOLCANO_ASR_ACCESS_KEY", ""),
            "resource_id": self._get_env("VOLCANO_ASR_RESOURCE_ID", "volc.bigasr.sauc.duration"),
            "ws_url": self._get_env("VOLCANO_ASR_WS_URL", "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"),
            "segment_duration_ms": 200,
            "verify_ssl": False,
            "request_options": {
                "model_name": "bigmodel",
                "enable_itn": True,
                "enable_punc": True,
                "enable_ddc": True,
                "show_utterances": True,
                "enable_nonstream": False,
            },
            "max_concurrency": 5,
            "language": "zh-CN",
        }

    def reload(self) -> None:
        """Reload configuration from .env file."""
        if self.ENV_PATH.exists():
            load_dotenv(self.ENV_PATH, override=True)
        self._state = self._load_state()

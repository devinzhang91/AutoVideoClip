#!/usr/bin/env python3
"""Tests for ModelConfig configuration management class."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from app.core.model_config import ModelConfig


class TestModelConfig(unittest.TestCase):
    """Test cases for ModelConfig class."""

    def setUp(self):
        """Set up test fixtures."""
        self.test_dir = tempfile.mkdtemp()
        self.config_path = Path(self.test_dir) / "models.json"

        # Create configs subdirectory - legacy configs go here
        self.configs_dir = Path(self.test_dir) / "configs"
        self.configs_dir.mkdir(exist_ok=True)
        self.legacy_llm_path = self.configs_dir / "llm_config.json"
        self.legacy_system_path = self.configs_dir / "system.json"

    def tearDown(self):
        """Clean up test fixtures."""
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _create_test_models_json(self):
        """Create a test models.json file."""
        config = {
            "version": "2.0",
            "llm": {
                "active_provider": "volcano",
                "providers": {
                    "ollama": {
                        "enabled": False,
                        "base_url": "http://localhost:11434/v1",
                        "api_key": "ollama",
                        "model": "qwen2.5:14b",
                        "timeout": 600,
                        "max_tokens": 131072,
                        "temperature": 0.3
                    },
                    "volcano": {
                        "enabled": True,
                        "api_style": "responses",
                        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                        "api_key": "test-api-key",
                        "model": "doubao-seed-2-0-lite-260215",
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
                        "enabled": False,
                        "model": "paraformer-zh",
                        "punc_model": "ct-punc",
                        "language": "zh-CN",
                        "max_concurrency": 5
                    },
                    "volcano": {
                        "enabled": True,
                        "app_key": "test-app-key",
                        "access_key": "test-access-key",
                        "resource_id": "volc.bigasr.sauc.duration",
                        "ws_url": "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream",
                        "segment_duration_ms": 200,
                        "verify_ssl": False,
                        "max_concurrency": 5
                    }
                }
            }
        }
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        return config

    def _create_legacy_llm_config(self):
        """Create a legacy llm_config.json file."""
        config = {
            "version": "1.0",
            "active_provider": "volcano_llm",
            "providers": {
                "ollama": {
                    "enabled": False,
                    "base_url": "http://localhost:11434/v1",
                    "api_key": "ollama",
                    "model": "qwen2.5:14b",
                    "timeout": 600,
                    "max_tokens": 131072,
                    "temperature": 0.3
                },
                "volcano_llm": {
                    "enabled": True,
                    "api_style": "responses",
                    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                    "api_key": "test-volcano-key",
                    "model": "doubao-seed-2-0-lite-260215",
                    "image_model": "doubao-seedream-4-5-251128",
                    "video_model": "doubao-seedance-1-5-pro-251215",
                    "image_generation_endpoint": "/images/generations",
                    "video_generation_task_endpoint": "/contents/generations/tasks",
                    "timeout": 1200,
                    "max_tokens": 131072,
                    "thinking": "disabled"
                },
                "volcano_asr": {
                    "enabled": True,
                    "app_key": "YOUR_VOLCANO_APP_KEY",
                    "access_key": "test-access-key",
                    "resource_id": "volc.bigasr.sauc.duration",
                    "ws_url": "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream",
                    "segment_duration_ms": 200,
                    "verify_ssl": False
                }
            },
            "prompt_files": {
                "correction": "prompts/correction_prompt.json",
                "clipping": "prompts/clipping_prompt.json"
            },
            "subtitle_alignment": {
                "strategy": "C",
                "compare_all": True,
                "low_conf_threshold": 0.72
            }
        }
        with open(self.legacy_llm_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        return config

    def _create_legacy_system_config(self):
        """Create a legacy system.json file."""
        config = {
            "version": "1.0",
            "paths": {
                "data_root": "./data"
            },
            "asr": {
                "provider": "volcano",
                "fallback_to_local": False,
                "max_concurrency": 5,
                "model": "paraformer-zh",
                "punc_model": "ct-punc",
                "language": "zh-CN"
            },
            "llm": {
                "correction_max_concurrency": 5
            }
        }
        with open(self.legacy_system_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        return config

    def test_load_from_models_json(self):
        """Test loading configuration from models.json."""
        self._create_test_models_json()

        config = ModelConfig(str(self.config_path))

        self.assertEqual(config.get_llm_provider(), "volcano")
        self.assertEqual(config.get_asr_provider(), "volcano")

        llm_config = config.get_llm_config()
        self.assertEqual(llm_config["model"], "doubao-seed-2-0-lite-260215")
        self.assertEqual(llm_config["api_key"], "test-api-key")

        asr_config = config.get_asr_config()
        self.assertEqual(asr_config["app_key"], "test-app-key")

    def test_get_full_config(self):
        """Test getting complete configuration."""
        expected_config = self._create_test_models_json()

        config = ModelConfig(str(self.config_path))
        full_config = config.get_full_config()

        self.assertEqual(full_config["version"], "2.0")
        self.assertIn("llm", full_config)
        self.assertIn("asr", full_config)

    def test_provider_switching_llm(self):
        """Test switching LLM provider."""
        self._create_test_models_json()

        config = ModelConfig(str(self.config_path))

        # Initial state
        self.assertEqual(config.get_llm_provider(), "volcano")

        # Switch to ollama
        config.set_provider("llm", "ollama")
        self.assertEqual(config.get_llm_provider(), "ollama")

        # Verify file was saved
        with open(self.config_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["llm"]["active_provider"], "ollama")
        self.assertTrue(saved["llm"]["providers"]["ollama"]["enabled"])
        self.assertFalse(saved["llm"]["providers"]["volcano"]["enabled"])

    def test_provider_switching_asr(self):
        """Test switching ASR provider."""
        self._create_test_models_json()

        config = ModelConfig(str(self.config_path))

        # Initial state
        self.assertEqual(config.get_asr_provider(), "volcano")

        # Switch to qwen
        config.set_provider("asr", "qwen")
        self.assertEqual(config.get_asr_provider(), "qwen")

        # Verify file was saved
        with open(self.config_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["asr"]["active_provider"], "qwen")
        self.assertTrue(saved["asr"]["providers"]["qwen"]["enabled"])
        self.assertFalse(saved["asr"]["providers"]["volcano"]["enabled"])

    def test_invalid_model_type_raises_error(self):
        """Test that invalid model type raises ValueError."""
        self._create_test_models_json()
        config = ModelConfig(str(self.config_path))

        with self.assertRaises(ValueError) as ctx:
            config.set_provider("invalid", "volcano")
        self.assertIn("Invalid model_type", str(ctx.exception))

    def test_invalid_provider_raises_error(self):
        """Test that invalid provider raises ValueError."""
        self._create_test_models_json()
        config = ModelConfig(str(self.config_path))

        with self.assertRaises(ValueError) as ctx:
            config.set_provider("llm", "nonexistent")
        self.assertIn("Unknown llm provider", str(ctx.exception))

    def test_migration_from_legacy_configs(self):
        """Test migration from legacy config files."""
        # Change to test directory so legacy paths resolve correctly
        original_cwd = os.getcwd()
        try:
            os.chdir(self.test_dir)

            self._create_legacy_llm_config()
            self._create_legacy_system_config()

            # Point to non-existent models.json to trigger migration
            models_path = Path(self.test_dir) / "models.json"

            config = ModelConfig(str(models_path))

            # Verify migration worked
            self.assertEqual(config.get_llm_provider(), "volcano")  # normalized from volcano_llm
            self.assertEqual(config.get_asr_provider(), "volcano")

            # Verify config was saved
            self.assertTrue(models_path.exists())

            # Check LLM config migrated correctly
            llm_config = config.get_llm_config()
            self.assertEqual(llm_config["api_key"], "test-volcano-key")
            self.assertEqual(llm_config["model"], "doubao-seed-2-0-lite-260215")

            # Check ASR config migrated correctly
            asr_config = config.get_asr_config()
            self.assertEqual(asr_config["app_key"], "YOUR_VOLCANO_APP_KEY")
            self.assertEqual(asr_config["language"], "zh-CN")

            # Check prompt_files were migrated
            full_config = config.get_full_config()
            self.assertIn("prompt_files", full_config)
            self.assertIn("subtitle_alignment", full_config)

        finally:
            os.chdir(original_cwd)

    def test_provider_name_normalization(self):
        """Test that provider names are normalized (volcano_llm -> volcano)."""
        original_cwd = os.getcwd()
        try:
            os.chdir(self.test_dir)

            # Create legacy config with volcano_llm
            legacy = self._create_legacy_llm_config()
            legacy["active_provider"] = "volcano_llm"
            with open(self.legacy_llm_path, "w", encoding="utf-8") as f:
                json.dump(legacy, f)

            self._create_legacy_system_config()

            models_path = Path(self.test_dir) / "models.json"
            config = ModelConfig(str(models_path))

            # Should be normalized to "volcano"
            self.assertEqual(config.get_llm_provider(), "volcano")

        finally:
            os.chdir(original_cwd)

    def test_reload_config(self):
        """Test reloading configuration from file."""
        self._create_test_models_json()

        config = ModelConfig(str(self.config_path))
        self.assertEqual(config.get_llm_provider(), "volcano")

        # Modify file directly
        with open(self.config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        data["llm"]["active_provider"] = "ollama"
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(data, f)

        # Reload and verify
        config.reload()
        self.assertEqual(config.get_llm_provider(), "ollama")


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""
配置管理服务
用于读取和保存系统配置、prompt模板等
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.config import CONFIG_DIR, PROMPT_DIR, DATA_DIR

logger = logging.getLogger(__name__)


class ConfigService:
    """配置管理服务"""
    
    # 配置文件映射
    CONFIG_FILES = {
        "system": CONFIG_DIR / "system.json",
        "llm": CONFIG_DIR / "llm_config.json",
        "subtitle_style": CONFIG_DIR / "subtitle_style.json",
        "transition": CONFIG_DIR / "transition_config.json",
    }
    
    # Prompt文件映射
    PROMPT_FILES = {
        "correction": PROMPT_DIR / "correction_prompt.json",
        "alignment": PROMPT_DIR / "alignment_prompt.json",
        "chapter": PROMPT_DIR / "chapter_prompt.json",
        "clipping": PROMPT_DIR / "clipping_prompt.json",
    }
    
    @classmethod
    def get_config(cls, config_name: str) -> dict[str, Any]:
        """获取配置文件内容"""
        file_path = cls.CONFIG_FILES.get(config_name)
        if not file_path:
            return {"error": f"Unknown config: {config_name}"}
        
        try:
            if file_path.exists():
                with open(file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            return {}
        except Exception as e:
            logger.error(f"Failed to read config {config_name}: {e}")
            return {"error": str(e)}
    
    @classmethod
    def save_config(cls, config_name: str, data: dict[str, Any]) -> dict[str, Any]:
        """保存配置文件"""
        file_path = cls.CONFIG_FILES.get(config_name)
        if not file_path:
            return {"success": False, "error": f"Unknown config: {config_name}"}
        
        try:
            # 读取现有配置进行合并
            existing = {}
            if file_path.exists():
                with open(file_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            
            # 递归合并配置
            def deep_merge(base: dict, update: dict) -> dict:
                for key, value in update.items():
                    if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                        base[key] = deep_merge(base[key], value)
                    else:
                        base[key] = value
                return base
            
            merged = deep_merge(existing, data)
            
            # 保存回文件
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=2)
            
            logger.info(f"Config saved: {config_name}")
            return {"success": True, "message": "配置保存成功"}
        except Exception as e:
            logger.error(f"Failed to save config {config_name}: {e}")
            return {"success": False, "error": str(e)}
    
    @classmethod
    def get_prompt(cls, prompt_name: str) -> dict[str, Any]:
        """获取prompt模板"""
        file_path = cls.PROMPT_FILES.get(prompt_name)
        if not file_path:
            return {"error": f"Unknown prompt: {prompt_name}"}
        
        try:
            if file_path.exists():
                with open(file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            return {}
        except Exception as e:
            logger.error(f"Failed to read prompt {prompt_name}: {e}")
            return {"error": str(e)}
    
    @classmethod
    def save_prompt(cls, prompt_name: str, data: dict[str, Any]) -> dict[str, Any]:
        """保存prompt模板"""
        file_path = cls.PROMPT_FILES.get(prompt_name)
        if not file_path:
            return {"success": False, "error": f"Unknown prompt: {prompt_name}"}
        
        try:
            # 读取现有prompt进行合并
            existing = {}
            if file_path.exists():
                with open(file_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            
            # 递归合并
            def deep_merge(base: dict, update: dict) -> dict:
                for key, value in update.items():
                    if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                        base[key] = deep_merge(base[key], value)
                    else:
                        base[key] = value
                return base
            
            merged = deep_merge(existing, data)
            
            # 保存回文件
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=2)
            
            logger.info(f"Prompt saved: {prompt_name}")
            return {"success": True, "message": "Prompt保存成功"}
        except Exception as e:
            logger.error(f"Failed to save prompt {prompt_name}: {e}")
            return {"success": False, "error": str(e)}
    
    @classmethod
    def get_all_configs(cls) -> dict[str, Any]:
        """获取所有配置（用于设置界面）"""
        return {
            "system": cls.get_config("system"),
            "prompts": {
                name: cls.get_prompt(name)
                for name in cls.PROMPT_FILES.keys()
            }
        }

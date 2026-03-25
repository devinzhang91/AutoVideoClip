# 配置文件结构

## 1. 字幕样式配置 (configs/subtitle_style.json)

```json
{
  "version": "1.0",
  "default_style": {
    "font_family": "Noto Sans SC",
    "font_size": 48,
    "font_weight": "bold",
    "color": "#FFFFFF",
    "opacity": 1.0,
    "background_color": "transparent",
    "background_opacity": 0.0,
    "stroke": {
      "enabled": true,
      "color": "#000000",
      "width": 2
    },
    "shadow": {
      "enabled": true,
      "color": "#000000",
      "blur": 4,
      "offset_x": 2,
      "offset_y": 2
    },
    "position": {
      "alignment": "bottom_center",
      "y_offset": 80,
      "x_offset": 0
    },
    "text": {
      "max_chars_per_line": 20,
      "line_spacing": 1.5
    }
  },
  "presets": [
    {
      "name": "default",
      "inherits": null,
      "style": {}
    },
    {
      "name": "highlight",
      "inherits": "default",
      "style": {
        "color": "#FFD700",
        "stroke": {
          "color": "#8B0000"
        }
      }
    },
    {
      "name": "minimal",
      "inherits": "default",
      "style": {
        "font_size": 36,
        "stroke": {
          "enabled": false
        },
        "shadow": {
          "enabled": true,
          "blur": 8
        }
      }
    }
  ]
}
```

**说明**：
- `presets` 支持样式预设，可通过名称快速切换
- `inherits` 支持样式继承，减少重复配置

---

## 2. 过场动画配置 (configs/transition_config.json)

```json
{
  "version": "1.0",
  "default_duration": 1.5,
  "types": {
    "fade_in": {
      "name": "淡入",
      "duration_range": [0.3, 1.0],
      "default_duration": 0.5,
      "parameters": {}
    },
    "chapter_card": {
      "name": "章节卡片",
      "duration_range": [1.0, 3.0],
      "default_duration": 1.5,
      "parameters": {
        "backgrounds": ["gradient_blue", "gradient_purple", "gradient_orange", "solid_dark"],
        "title_animations": ["fade_in", "slide_from_bottom", "scale_up", "typewriter"],
        "subtitle_animations": ["fade_in", "slide_from_left", "slide_from_right"]
      }
    },
    "slide_transition": {
      "name": "滑动过渡",
      "duration_range": [0.5, 1.5],
      "default_duration": 0.8,
      "parameters": {
        "directions": ["left", "right", "up", "down"]
      }
    }
  },
  "presets": [
    {
      "name": "standard",
      "first_chapter": {
        "type": "fade_in",
        "duration": 0.5,
        "animation": "fade_in"
      },
      "other_chapters": {
        "type": "chapter_card",
        "duration": 1.5,
        "title_animation": "scale_up",
        "background": "gradient_blue"
      }
    },
    {
      "name": "minimal",
      "first_chapter": {
        "type": "fade_in",
        "duration": 0.3,
        "animation": "fade_in"
      },
      "other_chapters": {
        "type": "chapter_card",
        "duration": 1.0,
        "title_animation": "fade_in",
        "background": "solid_dark"
      }
    }
  ]
}
```

---

## 3. LLM配置 (configs/llm_config.json)

```json
{
  "version": "1.0",
  "providers": {
    "ollama": {
      "enabled": true,
      "base_url": "http://localhost:11434/v1",
      "model": "qwen2.5:14b",
      "timeout": 120,
      "max_tokens": 4096,
      "temperature": 0.3
    },
    "volcano_asr": {
      "enabled": false,
      "app_id": "",
      "access_token": ""
    }
  },
  "prompt_files": {
    "correction": "prompts/correction_prompt.json",
    "clipping": "prompts/clipping_prompt.json",
    "chapter": "prompts/chapter_prompt.json"
  }
}
```

---

## 4. 系统配置 (configs/system.json)

```json
{
  "version": "1.0",
  "paths": {
    "data_root": "./data",
    "temp_root": "./temp",
    "output_root": "./output"
  },
  "video": {
    "supported_formats": ["mp4"],
    "default_resolution": [1920, 1080],
    "default_fps": 30,
    "default_codec": "libx264",
    "default_crf": 18
  },
  "audio": {
    "extract_codec": "aac",
    "extract_sample_rate": 16000,
    "extract_channels": 1
  },
  "asr": {
    "provider": "funasr",
    "model": "paraformer-zh",
    "punc_model": "ct-punc",
    "spk_model": "cam++"
  },
  "remotion": {
    "service_url": "http://localhost:3001",
    "timeout": 300
  },
  "editing": {
    "pause_threshold": 0.8,
    "safety_margin": 0.1,
    "description": "剪辑设置：pause_threshold为停顿检测阈值(秒)，safety_margin为剪辑安全时间(秒)"
  }
}
```

**配置说明**：
- `editing.pause_threshold`: 停顿检测阈值（秒），当两字幕间隔超过此值时视为明显停顿
- `editing.safety_margin`: 剪辑安全时间（秒），剪辑时预留前后片段的缓冲时间


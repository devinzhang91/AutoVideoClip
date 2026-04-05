# 代码重构设计文档

日期: 2026-04-05

## 目标

精简项目代码和结构，删除冗余/过时代码，拆分超大文件，统一接口。

## 主要变更

### 1. 目录结构调整

```
backend/app/
├── api/                    # 不变
├── core/                   # 不变
├── models/                 # 【新增】Pydantic 数据模型
│   ├── __init__.py
│   ├── task.py
│   ├── asr.py
│   ├── clip.py
│   └── remotion.py
├── services/
│   ├── pipeline/           # 【重构】pipeline_service 拆分
│   │   ├── __init__.py
│   │   ├── workflow.py
│   │   ├── remotion_builder.py
│   │   └── constants.py
│   ├── clapperboard/       # 【重构】拆分 1730 行大文件
│   │   ├── __init__.py
│   │   ├── orchestrator.py
│   │   ├── scene_splitter.py
│   │   ├── prompt_builder.py
│   │   ├── image_generator.py
│   │   ├── video_generator.py
│   │   ├── aligner.py
│   │   ├── cover_builder.py
│   │   └── manifest.py
│   ├── vibe/               # 【重构】拆分 vibe_editing_service
│   │   ├── __init__.py
│   │   ├── processor.py
│   │   ├── post_processor.py
│   │   └── fallback.py
│   └── jianying/           # 【移动】jianying_service
│       ├── __init__.py
│       └── service.py
└── utils/                  # 【精简】
    ├── file_manager.py
    ├── json_loader.py
    ├── text_utils.py
    └── time_converter.py
```

### 2. 文件拆分详情

| 原文件 | 行数 | 拆分后 |
|--------|------|--------|
| clapperboard_orchestrator_service.py | 1730 | 7个文件，每文件<350行 |
| pipeline_service.py | 1084 | 3个文件 |
| vibe_editing_service.py | 558 | 3个文件 |

### 3. 兼容层清理

- 删除所有 legacy dict config 支持
- 统一使用 ModelConfig
- 删除 test/ 调试脚本

### 4. 删除/合并文件

- `test/align_debug.py` → 删除
- `test/correction_prompt_debug.py` → 删除
- `test/fix_clipping.py` → 删除
- `utils/prompt_builder.py` → 合并到 services/llm/
- `utils/llm_json_compressor_v2.py` → 合并到 services/llm/

## 预期结果

- 最大文件行数从 1730 降至 <400
- 代码职责更清晰，便于维护
- 删除约 15 个调试脚本文件
- 统一配置接口

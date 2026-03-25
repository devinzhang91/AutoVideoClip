# 项目目录结构

```
ai_video_editor/
├── backend/                          # Python FastAPI 后端
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                   # FastAPI入口
│   │   ├── config.py                 # 配置加载
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── routes.py             # API路由
│   │   │   └── models.py             # Pydantic模型
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── task_service.py       # 任务管理服务
│   │   │   ├── audio_service.py      # 音频提取
│   │   │   ├── asr_service.py        # FunASR封装
│   │   │   ├── llm_service.py        # LLM调用封装
│   │   │   ├── ffmpeg_service.py     # ffmpeg剪辑
│   │   │   └── remotion_service.py   # Remotion服务调用
│   │   └── utils/
│   │       ├── __init__.py
│   │       ├── file_manager.py       # 文件管理
│   │       ├── json_loader.py        # JSON加载器
│   │       └── prompt_builder.py     # Prompt构建器
│   ├── requirements.txt
│   └── run.py
│
├── frontend/                         # React 前端
│   ├── public/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── index.tsx
│   │   ├── components/
│   │   │   ├── UploadForm.tsx        # 上传表单
│   │   │   ├── ScriptInput.tsx       # 文案输入
│   │   │   ├── ProgressBar.tsx       # 进度条
│   │   │   ├── VideoPreview.tsx      # 视频预览（集成Remotion Player）
│   │   │   └── ResultPanel.tsx       # 结果展示
│   │   ├── hooks/
│   │   │   └── useTask.ts            # 任务状态管理
│   │   └── utils/
│   │       └── api.ts                # API调用
│   ├── package.json
│   └── tsconfig.json
│
├── remotion/                         # Remotion Node.js 服务
│   ├── src/
│   │   ├── index.tsx                 # 入口
│   │   ├── Root.tsx                  # Remotion Root
│   │   ├── api/
│   │   │   ├── server.ts             # Express服务
│   │   │   └── render.ts             # 渲染逻辑
│   │   ├── components/
│   │   │   ├── VideoEditor.tsx       # 主编辑器
│   │   │   ├── VideoTrack.tsx        # 视频轨道
│   │   │   ├── SubtitleTrack.tsx     # 字幕轨道
│   │   │   └── transitions/
│   │   │       ├── FadeIn.tsx
│   │   │       ├── ChapterCard.tsx
│   │   │       └── index.ts
│   │   ├── hooks/
│   │   ├── types/
│   │   │   └── index.ts
│   │   └── utils/
│   ├── public/
│   │   └── fonts/                    # 中文字体
│   ├── package.json
│   └── tsconfig.json
│
├── prompts/                          # LLM Prompt模板（独立JSON）
│   ├── correction_prompt.json        # ASR校正Prompt
│   ├── clipping_prompt.json          # 剪辑决策Prompt
│   └── chapter_prompt.json           # 分段设计Prompt
│
├── configs/                          # 配置文件
│   ├── subtitle_style.json           # 字幕样式
│   ├── transition_config.json        # 过场动画配置
│   ├── llm_config.json               # LLM配置
│   └── system.json                   # 系统配置
│
├── data/                             # 数据存储（运行时生成）
│   └── tasks/
│       └── {task_id}/
│           ├── config.json
│           ├── status.json
│           ├── original_videos/
│           ├── audio/
│           ├── asr_results.json
│           ├── llm_correction.json
│           ├── llm_clipping.json
│           ├── segments/
│           ├── subtitles/
│           ├── llm_chapters.json
│           ├── remotion_input.json
│           └── output/
│
├── docs/                             # 文档
│   ├── architecture.md               # 架构设计
│   ├── data_structure.md             # 数据结构
│   ├── config_structure.md           # 配置结构
│   ├── prompt_design.md              # Prompt设计
│   ├── remotion_service.md           # Remotion服务
│   ├── workflow.md                   # 处理流程
│   └── project_structure.md          # 本文件
│
├── temp/                             # 临时文件（可清理）
├── output/                           # 最终输出（可配置）
├── README.md
└── .gitignore
```


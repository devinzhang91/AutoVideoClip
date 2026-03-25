# 数据结构设计

## 1. 任务配置 (config.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "created_at": "2024-03-14T12:00:00Z",
  "script": "这里是用户填写的视频文案...",
  "videos": [
    {
      "index": 0,
      "filename": "video_0.mp4",
      "original_path": "original_videos/video_0.mp4",
      "duration": 125.5
    },
    {
      "index": 1,
      "filename": "video_1.mp4",
      "original_path": "original_videos/video_1.mp4",
      "duration": 89.3
    }
  ],
  "smart_editing_strategy": "none",
  "vibe_mode": false,
  "enable_chapters": true,
  "pause_threshold": 0.8,
  "safety_margin": 0.1
}
```

**关键设计**：
- `index` 作为视频的唯一标识，贯穿整个流程
- `pause_threshold`: 停顿检测阈值（秒），默认0.8秒
- `safety_margin`: 剪辑安全时间（秒），默认0.1秒

---

## 2. ASR结果 (asr_results.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "generated_at": "2024-03-14T12:01:00Z",
  "total_segments": 45,
  "segments": [
    {
      "id": "seg_0",
      "video_index": 0,
      "start_time": 0.0,
      "end_time": 3.5,
      "text": "大家好今天我们来介绍一款新产品",
      "confidence": 0.95
    },
    {
      "id": "seg_1",
      "video_index": 0,
      "start_time": 4.0,
      "end_time": 7.2,
      "text": "这个产品啊这个产品真的很不错",
      "confidence": 0.88
    },
    {
      "id": "seg_2",
      "video_index": 1,
      "start_time": 0.5,
      "end_time": 4.0,
      "text": "接下来我们看详细的功能演示",
      "confidence": 0.92
    }
  ]
}
```

**关键设计**：
- 每个segment有全局唯一的 `id`
- `video_index` 标记属于哪个视频
- `start_time`/`end_time` 是该视频内的时间戳

---

## 3. LLM校正结果 (llm_correction.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "corrected_script": "大家好，今天我们来介绍一款新产品。接下来我们看详细的功能演示。",
  "utterances_by_video": [
    {
      "video_index": 0,
      "sentences": [
        {
          "id": "0-0",
          "sentence_index": 0,
          "video_index": 0,
          "original_text": "大家好今天我们来介绍一款新产品",
          "corrected_text": "大家好，今天我们来介绍一款新产品。",
          "marks": [
            {
              "type": "punctuation_added",
              "description": "添加标点",
              "position": [2, 2]
            }
          ]
        },
        {
          "id": "0-1",
          "sentence_index": 1,
          "video_index": 0,
          "original_text": "这个产品啊这个产品真的很不错",
          "corrected_text": "这个产品真的很不错",
          "marks": [
            {
              "type": "filler_word",
              "description": "语气词：啊",
              "position": [4, 5],
              "suggestion": "remove"
            },
            {
              "type": "repetition",
              "description": "重复内容：这个产品",
              "position": [0, 11],
              "suggestion": "remove"
            }
          ]
        }
      ]
    },
    {
      "video_index": 1,
      "sentences": [
        {
          "id": "1-0",
          "sentence_index": 0,
          "video_index": 1,
          "original_text": "接下来我们看详细的功能演示",
          "corrected_text": "接下来我们看详细的功能演示",
          "marks": []
        }
      ]
    }
  ],
  "chapters": []
}
```

**标记类型定义**：
- `filler_word`: 语气词（啊、呃、嗯、那个等）
- `repetition`: 重复内容
- `misrecognition`: 识别错误（需要校正字词）
- `off_topic`: 与文案差异过大的内容
- `punctuation_added`: 添加标点

**关键设计**：
- `position` 使用 `[start, end]` 格式，表示字符位置
- `suggestion` 字段为 LLM 建议的操作（remove/keep/correct）
- `utterances_by_video` 按视频组织句子，包含校正标记
- 不包含时间戳信息（时间戳在 subtitle_alignment.json 中）

---

## 4. 字幕时间轴对齐 (subtitle_alignment.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "generated_at": "2024-03-14T12:02:00Z",
  "strategy": "C",
  "segments": [
    {
      "id": "0-0",
      "video_index": 0,
      "sentence_index": 0,
      "original_text": "大家好今天我们来介绍一款新产品",
      "corrected_text": "大家好，今天我们来介绍一款新产品。",
      "start_time": 0.0,
      "end_time": 3500.0,
      "marks": [
        {
          "type": "punctuation_added",
          "description": "添加标点",
          "position": [2, 2]
        }
      ],
      "alignment_score": 0.98,
      "alignment_source": "hybrid_local",
      "chapter_index": 0
    },
    {
      "id": "0-1",
      "video_index": 0,
      "sentence_index": 1,
      "original_text": "这个产品啊这个产品真的很不错",
      "corrected_text": "这个产品真的很不错",
      "start_time": 4000.0,
      "end_time": 7200.0,
      "marks": [
        {
          "type": "filler_word",
          "description": "语气词：啊",
          "position": [4, 5],
          "suggestion": "remove"
        },
        {
          "type": "repetition",
          "description": "重复内容：这个产品",
          "position": [0, 11],
          "suggestion": "remove"
        }
      ],
      "alignment_score": 0.95,
      "alignment_source": "hybrid_local",
      "chapter_index": 1
    },
    {
      "id": "1-0",
      "video_index": 1,
      "sentence_index": 0,
      "original_text": "接下来我们看详细的功能演示",
      "corrected_text": "接下来我们看详细的功能演示",
      "start_time": 500.0,
      "end_time": 4000.0,
      "marks": [],
      "alignment_score": 0.99,
      "alignment_source": "hybrid_local",
      "chapter_index": 2
    }
  ]
}
```

**关键设计**：
- `segments` 包含完整的时间戳信息（start_time/end_time，单位毫秒）
- `alignment_score`: 对齐置信度分数 (0-1)
- `alignment_source`: 对齐来源 (`local`/`llm`/`hybrid_local`/`hybrid_llm_override`)
- `strategy`: 使用的对齐策略 (A/B/C)
- `chapter_index`: 所属章节索引（由 llm_chapters 步骤添加）
- `pause_before`: 停顿标记（片段合并步骤添加），包含 `gap_ms`（停顿间隔毫秒数）
- 时间戳信息用于后续的剪辑和字幕生成

**对齐策略说明**：
- `A`: 仅使用本地算法对齐（最快，无 LLM 调用）
- `B`: 仅使用 LLM 对齐（精确但慢，调用次数多）
- `C`: 混合模式（推荐，最优效率）
  1. 先使用本地算法对所有片段进行对齐
  2. 识别低置信度片段（`alignment_score < low_conf_threshold`，默认 0.72）
  3. 仅对这些低置信度片段调用 LLM 重新对齐
  4. 合并结果：高置信度用本地结果，低置信度用 LLM 结果
  
**策略 C 优势**：
- 节省时间：大部分片段用本地对齐（毫秒级），只有少量片段需要 LLM（秒级）
- 节省成本：显著减少 LLM API 调用次数
- 质量保证：低置信度片段得到 LLM 精确对齐

**配置参数**（在 `configs/llm_config.json` 中）：
```json
{
  "subtitle_alignment": {
    "strategy": "C",
    "low_conf_threshold": 0.72,
    "compare_all": false
  }
}
```

---

## 5. LLM剪辑决策 (llm_clipping.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "final_script": "大家好，今天我们来介绍一款新产品。这个产品真的很不错。接下来我们看详细的功能演示。",
  "clips": [
    {
      "id": "clip_0",
      "video_index": 0,
      "chapter_index": 0,
      "source_segments": ["seg_0"],
      "time_range": {
        "start": 0.0,
        "end": 3.7
      },
      "text": "大家好，今天我们来介绍一款新产品。",
      "type": "content",
      "reason": "chapter 0, merged 1 sentences"
    },
    {
      "id": "clip_1",
      "video_index": 0,
      "chapter_index": 0,
      "source_segments": ["seg_1"],
      "time_range": {
        "start": 6.3,
        "end": 7.4
      },
      "text": "这个产品真的很不错",
      "type": "content",
      "reason": "chapter 0, merged 1 sentences"
    },
    {
      "id": "clip_2",
      "video_index": 1,
      "chapter_index": 1,
      "source_segments": ["seg_2"],
      "time_range": {
        "start": 0.3,
        "end": 4.2
      },
      "text": "接下来我们看详细的功能演示",
      "type": "content",
      "reason": "chapter 1, merged 1 sentences"
    }
  ],
  "removed_content": [
    {
      "source_segments": ["seg_1"],
      "time_range": {
        "video_index": 0,
        "start": 4.0,
        "end": 6.5
      },
      "text": "这个产品啊这个产品",
      "reason": "marked for removal"
    }
  ],
  "merge_config": {
    "padding_ms": 100,
    "pause_threshold_ms": 800,
    "safety_margin_ms": 100,
    "by_chapter": true
  }
}
```

**关键设计**：
- `clips` 是按播放顺序排列的
- 每个 clip 包含精确的时间戳（基于校正后的内容调整，已包含安全时间）
- `source_segments` 记录来源，便于追溯
- `chapter_index` 标记所属章节
- `type` 字段为后续扩展预留（如可区分 content/transition/music 等）
- `merge_config` 记录合并时使用的配置参数

**停顿检测相关字段**：
- `merge_config.pause_threshold_ms`: 停顿检测阈值（毫秒）
- `merge_config.safety_margin_ms`: 剪辑安全时间（毫秒）
- 当片段前有明显停顿时，clip的reason会包含停顿信息

---

## 6. 分段设计 (llm_chapters.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "total_chapters": 3,
  "chapters": [
    {
      "index": 0,
      "title": "开场介绍",
      "subtitle": "产品概览",
      "sentence_id": "0-0",
      "transition_type": "fade_in",
      "transition_duration_ms": 500
    },
    {
      "index": 1,
      "title": "产品亮点",
      "subtitle": "核心优势",
      "sentence_id": "0-5",
      "transition_type": "chapter_card",
      "transition_duration_ms": 1500
    },
    {
      "index": 2,
      "title": "功能演示",
      "subtitle": "实操展示",
      "sentence_id": "1-2",
      "transition_type": "chapter_card",
      "transition_duration_ms": 1500
    }
  ],
  "sentence_marks": [
    {
      "sentence_id": "0-0",
      "chapter_index": 0,
      "is_chapter_start": true
    },
    {
      "sentence_id": "0-1",
      "chapter_index": 0,
      "is_chapter_start": false
    },
    {
      "sentence_id": "0-5",
      "chapter_index": 1,
      "is_chapter_start": true
    },
    {
      "sentence_id": "1-2",
      "chapter_index": 2,
      "is_chapter_start": true
    }
  ]
}
```

**关键设计**：
- `sentence_id`: 章节起始位置的句子ID，仅作为位置标记，不代表章节内容范围
- `sentence_marks`: 每个句子的章节标记，通过 `chapter_index` 决定句子属于哪个章节
- 章节内容范围由 `sentence_marks` 中具有相同 `chapter_index` 的所有句子组成
- 视频片段合并时，使用 `sentence_marks` 中的 `chapter_index` 对句子进行分组，而非 `sentence_id` 范围
- 第一个chapter通常是简单的fade_in，后续使用chapter_card

---

## 7. Remotion输入 (remotion_input.json)

```json
{
  "task_id": "task_20240314120000_abc123",
  "composition": {
    "width": 1920,
    "height": 1080,
    "fps": 30,
    "duration_in_frames": 246
  },
  "tracks": {
    "video": [
      {
        "id": "track_video_0",
        "type": "video",
        "src": "/absolute/path/to/segments/clip_0.mp4",
        "start_frame": 0,
        "duration_frames": 105
      },
      {
        "id": "track_video_1",
        "type": "video",
        "src": "/absolute/path/to/segments/clip_1.mp4",
        "start_frame": 105,
        "duration_frames": 21
      },
      {
        "id": "track_video_2",
        "type": "video",
        "src": "/absolute/path/to/segments/clip_2.mp4",
        "start_frame": 126,
        "duration_frames": 105
      }
    ],
    "subtitle": [
      {
        "id": "sub_0",
        "type": "subtitle",
        "text": "大家好，今天我们来介绍一款新产品。",
        "start_frame": 0,
        "duration_frames": 105,
        "style": {
          "font_family": "Noto Sans SC",
          "font_size": 48,
          "color": "#FFFFFF",
          "stroke_color": "#000000",
          "stroke_width": 2,
          "position": "bottom_center",
          "y_offset": 80
        }
      },
      {
        "id": "sub_1",
        "type": "subtitle",
        "text": "这个产品真的很不错。",
        "start_frame": 105,
        "duration_frames": 21,
        "style": {
          "font_family": "Noto Sans SC",
          "font_size": 48,
          "color": "#FFFFFF",
          "stroke_color": "#000000",
          "stroke_width": 2,
          "position": "bottom_center",
          "y_offset": 80
        }
      },
      {
        "id": "sub_2",
        "type": "subtitle",
        "text": "接下来我们看详细的功能演示",
        "start_frame": 126,
        "duration_frames": 105,
        "style": {
          "font_family": "Noto Sans SC",
          "font_size": 48,
          "color": "#FFFFFF",
          "stroke_color": "#000000",
          "stroke_width": 2,
          "position": "bottom_center",
          "y_offset": 80
        }
      }
    ],
    "transitions": [
      {
        "id": "trans_0",
        "type": "chapter_intro",
        "chapter_index": 0,
        "start_frame": 0,
        "duration_frames": 15,
        "config": {
          "title": "开场介绍",
          "subtitle": "产品概览",
          "animation": "fade_in",
          "background": "transparent"
        }
      },
      {
        "id": "trans_1",
        "type": "chapter_card",
        "chapter_index": 1,
        "start_frame": 105,
        "duration_frames": 45,
        "config": {
          "title": "产品亮点",
          "subtitle": "核心优势",
          "animation": "scale_up",
          "background": "gradient_blue"
        }
      },
      {
        "id": "trans_2",
        "type": "chapter_card",
        "chapter_index": 2,
        "start_frame": 126,
        "duration_frames": 45,
        "config": {
          "title": "功能演示",
          "subtitle": "实操展示",
          "animation": "fade_in",
          "background": "gradient_purple"
        }
      }
    ]
  },
  "output": {
    "filename": "final_video.mp4",
    "codec": "h264",
    "crf": 18
  }
}
```

**关键设计**：
- 所有时间转换为 `frames`（基于fps），Remotion使用帧作为时间单位
- `tracks` 分为 video、subtitle、transitions 三层
- 视频片段使用绝对路径（Remotion服务需要能访问到）
- 样式配置完全外置，便于调整


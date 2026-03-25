# Prompt设计思路

## 设计原则

1. **分离模板与数据**：Prompt模板存JSON，运行时动态填充
2. **版本化管理**：支持A/B测试和迭代优化
3. **输出格式严格约束**：使用JSON Schema约束LLM输出
4. **Few-shot示例**：提供示例帮助LLM理解任务

---

## 1. 校正阶段 Prompt (prompts/correction_prompt.json)

```json
{
  "version": "1.0",
  "description": "ASR内容校正与标记",
  "model_requirements": {
    "min_context_length": 8192,
    "recommended": "qwen2.5:14b 或同等能力模型"
  },
  "system_prompt": "你是一位专业的视频内容编辑助手，擅长语音识别结果校正和内容分析。你的任务是：\n1. 对比ASR识别结果与目标文案，找出差异\n2. 校正识别错误的字词、专有名词\n3. 标记语气词、重复内容\n4. 标记与文案差异过大的内容\n\n你必须严格按照指定的JSON格式输出。",
  "user_prompt_template": "## 目标文案\n{script}\n\n## ASR识别结果（按时间顺序）\n{asr_segments}\n\n## 任务说明\n请分析每个ASR片段：\n1. 如有识别错误，提供校正后的文本\n2. 标记语气词（啊、呃、嗯、那个等）\n3. 标记重复内容\n4. 标记与文案无关的内容\n\n## 输出格式要求\n你必须输出一个JSON对象，结构如下：\n{json_schema}\n\n## 注意事项\n- 保持原有segment的id和time_range不变\n- corrected_text应该是流畅的句子\n- marks数组可以为空",
  "json_schema": {
    "type": "object",
    "properties": {
      "corrected_script": {
        "type": "string",
        "description": "整合校正后的完整文案"
      },
      "segments": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "id": {"type": "string"},
            "video_index": {"type": "integer"},
            "original_text": {"type": "string"},
            "corrected_text": {"type": "string"},
            "start_time": {"type": "number"},
            "end_time": {"type": "number"},
            "marks": {
              "type": "array",
              "items": {
                "type": "object",
                "properties": {
                  "type": {
                    "type": "string",
                    "enum": ["filler_word", "repetition", "misrecognition", "off_topic", "punctuation_added"]
                  },
                  "description": {"type": "string"},
                  "position": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 2,
                    "maxItems": 2
                  },
                  "suggestion": {
                    "type": "string",
                    "enum": ["remove", "keep", "correct"]
                  }
                }
              }
            }
          }
        }
      },
      "summary": {
        "type": "object",
        "properties": {
          "total_filler_words": {"type": "integer"},
          "total_repetitions": {"type": "integer"},
          "total_corrections": {"type": "integer"},
          "script_coverage": {"type": "number", "minimum": 0, "maximum": 1}
        }
      }
    }
  },
  "few_shot_examples": [
    {
      "input": {
        "script": "今天介绍一款智能手表。",
        "asr_segments": [
          {"id": "seg_0", "video_index": 0, "start_time": 0, "end_time": 2, "text": "今天介绍一款智能手表"},
          {"id": "seg_1", "video_index": 0, "start_time": 3, "end_time": 5, "text": "它有很多功能"}
        ]
      },
      "output": {
        "corrected_script": "今天介绍一款智能手表。",
        "segments": [
          {
            "id": "seg_0",
            "video_index": 0,
            "original_text": "今天介绍一款智能手表",
            "corrected_text": "今天介绍一款智能手表。",
            "start_time": 0,
            "end_time": 2,
            "marks": [
              {
                "type": "punctuation_added",
                "description": "添加句号",
                "position": [12, 12],
                "suggestion": "correct"
              }
            ]
          },
          {
            "id": "seg_1",
            "video_index": 0,
            "original_text": "它有很多功能",
            "corrected_text": "它有很多功能",
            "start_time": 3,
            "end_time": 5,
            "marks": [
              {
                "type": "off_topic",
                "description": "与目标文案无关的内容",
                "position": [0, 6],
                "suggestion": "remove"
              }
            ]
          }
        ]
      }
    }
  ]
}
```

---

## 2. 剪辑决策 Prompt (prompts/clipping_prompt.json)

```json
{
  "version": "1.0",
  "description": "根据校正结果决定剪辑方案",
  "system_prompt": "你是一位专业的视频剪辑师，擅长根据内容质量决定保留哪些片段。\n\n你的任务是：\n1. 根据校正标记决定保留/删除哪些内容\n2. 对需要保留但包含无效内容（如语气词、重复）的片段，精确定位有效内容的时间范围\n3. 确保最终文案流畅、连贯\n\n注意：多视频场景下，你需要根据文案逻辑确定视频播放顺序。",
  "user_prompt_template": "## 目标文案\n{script}\n\n## 校正后的ASR片段\n{corrected_segments}\n\n## 原始视频信息\n{videos_info}\n\n## 任务说明\n1. 根据校正标记，决定每个segment的整体处理方案：\n   - 保留：完整保留\n   - 剪辑：保留部分内容（需要精确时间戳）\n   - 删除：完全删除\n\n2. 对于需要剪辑的segment，请给出精确的时间范围（秒，保留1位小数）\n\n3. **重要**：如果多个视频的内容需要重新排序以匹配文案逻辑，请在输出中明确标注新的播放顺序\n\n## 输出格式要求\n{json_schema}\n\n## 关键约束\n- 最终输出的clips必须按播放顺序排列\n- 时间戳必须是原始视频中的绝对时间\n- 如果有跳剪（jump cut），需要用多个clips表示",
  "json_schema": {
    "type": "object",
    "properties": {
      "final_script": {
        "type": "string",
        "description": "剪辑后的完整文案"
      },
      "video_order": {
        "type": "array",
        "description": "视频播放顺序（如果有调整）",
        "items": {"type": "integer"}
      },
      "clips": {
        "type": "array",
        "description": "按播放顺序排列的剪辑片段",
        "items": {
          "type": "object",
          "properties": {
            "id": {"type": "string"},
            "video_index": {"type": "integer"},
            "source_segments": {
              "type": "array",
              "items": {"type": "string"}
            },
            "time_range": {
              "type": "object",
              "properties": {
                "start": {"type": "number"},
                "end": {"type": "number"}
              }
            },
            "text": {"type": "string"},
            "type": {
              "type": "string",
              "enum": ["content"]
            },
            "reason": {"type": "string"}
          }
        }
      },
      "removed_content": {
        "type": "array",
        "description": "被删除的内容记录",
        "items": {
          "type": "object",
          "properties": {
            "source_segments": {
              "type": "array",
              "items": {"type": "string"}
            },
            "time_range": {
              "type": "object",
              "properties": {
                "video_index": {"type": "integer"},
                "start": {"type": "number"},
                "end": {"type": "number"}
              }
            },
            "text": {"type": "string"},
            "reason": {"type": "string"}
          }
        }
      }
    }
  }
}
```

---

## 3. 分段设计 Prompt (prompts/chapter_prompt.json)

```json
{
  "version": "1.0",
  "description": "设计视频章节分段",
  "system_prompt": "你是一位资深的视频内容策划师，擅长将内容组织成引人入胜的章节。\n\n你的任务：\n1. 分析剪辑后的文案，找出自然的分段点\n2. 为每个分段设计吸引人的标题和副标题\n3. 确保分段数量在3-5段之间\n4. 每段有明确的主题和适当的时长\n\n分段原则：\n- 开头：引入主题，吸引注意力\n- 中间：核心内容，可以1-3段\n- 结尾：总结或引导行动",
  "user_prompt_template": "## 剪辑后的文案\n{final_script}\n\n## 剪辑片段信息\n{clips_info}\n\n## 分段要求\n1. 将内容分为 3-5 个章节\n2. 每个章节需要：\n   - 主标题（简洁有力，4-8个字）\n   - 副标题（补充说明，可选）\n   - 覆盖的clips范围\n   - 时间范围\n\n3. 第一个章节使用简单的淡入效果\n4. 后续章节使用章节卡片过渡\n\n## 可用的过场动画\n{transition_types}\n\n## 输出格式\n{json_schema}",
  "json_schema": {
    "type": "object",
    "properties": {
      "total_chapters": {
        "type": "integer",
        "minimum": 3,
        "maximum": 5
      },
      "chapters": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "index": {"type": "integer"},
            "title": {
              "type": "string",
              "description": "章节主标题"
            },
            "subtitle": {
              "type": "string",
              "description": "章节副标题（可选）"
            },
            "clips_range": {
              "type": "object",
              "properties": {
                "start_clip": {"type": "string"},
                "end_clip": {"type": "string"}
              }
            },
            "time_range": {
              "type": "object",
              "properties": {
                "start": {"type": "number"},
                "end": {"type": "number"}
              }
            },
            "text": {
              "type": "string",
              "description": "该章节的文案内容"
            },
            "transition_config": {
              "type": "object",
              "properties": {
                "type": {"type": "string"},
                "duration": {"type": "number"},
                "title_animation": {"type": "string"},
                "background": {"type": "string"}
              }
            }
          }
        }
      }
    }
  }
}
```

---

## Prompt调用流程

```
1. 加载Prompt模板（JSON文件）
2. 填充变量：
   - {script} → 用户输入的文案
   - {asr_segments} → ASR结果格式化字符串
   - {json_schema} → 从模板中读取的schema描述
3. 组装 system_prompt + user_prompt
4. 调用LLM API
5. 解析JSON输出（带错误处理和重试）
6. 验证JSON Schema
7. 保存结果到对应JSON文件
```

---

## 需要确认的问题

1. **LLM输出稳定性**：是否需要在Prompt中加入更多约束，确保输出格式一致？
2. **Few-shot示例数量**：目前提供了1个示例，是否需要更多？
3. **温度参数**：校正和剪辑阶段使用较低温度（0.3），分段设计是否需要稍高温度（0.5）以增加创意？


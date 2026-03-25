// ========== 步骤名称映射 ==========
const STEP_NAMES = {
  "created": "任务创建",
  "extract_audio": "音频提取",
  "asr": "语音识别",
  "llm_segment_sorting": "片段排序",
  "llm_correction": "文本校正",
  "subtitle_alignment": "字幕对齐",
  "llm_chapters": "章节分段",
  "chapter_merge": "片段合并",
  "ffmpeg_clip": "视频剪辑",
  "build_remotion": "构建合成配置",
  "generate_remotion_project": "生成预览项目",
  "remotion_render": "渲染输出",
  "completed": "完成",
  "failed": "失败",
  "vibe_editing": "🎵 Vibe剪辑"
};

const STEP_ORDER = [
  "created", "extract_audio", "asr", "llm_segment_sorting", "llm_correction", "subtitle_alignment",
  "llm_chapters", "chapter_merge", "ffmpeg_clip", "build_remotion",
  "generate_remotion_project", "remotion_render", "completed"
];

// 检查步骤是否已完成（步骤8或之后）
function isExportEnabled(currentStep) {
  if (!currentStep) return false;
  const currentIndex = STEP_ORDER.indexOf(currentStep);
  const buildRemotionIndex = STEP_ORDER.indexOf("build_remotion");
  return currentIndex >= buildRemotionIndex;
}

// ========== 状态渲染 ==========

function renderProgressBar(progress) {
  const width = Math.max(0, Math.min(100, progress));
  const color = width >= 100 ? "#10b981" : width < 30 ? "#f59e0b" : "#3b82f6";
  return `<div style="width:100%;height:8px;background:#e5e7eb;border-radius:4px;overflow:hidden;margin-top:4px;">
    <div style="width:${width}%;height:100%;background:${color};transition:width 0.3s ease;border-radius:4px;"></div>
  </div>`;
}

function formatStatus(st) {
  const stepName = STEP_NAMES[st.step] || st.step;
  const statusIcon = st.status === "completed" ? "✅" : st.status === "processing" ? "🔄" : st.status === "failed" ? "❌" : "⏳";
  
  let html = `<div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
    <span style="font-weight:600;color:#1f2937;">${stepName}</span>
    <span style="color:#6b7280;">${statusIcon} ${st.status}</span>
    <span style="color:#3b82f6;font-weight:500;">${st.progress}%</span>
  </div>`;
  
  html += renderProgressBar(st.progress);
  
  if (st.message) {
    html += `<div style="margin-top:6px;padding:6px 10px;background:#f3f4f6;border-radius:6px;font-size:13px;color:#4b5563;">${st.message}</div>`;
  }
  
  return html;
}

// ========== 数据分组 ==========

function groupByVideo(segments) {
  const map = new Map();
  for (const seg of segments || []) {
    const key = Number(seg.video_index ?? -1);
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(seg);
  }
  return [...map.entries()].sort((a, b) => a[0] - b[0]);
}

// ========== ASR 列表渲染 ==========

function renderAsrList(asrResults, container) {
  const segments = asrResults?.segments || [];
  if (!segments.length) {
    container.innerHTML = '<p class="hint">暂无ASR结果</p>';
    return;
  }

  const groups = groupByVideo(segments);
  container.innerHTML = groups.map(([videoIndex, list]) => {
    const rows = list.map((seg, idx) => {
      const startTime = formatTime(seg.start_time);
      const endTime = formatTime(seg.end_time);
      const duration = formatDuration(Number(seg.end_time || 0) - Number(seg.start_time || 0));
      // 交替颜色
      const bgClass = idx % 2 === 0 ? 'asr-item-even' : 'asr-item-odd';
      return `
        <div class="asr-item ${bgClass}">
          <div class="asr-item-header">
            <span class="asr-item-id">${seg.id}</span>
            <span class="asr-item-time">
              <span class="time-badge start">${startTime}</span>
              <span class="time-separator">→</span>
              <span class="time-badge end">${endTime}</span>
              <span class="duration-badge">${duration}</span>
            </span>
          </div>
          <div class="asr-item-text">${escapeHtml(seg.text || "")}</div>
        </div>
      `;
    }).join("");
    return `
      <div class="video-group">
        <div class="video-group-header">
          <span class="video-group-icon">🎬</span>
          <span class="video-group-title">视频 #${videoIndex}</span>
          <span class="video-group-count">${list.length} 条</span>
        </div>
        <div class="asr-list">${rows}</div>
      </div>
    `;
  }).join("");
}

// ========== LLM 校正渲染 ==========

function renderLlmList(correction, alignment, container, options = {}) {
  const showModifiedOnly = Boolean(options.showModifiedOnly);
  const allSegments = alignment?.segments || correction?.segments || [];
  const segments = showModifiedOnly
    ? allSegments.filter(seg => {
        const marks = seg.marks || [];
        // 只检查是否有 remove 标记（不显示 correct 标记）
        const hasRemoveMark = marks.some(m => {
          const type = (m?.type || '').toLowerCase();
          // 排除 type 为 "split" 或 "none" 的标记
          if (type === 'split' || type === 'none') return false;
          const suggestion = (m?.suggestion || '').toLowerCase();
          return suggestion === 'remove';
        });
        const originalText = (seg.original_text || '').trim();
        const correctedText = (seg.corrected_text || '').trim();
        // 文本有实际变化（不只是空格或标点差异）
        const hasTextChange = originalText && correctedText && originalText !== correctedText;
        // 只显示：有删除标记，或有实际文本变化的
        return hasRemoveMark || hasTextChange;
      })
    : allSegments;

  if (!segments.length) {
    container.innerHTML = showModifiedOnly
      ? '<p class="hint">暂无修改项，可切换到“全部显示”查看完整结果</p>'
      : '<p class="hint">暂无LLM校正结果</p>';
    return;
  }

  container.innerHTML = segments.map((seg, idx) => {
    // 过滤掉 type 为 "split" 或 "none" 的标记
    const marks = (seg.marks || [])
      .filter(m => m.type !== "split" && m.type !== "none")
      .map(m => {
        const cls = m.suggestion === "remove" ? "mark-remove" : m.suggestion === "correct" ? "mark-correct" : "mark-keep";
        const icon = m.suggestion === "remove" ? "🗑️" : m.suggestion === "correct" ? "✏️" : "✓";
        return `<span class="mark-tag ${cls}">${icon} ${m.type || "mark"}: ${m.description || ""} → ${m.suggestion}</span>`;
      }).join("");

    const hasRemove = (seg.marks || [])
      .filter(m => m.type !== "split" && m.type !== "none")
      .some(m => m.suggestion === "remove");
    const itemClass = hasRemove ? "llm-item removed" : "llm-item kept";
    const statusBadge = hasRemove 
      ? '<span class="llm-status-badge removed">建议删除</span>' 
      : '<span class="llm-status-badge kept">保留</span>';

    return `
      <div class="${itemClass}">
        <div class="llm-item-header">
          <div class="llm-item-id">
            <span class="id-badge">${seg.id}</span>
            <span class="video-badge">视频 ${seg.video_index}</span>
            ${statusBadge}
          </div>
          <div class="llm-item-time">
            <span class="time-badge start">${formatTime(seg.start_time)}</span>
            <span class="time-separator">→</span>
            <span class="time-badge end">${formatTime(seg.end_time)}</span>
          </div>
        </div>
        <div class="llm-item-body">
          <div class="text-row">
            <span class="text-label original">原文</span>
            <span class="text-content original">${escapeHtml(seg.original_text || "")}</span>
          </div>
          <div class="text-row">
            <span class="text-label corrected">校正</span>
            <span class="text-content corrected">${escapeHtml(seg.corrected_text || "")}</span>
          </div>
          ${marks ? `<div class="marks-row">${marks}</div>` : ''}
        </div>
      </div>
    `;
  }).join("");
}

// ========== 章节渲染 ==========

function renderChapters(artifacts, container) {
  const chapters = artifacts?.llm_chapters?.chapters || artifacts?.result?.chapters || [];
  if (!chapters?.length) {
    container.innerHTML = '<p class="hint">暂无章节信息</p>';
    return;
  }

  // 获取对齐的句子数据
  const alignmentSegments = artifacts?.subtitle_alignment?.segments || [];
  
  // 获取章节句子标记数据（只包含章节边界标记）
  const sentenceMarks = artifacts?.llm_chapters?.sentence_marks || [];
  
  // 构建 sentence_id -> chapter_index 的映射（用于边界标记）
  const chapterBoundaryMap = new Map();
  sentenceMarks.forEach(mark => {
    chapterBoundaryMap.set(mark.sentence_id, {
      chapterIndex: mark.chapter_index,
      isChapterStart: mark.is_chapter_start
    });
  });

  // 构建章节开始点的排序列表，用于推断未标记句子的章节
  const chapterBoundaries = Array.from(chapterBoundaryMap.entries())
    .filter(([_, info]) => info.isChapterStart)
    .sort((a, b) => a[1].chapterIndex - b[1].chapterIndex);

  // 按章节分组句子
  const sentencesByChapter = new Map();
  
  // 首先按 sentence_index 和 video_index 对 segments 排序
  const sortedSegments = [...alignmentSegments].sort((a, b) => {
    const videoDiff = (a.video_index ?? 0) - (b.video_index ?? 0);
    if (videoDiff !== 0) return videoDiff;
    return (a.sentence_index ?? 0) - (b.sentence_index ?? 0);
  });
  
  // 为每个 segment 推断 chapter_index
  let currentChapter = 0;
  sortedSegments.forEach((seg, idx) => {
    const segId = seg.id;
    const boundaryInfo = chapterBoundaryMap.get(segId);
    
    // 如果这是章节边界点，更新当前章节
    if (boundaryInfo && boundaryInfo.isChapterStart) {
      currentChapter = boundaryInfo.chapterIndex;
    }
    
    // 使用显式标记或推断的 chapter_index
    const chapterIndex = boundaryInfo ? boundaryInfo.chapterIndex : currentChapter;
    const isChapterStart = boundaryInfo ? boundaryInfo.isChapterStart : false;
    
    if (!sentencesByChapter.has(chapterIndex)) {
      sentencesByChapter.set(chapterIndex, []);
    }
    sentencesByChapter.get(chapterIndex).push({
      ...seg,
      isChapterStart: isChapterStart
    });
  });

  const colors = ['#0d6e6e', '#1f8f8f', '#2a9d8f', '#264653', '#e76f51', '#f4a261'];

  container.innerHTML = chapters.map((ch, idx) => {
    const start = ch.start_time != null ? formatTime(ch.start_time) : '';
    const end = ch.end_time != null ? formatTime(ch.end_time) : '';
    const title = ch.title || ch.name || `Chapter ${idx + 1}`;
    const subtitle = ch.subtitle || '';
    const desc = ch.description ? `<div class="chapter-desc">${escapeHtml(ch.description)}</div>` : '';
    const accentColor = colors[idx % colors.length];
    
    // 获取该章节的句子列表
    const chapterSentences = sentencesByChapter.get(idx) || [];
    
    // 渲染句子列表
    let sentencesHtml = '';
    if (chapterSentences.length > 0) {
      const sentenceRows = chapterSentences.map((seg, sIdx) => {
        const isStart = seg.isChapterStart;
        const startTime = formatTime(seg.start_time);
        const endTime = formatTime(seg.end_time);
        const text = seg.corrected_text || seg.original_text || seg.text || '';
        
        // 标记章节边界（只标记开始，不标记结束）
        let boundaryMarker = '';
        if (isStart) boundaryMarker = '<span class="chapter-boundary start" title="章节开始">▶</span>';
        
        return `
          <div class="chapter-sentence ${isStart ? 'sentence-start' : ''}">
            <div class="chapter-sentence-header">
              <span class="sentence-id">${seg.id}</span>
              <span class="sentence-time">${startTime} → ${endTime}</span>
              ${boundaryMarker}
            </div>
            <div class="sentence-text">${escapeHtml(text)}</div>
          </div>
        `;
      }).join('');
      
      sentencesHtml = `
        <div class="chapter-sentences">
          <div class="chapter-sentences-header">
            <span class="sentences-count">${chapterSentences.length} 个句子</span>
          </div>
          <div class="chapter-sentences-list">${sentenceRows}</div>
        </div>
      `;
    }
    
    // 时间范围显示
    const timeRange = start && end ? `${start} ~ ${end}` : (start || '');

    return `
      <div class="chapter-item" style="border-left-color: ${accentColor};">
        <div class="chapter-header">
          <span class="chapter-number" style="background: ${accentColor};">${idx + 1}</span>
          <span class="chapter-title">${escapeHtml(title)}</span>
          ${subtitle ? `<span class="chapter-subtitle">${escapeHtml(subtitle)}</span>` : ''}
          <span class="chapter-time">${timeRange}</span>
        </div>
        ${desc}
        ${sentencesHtml}
      </div>
    `;
  }).join('');
}

// ========== 时间格式化工具 ==========

function formatTime(secondsValue) {
  const totalHundredths = Math.max(0, Math.round(Number(secondsValue || 0) * 100));
  const totalSeconds = Math.floor(totalHundredths / 100);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const hundredths = totalHundredths % 100;

  if (hours > 0) {
    return `${hours.toString().padStart(2, '0')}:${minutes.toString().padStart(2, '0')}:${seconds.toString().padStart(2, '0')}.${hundredths.toString().padStart(2, '0')}`;
  }

  return `${minutes.toString().padStart(2, '0')}:${seconds.toString().padStart(2, '0')}.${hundredths.toString().padStart(2, '0')}`;
}

function formatDuration(secondsValue) {
  const seconds = Number(secondsValue || 0).toFixed(1);
  return `${seconds}s`;
}

/**
 * Format milliseconds to MM:SS:MS format
 * @param {number} msValue - Time value in milliseconds
 * @returns {string} Formatted time string
 */
function formatTimeMs(msValue) {
  const ms = Math.max(0, Math.round(Number(msValue || 0)));
  const totalSeconds = Math.floor(ms / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  const milliseconds = ms % 1000;
  return `${minutes.toString().padStart(2, '0')}:${seconds.toString().padStart(2, '0')}:${milliseconds.toString().padStart(3, '0')}`;
}

// ========== 工具函数 ==========

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function buildClapperAssetUrl(taskId, kind, sceneId = "") {
  const base = `http://localhost:5481/api/tasks/${encodeURIComponent(taskId)}/clapperboard`;
  const ts = Date.now();
  if (kind === "cover") {
    return `${base}/cover?t=${ts}`;
  }
  if (kind === "image") {
    return `${base}/scenes/${encodeURIComponent(sceneId)}/image?t=${ts}`;
  }
  if (kind === "video") {
    return `${base}/scenes/${encodeURIComponent(sceneId)}/video?t=${ts}`;
  }
  return "";
}

function renderClapperboard(taskId, artifacts, statusEl, coverEl, listEl) {
  const cb = artifacts?.clapperboard || {};
  const status = cb.status || {};
  const scenes = cb.scenes?.scenes || [];
  const alignItems = cb.scene_alignment?.items || [];
  const imagePromptByScene = new Map((cb.scene_prompts?.items || []).map((x) => [String(x.scene_id), x]));
  const videoPromptByScene = new Map((cb.scene_video_prompts?.items || []).map((x) => [String(x.scene_id), x]));
  const imageByScene = new Map((cb.scene_images?.items || []).map((x) => [String(x.scene_id), x]));
  const videoByScene = new Map((cb.scene_videos?.items || []).map((x) => [String(x.scene_id), x]));
  const alignByScene = new Map(alignItems.map((x) => [String(x.scene_id), x]));
  const cover = cb.cover || {};

  if (statusEl) {
    if (!Object.keys(status).length) {
      statusEl.textContent = "未启用 Clapperboard";
    } else {
      statusEl.textContent = `状态: ${status.state || '-'} | 阶段: ${status.phase || '-'} | 进度: ${status.progress ?? 0}%`;
    }
  }

  if (coverEl) {
    const coverPath = cover.cover_final_path || cover.cover_background_path || "";
    if (coverPath && taskId) {
      const coverUrl = buildClapperAssetUrl(taskId, "cover");
      coverEl.innerHTML = `
        <div class="clapper-cover-preview">
          <img src="${coverUrl}" alt="封面预览" loading="lazy" />
          <div class="hint">${escapeHtml(cover.main_title || '')} / ${escapeHtml(cover.sub_title || '')}</div>
        </div>
      `;
    } else {
      coverEl.textContent = "封面未生成";
    }
  }

  if (!listEl) return;
  if (!scenes.length) {
    listEl.innerHTML = '<p class="hint">暂无分镜中间结果</p>';
    return;
  }

  listEl.innerHTML = scenes.map((scene) => {
    const sceneId = String(scene.scene_id || "");
    const align = alignByScene.get(sceneId) || {};
    const img = imageByScene.get(sceneId) || {};
    const vid = videoByScene.get(sceneId) || {};
    const imgPrompt = imagePromptByScene.get(sceneId) || {};
    const vidPrompt = videoPromptByScene.get(sceneId) || {};
    const startTimeMs = align.start_time != null ? formatTimeMs(align.start_time) : '-';
    const endTimeMs = align.end_time != null ? formatTimeMs(align.end_time) : '-';
    const durationMs = align.duration_ms != null ? `${Math.round(align.duration_ms)}ms` : '-';
    const asrSubs = Array.isArray(align.aligned_asr_subtitles) ? align.aligned_asr_subtitles : [];
    const asrText = (align.aligned_asr_text || asrSubs.map((x) => x.text || '').filter(Boolean).join(' ')).trim();
    const asrRows = asrSubs.slice(0, 5).map((seg) => {
      const s = formatTimeMs(seg.start_time);
      const e = formatTimeMs(seg.end_time);
      return `<div class="hint">[${s} → ${e}] ${escapeHtml(seg.text || '')}</div>`;
    }).join('');
    const imageUrl = taskId && img.image_path ? buildClapperAssetUrl(taskId, "image", sceneId) : "";
    const videoUrl = taskId && vid.video_path ? buildClapperAssetUrl(taskId, "video", sceneId) : "";
    return `
      <div class="llm-item kept" style="margin-bottom:10px;">
        <div class="llm-item-header">
          <div class="llm-item-id">
            <span class="id-badge">${escapeHtml(sceneId)}</span>
            <span class="video-badge">第${scene.index || '-'}镜</span>
          </div>
          <div class="llm-item-time">${startTimeMs} → ${endTimeMs} | ${durationMs}</div>
        </div>
        <div class="llm-item-body">
          <div class="text-row">
            <span class="text-label original">文案</span>
            <span class="text-content clapper-original-text">${escapeHtml(scene.text || '')}</span>
          </div>
          <div class="text-row">
            <span class="text-label corrected">对齐ASR</span>
            <span class="text-content corrected">${escapeHtml(asrText || '-')}</span>
          </div>
          ${asrRows ? `<div style="margin-top:6px; padding-left: 8px; border-left: 2px solid #dbe7ef;">${asrRows}</div>` : ''}
          <div class="clapper-media-row">
            <div class="clapper-media-box">
              <div class="hint">分镜图</div>
              ${imageUrl ? `<img src="${imageUrl}" alt="${escapeHtml(sceneId)} 分镜图" loading="lazy" />` : '<div class="hint">暂无</div>'}
              <div class="clapper-prompt">${escapeHtml(img.image_prompt || imgPrompt.image_prompt || '')}</div>
            </div>
            <div class="clapper-media-box">
              <div class="hint">分镜视频</div>
              ${videoUrl ? `<video src="${videoUrl}" muted loop autoplay playsinline preload="metadata"></video>` : '<div class="hint">暂无</div>'}
              <div class="clapper-prompt">${escapeHtml(vid.video_prompt || vidPrompt.video_prompt || '')}</div>
            </div>
          </div>
          <div class="marks-row">
            <span class="mark-tag mark-keep">图片: ${img.status || 'pending'}</span>
            <span class="mark-tag mark-correct">视频: ${vid.status || 'pending'}</span>
            <span class="mark-tag mark-keep">对齐: ${align.alignment_source || 'pending'}</span>
          </div>
          <div class="actions" style="margin-top:8px;">
            <button class="secondary" data-action="regen-image" data-scene-id="${escapeHtml(sceneId)}">重生成图片</button>
            <button class="secondary" data-action="regen-video" data-scene-id="${escapeHtml(sceneId)}">重生成视频</button>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

export {
  STEP_NAMES, STEP_ORDER, isExportEnabled,
  renderProgressBar, formatStatus, groupByVideo,
  renderAsrList, renderLlmList, renderChapters, renderClapperboard, escapeHtml,
  formatTime, formatDuration, formatTimeMs
};

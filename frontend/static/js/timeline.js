// ========== 时间轴渲染 ==========

import { formatTime } from './ui.js';

function buildTimelineData(artifacts) {
  const asrSegments = artifacts?.asr_results?.segments || [];
  const removed = artifacts?.llm_clipping?.removed_content || [];
  const configVideos = artifacts?.config?.videos || [];

  const durationMap = new Map();
  for (const v of configVideos) {
    durationMap.set(Number(v.index), Number(v.duration || 0));
  }

  const asrByVideo = groupByVideoForTimeline(asrSegments);
  const removedByVideo = new Map();
  for (const item of removed) {
    const tr = item.time_range || {};
    const videoIndex = Number(tr.video_index ?? -1);
    if (!removedByVideo.has(videoIndex)) removedByVideo.set(videoIndex, []);
    removedByVideo.get(videoIndex).push(item);
  }

  const allVideoIndexes = new Set();
  for (const [idx] of asrByVideo) allVideoIndexes.add(idx);
  for (const [idx] of removedByVideo.entries()) allVideoIndexes.add(idx);
  for (const v of configVideos) allVideoIndexes.add(Number(v.index));

  const trackList = [];
  for (const idx of [...allVideoIndexes].sort((a, b) => a - b)) {
    const asrList = (asrByVideo.find(([k]) => k === idx) || [idx, []])[1];
    const removedList = removedByVideo.get(idx) || [];

    let maxEnd = durationMap.get(idx) || 0;
    for (const seg of asrList) {
      maxEnd = Math.max(maxEnd, Number(seg.end_time || 0));
    }
    for (const r of removedList) {
      maxEnd = Math.max(maxEnd, Number(r?.time_range?.end || 0));
    }

    trackList.push({ videoIndex: idx, duration: Math.max(1, maxEnd), asrList, removedList });
  }
  return trackList;
}

function groupByVideoForTimeline(segments) {
  const map = new Map();
  for (const seg of segments || []) {
    const key = Number(seg.video_index ?? -1);
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(seg);
  }
  return [...map.entries()].sort((a, b) => a[0] - b[0]);
}

function clipPercent(start, end, duration) {
  const s = Math.max(0, Number(start || 0));
  const e = Math.max(s, Number(end || s));
  const d = Math.max(0.001, Number(duration || 1));
  const left = (s / d) * 100;
  const width = Math.max(1.5, ((e - s) / d) * 100);
  return { left, width };
}

function renderTimeline(artifacts, container, tooltip) {
  const tracks = buildTimelineData(artifacts);
  if (!tracks.length) {
    container.innerHTML = '<div style="font-size:13px;color:var(--muted);padding:8px;">暂无时间轴数据</div>';
    return;
  }

  container.innerHTML = tracks.map(track => {
    // 按时间排序
    const sortedAsr = [...track.asrList].sort((a, b) => Number(a.start_time || 0) - Number(b.start_time || 0));
    
    const asrChips = sortedAsr.map((seg, idx) => {
      const p = clipPercent(seg.start_time, seg.end_time, track.duration);
      const timeRange = `${formatTime(seg.start_time)} - ${formatTime(seg.end_time)}`;
      const text = seg.text || seg.id || "";
      // 简化的文本显示（如果时间太短）
      const displayText = text.length > 8 ? text.slice(0, 8) + '...' : text;
      const isShort = p.width < 15;
      
      return `
        <div class="timeline-chip asr" 
             style="left:${p.left}%;width:${p.width}%;"
             data-time-range="${escapeHtml(timeRange)}" 
             data-text="${escapeHtml(text)}">
          <div class="chip-time">${formatTime(seg.start_time)}</div>
          <div class="chip-text">${escapeHtml(displayText)}</div>
          ${!isShort ? `<div class="chip-time-end">${formatTime(seg.end_time)}</div>` : ''}
        </div>
      `;
    }).join("");

    const removedChips = track.removedList.map(item => {
      const tr = item.time_range || {};
      const p = clipPercent(tr.start, tr.end, track.duration);
      const timeRange = `${formatTime(tr.start)} - ${formatTime(tr.end)}`;
      return `
        <div class="timeline-chip removed" 
             style="left:${p.left}%;width:${p.width}%;"
             data-time-range="${escapeHtml(timeRange)}" 
             data-text="${escapeHtml(item.reason || "建议删除片段")}">
          <div class="chip-time">${formatTime(tr.start)}</div>
          <div class="chip-text">🗑️ 删除</div>
          <div class="chip-time-end">${formatTime(tr.end)}</div>
        </div>
      `;
    }).join("");

    return `
      <div class="timeline-track">
        <div class="timeline-track-header">
          <span class="track-icon">🎬</span>
          <strong>视频 #${track.videoIndex}</strong>
          <span class="track-duration">总时长 ${formatTime(track.duration)}</span>
        </div>
        <div class="timeline-line">
          ${asrChips}
          ${removedChips}
        </div>
        <!-- 时间刻度 -->
        <div class="timeline-ruler">
          ${generateRuler(track.duration)}
        </div>
      </div>
    `;
  }).join("");

  setupTimelineTooltip(container, tooltip);
}

function generateRuler(duration) {
  const steps = 10;
  let html = '';
  for (let i = 0; i <= steps; i++) {
    const pos = (i / steps) * 100;
    const time = (duration * i / steps);
    html += `<span class="ruler-mark" style="left:${pos}%;">${formatTime(time)}</span>`;
  }
  return html;
}

function setupTimelineTooltip(container, tooltip) {
  const timeRangeEl = tooltip.querySelector('.time-range');
  const textContentEl = tooltip.querySelector('.text-content');
  const chips = container.querySelectorAll('.timeline-chip');

  chips.forEach(chip => {
    chip.addEventListener('mouseenter', (e) => {
      timeRangeEl.textContent = e.target.dataset.timeRange;
      textContentEl.textContent = e.target.dataset.text;
      tooltip.classList.add('visible');
      updateTooltipPosition(e.target, tooltip);
    });

    chip.addEventListener('mouseleave', () => tooltip.classList.remove('visible'));
    chip.addEventListener('mousemove', (e) => updateTooltipPosition(e.target, tooltip));
  });
}

function updateTooltipPosition(target, tooltip) {
  const rect = target.getBoundingClientRect();
  const tooltipRect = tooltip.getBoundingClientRect();
  let left = rect.left + rect.width / 2 - tooltipRect.width / 2;
  let top = rect.top - tooltipRect.height - 10;

  if (left < 10) left = 10;
  if (left + tooltipRect.width > window.innerWidth - 10) {
    left = window.innerWidth - tooltipRect.width - 10;
  }
  if (top < 10) top = rect.bottom + 10;

  tooltip.style.left = left + 'px';
  tooltip.style.top = top + 'px';
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export { renderTimeline, buildTimelineData };

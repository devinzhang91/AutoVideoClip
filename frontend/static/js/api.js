const API_BASE = "http://localhost:5481";

// ========== 任务 API ==========

async function createTask(script, smartEditingStrategy = "none", vibeMode = false, enableChapters = true, pauseThreshold = 0.8, safetyMargin = 0.1, enableClapperboard = false, clapperboard = {}, cover = {}) {
  const resp = await fetch(`${API_BASE}/api/tasks/create`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ 
      script, 
      smart_editing_strategy: smartEditingStrategy,
      vibe_mode: vibeMode,
      enable_chapters: enableChapters,
      pause_threshold: pauseThreshold,
      safety_margin: safetyMargin,
      enable_clapperboard: enableClapperboard,
      clapperboard,
      cover
    }),
  });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function uploadFiles(taskId, files) {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  const resp = await fetch(`${API_BASE}/api/upload?task_id=${encodeURIComponent(taskId)}`, {
    method: "POST",
    body: form,
  });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function processTask(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/process`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function uploadCoverPlate(taskId, file) {
  const form = new FormData();
  form.append("file", file);
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/cover/upload-plate`, {
    method: "POST",
    body: form,
  });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function fetchStatus(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/status`);
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function fetchArtifacts(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/artifacts`);
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function fetchClapperboardStatus(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/clapperboard/status`);
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function regenerateClapperboardImage(taskId, sceneId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/clapperboard/scenes/${encodeURIComponent(sceneId)}/regenerate-image`, {
    method: "POST",
  });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function regenerateClapperboardVideo(taskId, sceneId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/clapperboard/scenes/${encodeURIComponent(sceneId)}/regenerate-video`, {
    method: "POST",
  });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

// ========== Remotion API ==========

async function fetchPreviewInfo(taskId) {
  try {
    const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/preview/info`);
    if (resp.status === 404) return null;
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  } catch (err) {
    console.error("[API] fetchPreviewInfo error:", err);
    return null;
  }
}

async function startPreview(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/preview/start`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function renderVideo(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/render`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

// ========== 导出 API ==========

async function exportJianyingDraft(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/export/jianying`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function exportFfmpegVideo(taskId) {
  const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/export/ffmpeg`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function fetchExportStatus(taskId) {
  try {
    const resp = await fetch(`${API_BASE}/api/tasks/${encodeURIComponent(taskId)}/export/status`);
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  } catch (err) {
    console.error("[API] fetchExportStatus error:", err);
    return null;
  }
}

// ========== 服务状态 API ==========

async function fetchServiceStatus() {
  try {
    const resp = await fetch(`${API_BASE}/api/service/status`);
    if (!resp.ok) throw new Error(await resp.text());
    return resp.json();
  } catch (err) {
    console.error("[API] fetchServiceStatus error:", err);
    return null;
  }
}

async function stopService() {
  const resp = await fetch(`${API_BASE}/api/service/stop`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function clearService() {
  const resp = await fetch(`${API_BASE}/api/service/clear`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function restoreSession(taskId = null) {
  const url = taskId 
    ? `${API_BASE}/api/service/restore?task_id=${encodeURIComponent(taskId)}`
    : `${API_BASE}/api/service/restore`;
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

async function clearOldData() {
  const resp = await fetch(`${API_BASE}/api/service/clear-old-data`, { method: "POST" });
  if (!resp.ok) throw new Error(await resp.text());
  return resp.json();
}

// ========== 配置 API ==========

async function fetchAllConfigs() {
  const resp = await fetch(`${API_BASE}/api/config`);
  if (!resp.ok) throw new Error("Failed to load settings");
  return resp.json();
}

async function saveConfig(configName, data) {
  const resp = await fetch(`${API_BASE}/api/config/${configName}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!resp.ok) throw new Error("Failed to save config");
  return resp.json();
}

async function fetchPrompt(promptName) {
  const resp = await fetch(`${API_BASE}/api/config/prompt/${promptName}`);
  if (!resp.ok) throw new Error("Failed to fetch prompt");
  return resp.json();
}

async function savePrompt(promptName, data) {
  const resp = await fetch(`${API_BASE}/api/config/prompt/${promptName}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!resp.ok) throw new Error("Failed to save prompt");
  return resp.json();
}

async function fetchAutoPath(type) {
  const resp = await fetch(`${API_BASE}/api/config/auto-path/${type}`);
  if (!resp.ok) throw new Error("Failed to fetch auto path");
  return resp.json();
}

async function fetchProviderModels() {
  try {
    const resp = await fetch(`${API_BASE}/api/providers/models`);
    if (!resp.ok) return null;
    return resp.json();
  } catch (err) {
    console.error("[API] fetchProviderModels error:", err);
    return null;
  }
}

export {
  API_BASE,
  createTask, uploadFiles, processTask, fetchStatus, fetchArtifacts,
  uploadCoverPlate,
  fetchClapperboardStatus, regenerateClapperboardImage, regenerateClapperboardVideo,
  fetchServiceStatus, stopService, clearService, restoreSession, clearOldData,
  fetchPreviewInfo, startPreview, renderVideo,
  exportJianyingDraft, exportFfmpegVideo, fetchExportStatus,
  fetchAllConfigs, saveConfig, fetchPrompt, savePrompt, fetchAutoPath,
  fetchProviderModels
};

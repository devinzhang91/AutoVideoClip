import {
  createTask, uploadFiles, processTask, fetchStatus, fetchArtifacts,
  uploadCoverPlate,
  fetchServiceStatus, stopService, clearService, restoreSession,
  fetchPreviewInfo, startPreview, renderVideo,
  exportJianyingDraft, exportFfmpegVideo, fetchExportStatus,
  regenerateClapperboardImage, regenerateClapperboardVideo,
  fetchProviderModels
} from './api.js?v=20260418_1';
import { formatStatus, renderAsrList, renderLlmList, renderChapters, renderClapperboard } from './ui.js';
import { renderTimeline } from './timeline.js';
import { initSettings } from './settings.js';

// ========== 全局状态 ==========
const state = {
  taskId: "",
  poller: null,
  artifacts: null,
  llmShowModifiedOnly: true,
  preview: { projectDir: "", previewUrl: "", isRunning: false },
  serviceState: "idle", // "idle" | "running" | "completed"
};

// ========== DOM 元素引用 ==========
function getElements() {
  return {
    // 输入
    videos: document.getElementById("videos"),
    script: document.getElementById("script"),
    smartEditingStrategy: document.getElementById("smartEditingStrategy"),
    enableChapters: document.getElementById("enableChapters"),
    enableClapperboard: document.getElementById("enableClapperboard"),
    clapperboardOptions: document.getElementById("clapperboardOptions"),
    enableCover: document.getElementById("enableCover"),
    coverOptions: document.getElementById("coverOptions"),
    coverTitle: document.getElementById("coverTitle"),
    coverKeyword: document.getElementById("coverKeyword"),
    coverUseScript: document.getElementById("coverUseScript"),
    coverImageModel: document.getElementById("coverImageModel"),
    coverPlate: document.getElementById("coverPlate"),
    clapperMaxScenesMode: document.getElementById("clapperMaxScenesMode"),
    clapperMaxScenes: document.getElementById("clapperMaxScenes"),
    clapperMaxScenesHint: document.getElementById("clapperMaxScenesHint"),
    clapperPromptStyle: document.getElementById("clapperPromptStyle"),
    clapperImageOnly: document.getElementById("clapperImageOnly"),
    clapperImageMode: document.getElementById("clapperImageMode"),
    clapperImageModel: document.getElementById("clapperImageModel"),
    clapperVideoModel: document.getElementById("clapperVideoModel"),
    clapperChatModel: document.getElementById("clapperChatModel"),
    clapperImageTranslation: document.getElementById("clapperImageTranslation"),
    pauseThreshold: document.getElementById("pauseThreshold"),
    safetyMargin: document.getElementById("safetyMargin"),
    // 按钮
    startBtn: document.getElementById("startBtn"),
    vibeBtn: document.getElementById("vibeBtn"),
    refreshBtn: document.getElementById("refreshBtn"),
    renderBtn: document.getElementById("renderBtn"),
    startPreviewBtn: document.getElementById("startPreviewBtn"),
    exportJianyingBtn: document.getElementById("exportJianyingBtn"),
    exportFfmpegBtn: document.getElementById("exportFfmpegBtn"),
    settingsBtn: document.getElementById("settingsBtn"),
    stopBtn: document.getElementById("stopBtn"),
    clearBtn: document.getElementById("clearBtn"),
    // 显示
    status: document.getElementById("status"),
    asrList: document.getElementById("asrList"),
    llmList: document.getElementById("llmList"),
    llmShowModifiedBtn: document.getElementById("llmShowModifiedBtn"),
    llmShowAllBtn: document.getElementById("llmShowAllBtn"),
    chaptersList: document.getElementById("chaptersList"),
    timelineView: document.getElementById("timelineView"),
    clapperboardStatus: document.getElementById("clapperboardStatus"),
    clapperboardList: document.getElementById("clapperboardList"),
    coverStatus: document.getElementById("coverStatus"),
    coverResult: document.getElementById("coverResult"),
    previewFrame: document.getElementById("previewFrame"),
    previewStatusDot: document.getElementById("previewStatusDot"),
    previewStatusText: document.getElementById("previewStatusText"),
    projectDir: document.getElementById("projectDir"),
    previewUrl: document.getElementById("previewUrl"),
    jianyingStatusDot: document.getElementById("jianyingStatusDot"),
    jianyingStatusText: document.getElementById("jianyingStatusText"),
    jianyingInfo: document.getElementById("jianyingInfo"),
    ffmpegStatusDot: document.getElementById("ffmpegStatusDot"),
    ffmpegStatusText: document.getElementById("ffmpegStatusText"),
    ffmpegInfo: document.getElementById("ffmpegInfo"),
    timelineTooltip: document.getElementById("timelineTooltip"),
    // 服务状态
    serviceStatusDot: document.getElementById("serviceStatusDot"),
    serviceStatusText: document.getElementById("serviceStatusText"),
    // 设置
    settingsModal: document.getElementById("settingsModal"),
    closeSettings: document.getElementById("closeSettings"),
    saveSettings: document.getElementById("saveSettings"),
    resetSettings: document.getElementById("resetSettings"),
    jianyingDraftFolder: document.getElementById("jianyingDraftFolder"),
    jianyingPlatform: document.getElementById("jianyingPlatform"),
    jianyingPathHint: document.getElementById("jianyingPathHint"),
    chromePath: document.getElementById("chromePath"),
    chromePathHint: document.getElementById("chromePathHint"),
    remotionPort: document.getElementById("remotionPort"),
    promptSelect: document.getElementById("promptSelect"),
    promptSystem: document.getElementById("promptSystem"),
    promptUser: document.getElementById("promptUser"),
    autoGetJianyingPath: document.getElementById("autoGetJianyingPath"),
    autoGetChromePath: document.getElementById("autoGetChromePath"),
    clearOldDataBtn: document.getElementById("clearOldDataBtn"),
    settingPauseThreshold: document.getElementById("settingPauseThreshold"),
    settingSafetyMargin: document.getElementById("settingSafetyMargin"),
  };
}

// ========== UI 更新 ==========
function setStatus(els, text, progress = null) {
  els.status.innerHTML = text;
}

function syncGeneratedScriptToInput(els) {
  if (!els?.script) return;
  if ((els.script.value || "").trim()) return;

  const correction = state.artifacts?.llm_correction || {};
  const inputMode = String(correction.input_mode || "").trim();
  const generatedScript = String(correction.corrected_script || "").trim();

  if (inputMode === "asr_only" && generatedScript) {
    els.script.value = generatedScript;
  }
}

function buildClapperboardConfig(els, enableClapperboard) {
  const maxScenesMode = els.clapperMaxScenesMode?.value === "manual" ? "manual" : "auto";
  const rawMaxScenes = parseInt(els.clapperMaxScenes?.value || "12", 10);
  const maxScenes = Number.isFinite(rawMaxScenes) ? Math.min(24, Math.max(4, rawMaxScenes)) : 12;

  return {
    enabled: enableClapperboard,
    max_scenes_mode: maxScenesMode,
    max_scenes: maxScenes,
    image_only: els.clapperImageOnly ? els.clapperImageOnly.checked : true,
    prompt_style: els.clapperPromptStyle?.value || "扁平矢量",
    image_model: (els.clapperImageModel?.value || "").trim() || "doubao-seedream-4-5-251128",
    video_model: (els.clapperVideoModel?.value || "").trim() || "doubao-seedance-1-5-pro-251215",
    chat_model: (els.clapperChatModel?.value || "").trim(),
    enable_cover: true,
    aspect_ratio: "9:16",
    image_size: "2K",
    pip_position: "bottom-right",
    pip_scale: 0.24,
    pip_margin_right: 48,
    pip_margin_bottom: 48,
    pip_mode: els.clapperImageMode?.checked ? "image" : "pip",
    enable_image_translation: els.clapperImageTranslation ? els.clapperImageTranslation.checked : false,
  };
}

function buildCoverConfig(els, enableCover) {
  const aspectRatio = "9:16";
  const imageSize = "2K";
  return {
    enabled: enableCover,
    title: (els.coverTitle?.value || "").trim(),
    keyword: (els.coverKeyword?.value || "").trim(),
    use_script_cover: els.coverUseScript ? els.coverUseScript.checked : false,
    image_model: (els.coverImageModel?.value || "").trim() || "nano-banana-2",
    aspect_ratio: aspectRatio,
    image_size: imageSize,
    frame_ms: 30,
  };
}

function populateModelDropdowns(els, models) {
  if (!models) return;
  const { image_models = [], video_models = [], llm_models = [], providers = {} } = models;

  // 分镇板图片模型：默认 volcano doubao-seedream-4-5-251128
  if (els.clapperImageModel && els.clapperImageModel.tagName === "SELECT") {
    els.clapperImageModel.innerHTML = image_models.map(m =>
      `<option value="${m.value}"${m.value === "doubao-seedream-4-5-251128" ? " selected" : ""}>${m.label}</option>`
    ).join("") || `<option value="doubao-seedream-4-5-251128">doubao-seedream-4-5-251128</option>`;
  }

  // 分镇板视频模型：默认 volcano doubao-seedance-1-5-pro-251215
  if (els.clapperVideoModel && els.clapperVideoModel.tagName === "SELECT") {
    els.clapperVideoModel.innerHTML = video_models.map(m =>
      `<option value="${m.value}"${m.value === "doubao-seedance-1-5-pro-251215" ? " selected" : ""}>${m.label}</option>`
    ).join("") || `<option value="doubao-seedance-1-5-pro-251215">doubao-seedance-1-5-pro-251215</option>`;
  }

  // 分镇板 LLM 模型：默认第一项
  if (els.clapperChatModel && els.clapperChatModel.tagName === "SELECT") {
    els.clapperChatModel.innerHTML = [
      `<option value="">默认（系统配置）</option>`,
      ...llm_models.map(m => `<option value="${m.value}">${m.label}</option>`)
    ].join("");
  }

  // 封面图片模型：默认 GRS nano-banana-2
  if (els.coverImageModel && els.coverImageModel.tagName === "SELECT") {
    els.coverImageModel.innerHTML = image_models.map(m =>
      `<option value="${m.value}"${m.value === "nano-banana-2" ? " selected" : ""}>${m.label}</option>`
    ).join("") || `<option value="nano-banana-2" selected>nano-banana-2 (GRS AI)</option>`;
    // 如果没有 GRS 模型，尝试选择 volcano 默认
    if (els.coverImageModel.value === "" && image_models.length > 0) {
      els.coverImageModel.value = image_models[0].value;
    }
  }
}

function renderCover(artifacts, els) {
  const cover = artifacts?.cover || {};
  if (!cover || !cover.enabled) {
    if (els.coverStatus) els.coverStatus.textContent = "未启用封面";
    if (els.coverResult) els.coverResult.innerHTML = "-";
    return;
  }

  const status = cover.status || "pending";
  const modeText = cover.mode === "i2i" ? "图生图" : cover.mode === "t2i" ? "文生图" : "-";
  const title = cover.title || "-";
  const keyword = cover.keyword || "-";
  const titleSource = cover.title_source || "";
  const keywordSource = cover.keyword_source || "";
  const prompt = cover.prompt || "";
  const coverPath = cover.cover_path || "";
  const hasScriptInput = ((els.script?.value || "").trim().length > 0);

  // 当用户已填写"输入视频文案"时，不自动回填封面标题/关键词。
  if (!hasScriptInput && els.coverTitle && title !== "-" && (titleSource === "auto" || !(els.coverTitle.value || "").trim())) {
    els.coverTitle.value = title !== "-" ? title : "";
  }
  if (!hasScriptInput && els.coverKeyword && keyword !== "-" && (keywordSource === "auto" || !(els.coverKeyword.value || "").trim())) {
    els.coverKeyword.value = keyword !== "-" ? keyword : "";
  }

  const sourceTag = (src) => src === "user" ? "用户" : src === "auto" ? "LLM生成" : "";
  if (els.coverStatus) {
    els.coverStatus.textContent = `状态: ${status} | 模式: ${modeText} | 标题: ${title}（${sourceTag(titleSource)}）`;
  }
  if (els.coverResult) {
    const imageUrl = coverPath ? `http://localhost:5481/api/tasks/${encodeURIComponent(state.taskId)}/cover/image?t=${Date.now()}` : "";
    const promptEscaped = (prompt || "").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    els.coverResult.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:8px;">
        <div><strong>关键词:</strong> ${keyword} <span style="color:#888;font-size:11px;">（${sourceTag(keywordSource)}）</span></div>
        <div style="word-break:break-all;"><strong>Prompt:</strong> ${promptEscaped || "-"}</div>
        ${imageUrl ? `<img src="${imageUrl}" alt="cover" style="max-width:220px;border-radius:8px;border:1px solid #d0d7de;" />` : ""}
      </div>
    `;
  }
}

function syncClapperboardMaxScenesMode(els) {
  if (!els.clapperMaxScenesMode || !els.clapperMaxScenes) return;
  const isManual = els.clapperMaxScenesMode.value === "manual";
  els.clapperMaxScenes.disabled = !isManual;
  if (els.clapperMaxScenesHint) {
    els.clapperMaxScenesHint.textContent = isManual
      ? "手动模式下固定使用该值"
      : "自动模式下按文案长度和视频时长动态调整";
  }
}

async function updateServiceStatusUI() {
  // 根据服务状态更新UI显示
  const els = getElements();
  if (!els.serviceStatusDot || !els.serviceStatusText) return;
  
  const stateMap = {
    "idle": { dotClass: "ready", text: "服务空闲", color: "#10b981" },
    "running": { dotClass: "loading", text: "任务运行中", color: "#f59e0b" },
    "completed": { dotClass: "ready", text: "运行完成", color: "#3b82f6" },
  };
  
  const info = stateMap[state.serviceState] || stateMap["idle"];
  els.serviceStatusDot.className = "status-dot " + info.dotClass;
  els.serviceStatusText.textContent = info.text;
  els.serviceStatusText.style.color = info.color;
  
  // 根据状态显示/隐藏按钮
  updateButtonsByState(els);
  
  // 如果是 completed 状态，启用所有导出选项
  if (state.serviceState === "completed") {
    await enableExportOptions(els);
  }
}

async function enableExportOptions(els) {
  // 启用所有视频导出选项
  if (!state.taskId) return;
  
  // 先确保三个导出动作可点击，避免预览信息异常导致整体被中断
  els.startPreviewBtn.disabled = false;
  els.renderBtn.disabled = false;
  els.exportJianyingBtn.disabled = false;
  els.exportFfmpegBtn.disabled = false;

  try {
    // 获取预览信息并启用 Remotion 按钮
    const info = await fetchPreviewInfo(state.taskId);
    if (info) {
      updatePreviewUI(els, info);
    }
    
    // 更新导出状态显示
    updateJianyingStatus(els, "", "就绪，可导出");
    updateFfmpegStatus(els, "", "就绪，可导出");
    
  } catch (err) {
    console.error("[enableExportOptions] error:", err);
  }
}

function updateButtonsByState(els) {
  // 根据服务状态控制按钮显示
  
  // idle 状态: 显示开始按钮，隐藏停止和清除按钮
  // running 状态: 禁用开始按钮，显示停止按钮，隐藏清除按钮
  // completed 状态: 禁用开始按钮，隐藏停止按钮，显示清除按钮
  
  if (state.serviceState === "idle") {
    // 空闲状态
    els.startBtn.disabled = false;
    els.startBtn.style.display = "inline-block";
    if (els.vibeBtn) {
      els.vibeBtn.disabled = false;
      els.vibeBtn.style.display = "inline-block";
    }
    els.startPreviewBtn.disabled = true;
    els.renderBtn.disabled = true;
    els.exportJianyingBtn.disabled = true;
    els.exportFfmpegBtn.disabled = true;
    if (els.stopBtn) els.stopBtn.style.display = "none";
    if (els.clearBtn) els.clearBtn.style.display = "none";
  } else if (state.serviceState === "running") {
    // 运行中状态
    els.startBtn.disabled = true;
    els.startBtn.style.display = "inline-block";
    if (els.vibeBtn) {
      els.vibeBtn.disabled = true;
      els.vibeBtn.style.display = "inline-block";
    }
    els.startPreviewBtn.disabled = true;
    els.renderBtn.disabled = true;
    els.exportJianyingBtn.disabled = true;
    els.exportFfmpegBtn.disabled = true;
    if (els.stopBtn) els.stopBtn.style.display = "inline-block";
    if (els.clearBtn) els.clearBtn.style.display = "none";
  } else if (state.serviceState === "completed") {
    // 完成状态
    els.startBtn.disabled = true;
    els.startBtn.style.display = "inline-block";
    if (els.vibeBtn) {
      els.vibeBtn.disabled = true;
      els.vibeBtn.style.display = "inline-block";
    }
    if (els.stopBtn) els.stopBtn.style.display = "none";
    if (els.clearBtn) els.clearBtn.style.display = "inline-block";
  }
}

function updatePreviewStatus(els, status, text) {
  els.previewStatusDot.className = "status-dot " + status;
  els.previewStatusText.textContent = text;
}

function updateJianyingStatus(els, status, text) {
  els.jianyingStatusDot.className = "status-dot " + status;
  els.jianyingStatusText.textContent = text;
}

function updateFfmpegStatus(els, status, text) {
  els.ffmpegStatusDot.className = "status-dot " + status;
  els.ffmpegStatusText.textContent = text;
}

function renderLlmPanel(els) {
  renderLlmList(
    state.artifacts?.llm_correction,
    state.artifacts?.subtitle_alignment,
    els.llmList,
    { showModifiedOnly: state.llmShowModifiedOnly }
  );
}

function updateLlmToggleUI(els) {
  if (!els.llmShowModifiedBtn || !els.llmShowAllBtn) return;
  els.llmShowModifiedBtn.classList.toggle("active", state.llmShowModifiedOnly);
  els.llmShowAllBtn.classList.toggle("active", !state.llmShowModifiedOnly);
}

function updatePreviewUI(els, info) {
  if (!info) {
    updatePreviewStatus(els, "", "等待生成...");
    if (els.projectDir) els.projectDir.textContent = "-";
    if (els.previewUrl) els.previewUrl.textContent = "-";
    els.startPreviewBtn.disabled = true;
    els.renderBtn.disabled = true;
    return;
  }

  state.preview.projectDir = info.project_dir;
  state.preview.previewUrl = info.preview_url;
  if (els.projectDir) els.projectDir.textContent = info.project_dir;
  if (els.previewUrl) els.previewUrl.textContent = info.preview_url;

  const status = info.dependencies_installed ? "ready" : "loading";
  const text = info.dependencies_installed ? "项目已就绪" : "依赖待安装";
  updatePreviewStatus(els, status, text);
  
  els.startPreviewBtn.disabled = false;
  els.startPreviewBtn.textContent = "启动预览";
  els.renderBtn.disabled = false;
}

// ========== 会话恢复 ==========
async function restoreSessionState() {
  // 页面加载时恢复会话状态
  try {
    console.log("[restore] Checking for existing session...");
    
    // 获取服务状态
    const serviceStatus = await fetchServiceStatus();
    console.log("[restore] Service status:", serviceStatus);
    
    if (!serviceStatus) {
      console.log("[restore] No service status available");
      return;
    }
    
    // 更新状态
    state.serviceState = serviceStatus.state || "idle";
    if (serviceStatus.current_task_id) {
      state.taskId = serviceStatus.current_task_id;
    }
    
    await updateServiceStatusUI();
    
    const els = getElements();
    
    // 如果有任务，恢复任务详情
    if (state.taskId) {
      try {
        const sessionData = await restoreSession(state.taskId);
        if (sessionData && sessionData.task) {
          // 恢复脚本
          if (sessionData.task.artifacts?.config?.script && els.script) {
            els.script.value = sessionData.task.artifacts.config.script;
          }
          
          // 恢复中间结果
          if (sessionData.task.artifacts) {
            state.artifacts = sessionData.task.artifacts;
            syncGeneratedScriptToInput(els);
            renderAsrList(state.artifacts.asr_results, els.asrList);
            renderLlmPanel(els);
            renderChapters(state.artifacts, els.chaptersList);
            renderTimeline(state.artifacts, els.timelineView, els.timelineTooltip);
            renderCover(state.artifacts, els);
            renderClapperboard(state.taskId, state.artifacts, els.clapperboardStatus, els.clapperboardList);
          }
          
          // 恢复任务状态显示
          if (sessionData.task.status) {
            els.status.innerHTML = formatStatus(sessionData.task.status);
          }
        }
      } catch (err) {
        console.error("[restore] Failed to restore task details:", err);
      }
    }
    
    // 根据状态执行相应操作
    if (state.serviceState === "running") {
      // 恢复轮询
      startPolling(els, state.taskId);
    } else if (state.serviceState === "completed") {
      // 启用导出选项
      await checkAndUpdatePreview(els);
      await updateExportUI(els);
    }
    
  } catch (err) {
    console.error("[restore] Session restore failed:", err);
  }
}

// ========== 任务轮询 ==========
async function checkAndUpdatePreview(els) {
  if (!state.taskId) return;
  if (state.serviceState !== "completed") return;
  
  try {
    const info = await fetchPreviewInfo(state.taskId);
    if (info) {
      updatePreviewUI(els, info);
      if (state.preview.isRunning && info.preview_url) {
        els.previewFrame.src = info.preview_url;
      }
    }
  } catch (err) {
    console.error("[checkAndUpdatePreview] error:", err);
  }
}

async function updateExportUI(els) {
  // 导出完成后更新UI状态（不再显示下载按钮）
  if (!state.taskId) return;
  if (state.serviceState !== "completed") return;
  try {
    const exportStatus = await fetchExportStatus(state.taskId);
    if (!exportStatus) return;

    if (exportStatus.jianying_draft) {
      updateJianyingStatus(els, "ready", "草稿已生成");
      els.jianyingInfo.textContent = `草稿路径: ${exportStatus.jianying_draft.draft_path || '剪映草稿目录'}`;
      els.exportJianyingBtn.disabled = false;
      els.exportJianyingBtn.textContent = "重新生成草稿";
    }

    if (exportStatus.ffmpeg_video) {
      updateFfmpegStatus(els, "ready", "视频已生成");
      els.ffmpegInfo.textContent = "视频已生成并自动下载";
      els.exportFfmpegBtn.disabled = false;
      els.exportFfmpegBtn.textContent = "重新生成视频";
    }
  } catch (err) {
    console.error("[updateExportUI] error:", err);
  }
}

function startPolling(els, taskId) {
  if (state.poller) clearInterval(state.poller);
  state.poller = setInterval(async () => {
    try {
      // 查询任务状态
      const st = await fetchStatus(taskId);
      els.status.innerHTML = formatStatus(st);
      
      // 任务完成或失败
      if (st.status === "completed" || st.status === "failed") {
        clearInterval(state.poller);
        state.poller = null;
        
        if (st.status === "completed") {
          // 任务成功完成，转换到 completed 状态
          state.serviceState = "completed";
        } else {
          // 任务失败，回到 idle 状态
          state.serviceState = "idle";
        }
        
        await updateServiceStatusUI();
        await refreshArtifacts(els);
      }
    } catch (err) {
      console.error("[polling] error:", err);
    }
  }, 1800);
}

async function refreshArtifacts(els) {
  if (!state.taskId) return;
  try {
    const data = await fetchArtifacts(state.taskId);
    state.artifacts = data.artifacts;
    syncGeneratedScriptToInput(els);
    renderAsrList(state.artifacts.asr_results, els.asrList);
    renderLlmPanel(els);
    renderChapters(state.artifacts, els.chaptersList);
    renderTimeline(state.artifacts, els.timelineView, els.timelineTooltip);
    renderCover(state.artifacts, els);
    renderClapperboard(state.taskId, state.artifacts, els.clapperboardStatus, els.clapperboardList);
  } catch (err) {
    console.error("[refreshArtifacts] error:", err);
  }
}

// ========== 共享的任务启动逻辑 ==========
async function _startTask(els, vibeMode) {
  const files = els.videos.files;
  const script = els.script.value.trim();
  const smartEditingStrategy = els.smartEditingStrategy ? els.smartEditingStrategy.value : "none";
  const enableChapters = els.enableChapters ? els.enableChapters.checked : true;
  const enableClapperboard = els.enableClapperboard ? els.enableClapperboard.checked : false;
  const enableCover = els.enableCover ? els.enableCover.checked : false;
  const pauseThreshold = els.pauseThreshold ? parseFloat(els.pauseThreshold.value) || 0.8 : 0.8;
  const safetyMargin = els.safetyMargin ? parseFloat(els.safetyMargin.value) || 0.1 : 0.1;
  const clapperboardCfg = buildClapperboardConfig(els, enableClapperboard);
  const coverCfg = buildCoverConfig(els, enableCover);

  if (!files.length) { alert("请上传视频文件"); return; }

  const serviceStatus = await fetchServiceStatus();
  if (serviceStatus.state !== "idle") {
    alert(`当前状态: ${serviceStatus.state}\n请等待或清除当前任务后再开始新任务。`);
    return;
  }

  if (!script && !vibeMode) {
    setStatus(els, "未输入视频文案，将使用 ASR 自动生成视频文案后继续处理...", 5);
  }

  if (vibeMode) {
    if (!confirm("🎵 Vibe模式\n\n将使用单次LLM请求完成：\n• 片段排序\n• 文本校正\n• 章节分段\n\n确认开始Vibe剪辑？")) {
      return;
    }
  }

  els.startBtn.disabled = true;
  if (els.vibeBtn) els.vibeBtn.disabled = true;
  setStatus(els, vibeMode ? "创建Vibe任务中..." : "创建任务中...", 5);

  try {
    const task = await createTask(script, smartEditingStrategy, vibeMode, enableChapters, pauseThreshold, safetyMargin, enableClapperboard, clapperboardCfg, coverCfg);
    state.taskId = task.task_id;
    await uploadFiles(state.taskId, files);

    const plateFile = els.coverPlate?.files?.[0];
    if (enableCover && plateFile) {
      await uploadCoverPlate(state.taskId, plateFile);
    }
    setStatus(els, vibeMode ? "已上传，启动Vibe处理..." : "已上传，启动处理...", 10);

    await processTask(state.taskId);

    state.serviceState = "running";
    await updateServiceStatusUI();
    startPolling(els, state.taskId);
  } catch (err) {
    alert(`${vibeMode ? "Vibe启动" : "启动"}失败: ${err.message}`);
    state.serviceState = "idle";
    await updateServiceStatusUI();
  }
}

// ========== 事件处理 ==========
function initEventHandlers(els) {
  // 开始任务
  els.startBtn.addEventListener("click", () => _startTask(els, false));

  // Vibe模式按钮
  if (els.vibeBtn) {
    els.vibeBtn.addEventListener("click", () => _startTask(els, true));
  } else {
    console.warn("[init] vibeBtn not found in DOM");
  }

  // 刷新结果
  els.refreshBtn.addEventListener("click", () => refreshArtifacts(els));

  if (els.llmShowModifiedBtn && els.llmShowAllBtn) {
    els.llmShowModifiedBtn.addEventListener("click", () => {
      state.llmShowModifiedOnly = true;
      updateLlmToggleUI(els);
      renderLlmPanel(els);
    });

    els.llmShowAllBtn.addEventListener("click", () => {
      state.llmShowModifiedOnly = false;
      updateLlmToggleUI(els);
      renderLlmPanel(els);
    });
  }

  // 紧急停止
  if (els.stopBtn) {
    els.stopBtn.addEventListener("click", async () => {
      if (!confirm("确定要紧急停止当前任务吗？\n这会强制中断正在进行的处理。")) {
        return;
      }
      
      els.stopBtn.disabled = true;
      
      try {
        const result = await stopService();
        console.log("[stop] Service stopped:", result);
        
        // 停止轮询
        if (state.poller) {
          clearInterval(state.poller);
          state.poller = null;
        }
        
        // 更新状态为空闲
        state.serviceState = "idle";
        state.taskId = "";
        updateServiceStatusUI();
        
        setStatus(els, "任务已紧急停止", 0);
      } catch (err) {
        alert(`停止失败: ${err.message}`);
        console.error("[stop] Stop failed:", err);
        await updateServiceStatusUI();
      }
    });
  }

  // 清除任务
  if (els.clearBtn) {
    els.clearBtn.addEventListener("click", async () => {
      if (!confirm("确定要清除当前任务吗？\n这会清除任务状态，允许开始新任务。")) {
        return;
      }
      
      els.clearBtn.disabled = true;
      
      try {
        const result = await clearService();
        console.log("[clear] Task cleared:", result);
        
        // 清除前端状态
        state.serviceState = "idle";
        state.taskId = "";
        state.artifacts = null;
        state.isVibeMode = false;
        
        // 清空输入
        els.script.value = "";
        els.videos.value = "";
        if (els.smartEditingStrategy) els.smartEditingStrategy.value = "none";
        setStatus(els, "任务已清除，可以开始新任务", 0);
        
        // 清空结果显示
        els.asrList.innerHTML = "";
        els.llmList.innerHTML = "";
        els.chaptersList.innerHTML = "";
        els.timelineView.innerHTML = "";
        els.clapperboardList.innerHTML = "";
        els.clapperboardStatus.textContent = "未启用 Clapperboard";
        
        await updateServiceStatusUI();
      } catch (err) {
        alert(`清除失败: ${err.message}`);
        console.error("[clear] Clear failed:", err);
      } finally {
        if (els.clearBtn) els.clearBtn.disabled = false;
      }
    });
  }

  // 启动预览
  els.startPreviewBtn.addEventListener("click", async () => {
    if (!state.taskId) return;
    els.startPreviewBtn.disabled = true;
    updatePreviewStatus(els, "loading", "正在启动预览服务器...");
    try {
      const result = await startPreview(state.taskId);
      state.preview.isRunning = true;
      state.preview.previewUrl = result.preview_url;
      els.previewFrame.src = result.preview_url;
      updatePreviewStatus(els, "ready", "预览已启动");
    } catch (err) {
      updatePreviewStatus(els, "error", "启动失败");
      els.startPreviewBtn.disabled = false;
    }
  });

  // 渲染视频
  els.renderBtn.addEventListener("click", async () => {
    if (!state.taskId || !confirm("确认要渲染最终视频吗？")) return;
    els.renderBtn.disabled = true;
    try {
      await renderVideo(state.taskId);
      const downloadUrl = `http://localhost:5481/api/tasks/${encodeURIComponent(state.taskId)}/video`;
      alert(`渲染完成！\n下载地址: ${downloadUrl}`);
      window.open(downloadUrl, "_blank");
    } catch (err) {
      alert(`渲染失败: ${err.message}`);
    } finally {
      els.renderBtn.disabled = false;
    }
  });

  // 导出剪映草稿
  els.exportJianyingBtn.addEventListener("click", async () => {
    if (!state.taskId) return;
    els.exportJianyingBtn.disabled = true;
    updateJianyingStatus(els, "loading", "正在生成草稿...");
    try {
      const result = await exportJianyingDraft(state.taskId);
      if (result.status === "success") {
        updateJianyingStatus(els, "ready", "草稿生成成功");
        els.jianyingInfo.textContent = `草稿路径: ${result.draft_path || '剪映草稿目录'}`;
        els.exportJianyingBtn.textContent = "重新生成草稿";
        alert(`✅ 剪映草稿生成成功！\n\n草稿名称: ${result.draft_name}\n草稿路径: ${result.draft_path}\n\n请打开剪映软件，在草稿列表中找到并编辑。`);
      } else {
        throw new Error(result.detail || "生成失败");
      }
    } catch (err) {
      updateJianyingStatus(els, "error", "生成失败");
      els.jianyingInfo.textContent = `错误: ${err.message}`;
      alert(`剪映草稿生成失败: ${err.message}`);
    } finally {
      els.exportJianyingBtn.disabled = false;
    }
  });

  // 导出 FFmpeg 视频
  els.exportFfmpegBtn.addEventListener("click", async () => {
    if (!state.taskId) return;
    els.exportFfmpegBtn.disabled = true;
    updateFfmpegStatus(els, "loading", "正在生成视频...");
    try {
      const result = await exportFfmpegVideo(state.taskId);
      if (result.status === "success") {
        updateFfmpegStatus(els, "ready", "视频生成成功");
        els.ffmpegInfo.textContent = "视频已生成，正在下载...";
        els.exportFfmpegBtn.textContent = "重新生成视频";
        
        // 自动下载视频
        const downloadUrl = result.video_url || `http://localhost:5481/api/tasks/${state.taskId}/export/ffmpeg/video`;
        const link = document.createElement('a');
        link.href = downloadUrl;
        link.download = `${state.taskId}_video.mp4`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        
        alert(`✅ FFmpeg 视频生成成功！\n\n视频已自动开始下载。`);
      } else {
        throw new Error(result.detail || "生成失败");
      }
    } catch (err) {
      updateFfmpegStatus(els, "error", "生成失败");
      els.ffmpegInfo.textContent = `错误: ${err.message}`;
      alert(`FFmpeg 视频生成失败: ${err.message}`);
    } finally {
      els.exportFfmpegBtn.disabled = false;
    }
  });

  if (els.enableClapperboard && els.clapperboardOptions) {
    const sync = () => {
      els.clapperboardOptions.style.display = els.enableClapperboard.checked ? "block" : "none";
      syncClapperboardMaxScenesMode(els);
    };
    sync();
    els.enableClapperboard.addEventListener("change", sync);
  }

  if (els.enableCover && els.coverOptions) {
    const syncCover = () => {
      els.coverOptions.style.display = els.enableCover.checked ? "block" : "none";
    };
    syncCover();
    els.enableCover.addEventListener("change", syncCover);
  }

  if (els.clapperMaxScenesMode) {
    syncClapperboardMaxScenesMode(els);
    els.clapperMaxScenesMode.addEventListener("change", () => syncClapperboardMaxScenesMode(els));
  }

  if (els.clapperboardList) {
    els.clapperboardList.addEventListener("click", async (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const action = target.dataset.action;
      const sceneId = target.dataset.sceneId;
      if (!action || !sceneId || !state.taskId) return;

      target.setAttribute("disabled", "true");
      try {
        if (action === "regen-image") {
          await regenerateClapperboardImage(state.taskId, sceneId);
        } else if (action === "regen-video") {
          await regenerateClapperboardVideo(state.taskId, sceneId);
        }
        await refreshArtifacts(els);
      } catch (err) {
        alert(`操作失败: ${err.message}`);
      } finally {
        target.removeAttribute("disabled");
      }
    });
  }

}

// ========== 初始化 ==========
document.addEventListener("DOMContentLoaded", async () => {
  const els = getElements();
  
  // 调试日志
  console.log("[init] DOM elements:", {
    vibeBtn: els.vibeBtn ? "found" : "NOT FOUND",
    startBtn: els.startBtn ? "found" : "NOT FOUND",
    videos: els.videos ? "found" : "NOT FOUND",
    script: els.script ? "found" : "NOT FOUND",
    clearOldDataBtn: els.clearOldDataBtn ? "found" : "NOT FOUND"
  });
  
  updateLlmToggleUI(els);
  initEventHandlers(els);
  initSettings(els);

  // 动态加载模型列表
  try {
    const models = await fetchProviderModels();
    populateModelDropdowns(els, models);
  } catch (err) {
    console.warn("[init] fetchProviderModels failed:", err);
  }
  
  // 恢复会话状态（页面刷新后）
  restoreSessionState();
  
  console.log("[init] Application initialized");
});

import { fetchAllConfigs, fetchPrompt, saveConfig, savePrompt, fetchAutoPath, clearOldData } from './api.js';

// ========== 设置状态 ==========
let currentPromptData = {};

// ========== 初始化标签页 ==========
function initTabs() {
  const tabs = document.querySelectorAll(".tab");
  const tabContents = document.querySelectorAll(".tab-content");
  
  tabs.forEach(tab => {
    tab.addEventListener("click", () => {
      const tabId = tab.dataset.tab;
      tabs.forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      tabContents.forEach(content => {
        content.classList.remove("active");
        if (content.id === `tab-${tabId}`) content.classList.add("active");
      });
    });
  });
}

// ========== 加载设置 ==========
async function loadSettings(els) {
  try {
    const data = await fetchAllConfigs();
    
    if (data.system) {
      const sys = data.system;
      if (sys.jianying) {
        els.jianyingDraftFolder.value = sys.jianying.draft_folder || "";
        els.jianyingPlatform.value = sys.jianying.platform || "macos";
      }
      if (sys.remotion) {
        els.remotionPort.value = sys.remotion.preview_port || "3001";
      }
      // 加载剪辑设置
      if (sys.editing) {
        if (els.settingPauseThreshold) {
          els.settingPauseThreshold.value = sys.editing.pause_threshold || "0.8";
        }
        if (els.settingSafetyMargin) {
          els.settingSafetyMargin.value = sys.editing.safety_margin || "0.1";
        }
      }
    }
    
    // 加载所有prompt数据
    currentPromptData = data.prompts || {};
    
    // 加载第一个prompt
    if (currentPromptData.correction) {
      loadPromptToForm(currentPromptData.correction, els);
    }
    
    console.log("[settings] loaded");
  } catch (err) {
    console.error("[settings] failed to load:", err);
  }
}

// ========== 加载Prompt到表单 ==========
function loadPromptToForm(promptData, els) {
  console.log("[settings] loading prompt data:", promptData);
  
  let systemText = "";
  let userText = "";
  
  if (promptData.system_prompt) systemText = promptData.system_prompt;
  else if (promptData.system) systemText = promptData.system;
  
  if (promptData.user_prompt) userText = promptData.user_prompt;
  else if (promptData.user) userText = promptData.user;
  
  els.promptSystem.value = systemText;
  els.promptUser.value = userText;
}

// ========== 保存设置 ==========
async function saveSettingsHandler(els) {
  try {
    // 保存系统配置
    const systemConfig = {
      jianying: {
        draft_folder: els.jianyingDraftFolder.value,
        platform: els.jianyingPlatform.value,
      },
      remotion: {
        preview_port: parseInt(els.remotionPort.value) || 3001,
      },
      editing: {
        pause_threshold: parseFloat(els.settingPauseThreshold?.value) || 0.8,
        safety_margin: parseFloat(els.settingSafetyMargin?.value) || 0.1,
      },
    };
    
    await saveConfig("system", systemConfig);
    
    // 保存当前prompt
    const promptName = els.promptSelect.value;
    const promptData = {
      system: els.promptSystem.value,
      user: els.promptUser.value,
    };
    
    await savePrompt(promptName, promptData);
    
    alert("设置保存成功！");
    closeSettingsModal(els);
  } catch (err) {
    console.error("[settings] failed to save:", err);
    alert(`保存失败: ${err.message}`);
  }
}

// ========== 自动获取路径 ==========
async function autoGetJianyingPath(els) {
  try {
    els.autoGetJianyingPath.textContent = "获取中...";
    els.autoGetJianyingPath.disabled = true;
    
    const data = await fetchAutoPath("jianying");
    
    if (data.success) {
      els.jianyingDraftFolder.value = data.path;
      els.jianyingPlatform.value = data.platform;
      if (data.exists) {
        els.jianyingPathHint.textContent = "✓ 路径已自动获取并验证存在";
        els.jianyingPathHint.style.color = "#047857";
      } else {
        els.jianyingPathHint.textContent = "⚠ 路径已获取但未找到，请手动确认";
        els.jianyingPathHint.style.color = "#f59e0b";
      }
    }
  } catch (err) {
    els.jianyingPathHint.textContent = `✗ 获取失败: ${err.message}`;
    els.jianyingPathHint.style.color = "#ef4444";
  } finally {
    els.autoGetJianyingPath.textContent = "自动获取";
    els.autoGetJianyingPath.disabled = false;
  }
}

async function autoGetChromePath(els) {
  try {
    els.autoGetChromePath.textContent = "获取中...";
    els.autoGetChromePath.disabled = true;
    
    const data = await fetchAutoPath("chrome");
    
    if (data.success) {
      els.chromePath.value = data.path;
      if (data.exists) {
        els.chromePathHint.textContent = "✓ 路径已自动获取并验证存在";
        els.chromePathHint.style.color = "#047857";
      } else {
        els.chromePathHint.textContent = "⚠ 路径已获取但未找到，请手动确认";
        els.chromePathHint.style.color = "#f59e0b";
      }
    }
  } catch (err) {
    els.chromePathHint.textContent = `✗ 获取失败: ${err.message}`;
    els.chromePathHint.style.color = "#ef4444";
  } finally {
    els.autoGetChromePath.textContent = "自动获取";
    els.autoGetChromePath.disabled = false;
  }
}

// ========== 模态窗口控制 ==========
function openSettingsModal(els) {
  els.settingsModal.classList.add("visible");
  loadSettings(els);
}

function closeSettingsModal(els) {
  els.settingsModal.classList.remove("visible");
}

// ========== 清除旧数据 ==========
async function handleClearOldData(els) {
  if (!confirm("⚠️ 确定要清除所有旧任务数据吗？\n\n这将永久删除所有历史任务文件夹及其数据，且无法恢复。")) {
    return;
  }
  
  try {
    els.clearOldDataBtn.textContent = "清除中...";
    els.clearOldDataBtn.disabled = true;
    
    const result = await clearOldData();
    
    if (result.success) {
      alert(`✅ 清除成功！\n已删除 ${result.deleted_count || 0} 个任务文件夹`);
    } else {
      alert(`⚠️ 清除部分完成：${result.message || result.error || '未知错误'}`);
    }
  } catch (err) {
    console.error("[settings] clear old data failed:", err);
    alert(`❌ 清除失败: ${err.message}`);
  } finally {
    els.clearOldDataBtn.textContent = "🗑️ 清除旧数据";
    els.clearOldDataBtn.disabled = false;
  }
}

// ========== 初始化设置功能 ==========
export function initSettings(els) {
  console.log("[initSettings] Initializing, clearOldDataBtn:", els.clearOldDataBtn ? "found" : "NOT FOUND");
  initTabs();
  
  // Prompt选择切换
  els.promptSelect.addEventListener("change", () => {
    const promptName = els.promptSelect.value;
    if (currentPromptData[promptName]) {
      loadPromptToForm(currentPromptData[promptName], els);
    }
  });
  
  // 自动获取按钮
  els.autoGetJianyingPath.addEventListener("click", () => autoGetJianyingPath(els));
  els.autoGetChromePath.addEventListener("click", () => autoGetChromePath(els));
  
  // 设置按钮事件
  els.settingsBtn.addEventListener("click", () => openSettingsModal(els));
  els.closeSettings.addEventListener("click", () => closeSettingsModal(els));
  els.saveSettings.addEventListener("click", () => saveSettingsHandler(els));
  els.resetSettings.addEventListener("click", () => {
    if (confirm("确定要重置所有设置吗？")) loadSettings(els);
  });
  
  // 清除旧数据按钮
  if (els.clearOldDataBtn) {
    console.log("[initSettings] Binding click event to clearOldDataBtn");
    els.clearOldDataBtn.onclick = function() {
      console.log("[initSettings] clearOldDataBtn clicked");
      handleClearOldData(els);
    };
  } else {
    console.warn("[initSettings] clearOldDataBtn not found, cannot bind event");
  }
  
  // 点击模态窗口外部关闭
  els.settingsModal.addEventListener("click", (e) => {
    if (e.target === els.settingsModal) closeSettingsModal(els);
  });
}

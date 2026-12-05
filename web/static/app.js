// 微信数据工作台静态界面交互脚本

const state = {
  account: '',
  accountName: '',
  currentView: 'chat',
  currentTalker: null,
  currentDisplayName: '',
  currentMemberCount: 0,
  currentMessages: [],
  filteredMessages: [],
  activeMsgType: 'all',
  activeChatDimension: 'all',
  totalMessages: 0,
  hasMoreOlder: false,
  isLoadingMore: false,
  activeDateFilter: null,

  // 会话列表与公众号折叠目录
  sessions: [],
  uncollapsedSessions: [],
  bizFolder: null, // null | 'subscription' | 'service'
  activeFilter: 'all',
  searchQuery: '',

  // 右侧档案抽屉默认收起
  drawerOpen: false,
  activePane: 'crm',
  lastCrmDossier: null,
  lastIntelReport: null,

  // 音频与灯箱
  audioPlayer: new Audio(),
  currentPlayingBtn: null,
  isSyncing: false,
  lightbox: { scale: 1, rotate: 0, posX: 0, posY: 0, isDragging: false, startX: 0, startY: 0 },

  // 朋友圈
  moments: [],
  momentsQuery: '',
  momentsTotal: 0,
  momentsOffset: 0,
  momentsHasMore: false,
  momentsLoading: false,

  // 全局设置与状态
  settings: {
    themeMode: 'light',
    accentColor: '#07c160',
    aiEnabled: false,
    wordCloudExcludeWords: [],
    exportAutomationTasks: [],
  },
  voiceModels: null,
  touchIdInfo: { available: false },
  apiServiceInfo: {},
  authToken: '',

  // AI 问答 Agent
  agentThreadId: null,
  agentThreads: [],
  agentAsking: false,

  // 灵感信箱
  inboxSource: 'all',
  inboxQuery: '',

  // 通讯录
  contactsCategory: 'friend',
  contactsQuery: '',
  contactsList: [],
  selectedContact: null,

  // 资源浏览
  resourceKind: 'image',
  resourceTalker: '',
  resourceQuery: '',
  resourceItems: [],
  resourceOffset: 0,
  resourceHasMore: false,

  // 分析、年度报告、足迹
  analyticsSubTab: 'overview',
  overviewCache: null,
  annualMode: 'annual',
  footprintMode: 'my',
};

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function formatInlineMarkdown(text) {
  if (!text) return '';
  const codeSlots = [];
  const linkSlots = [];
  let s = String(text).replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = codeSlots.length;
    codeSlots.push(`<code class="md-inline-code">${escapeHtml(code)}</code>`);
    return `\x00MDCODE${idx}\x00`;
  });
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    const idx = linkSlots.length;
    linkSlots.push(`<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`);
    return `\x00MDLINK${idx}\x00`;
  });
  s = escapeHtml(s);
  s = s.replace(/\*\*([^*\n]+?)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/__([^_\n]+?)__/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>');
  s = s.replace(/~~([^~\n]+?)~~/g, '<del>$1</del>');
  s = s.replace(/\x00MDLINK(\d+)\x00/g, (_, idx) => linkSlots[Number(idx)] || '');
  s = s.replace(/\x00MDCODE(\d+)\x00/g, (_, idx) => codeSlots[Number(idx)] || '');
  return s;
}

function renderSafeMarkdown(raw) {
  if (raw === null || raw === undefined) return '';
  const normalized = String(raw).replace(/\r\n/g, '\n').trim();
  if (!normalized) return '';

  const fenceBlocks = [];
  const withoutFences = normalized.replace(/```(?:[a-zA-Z0-9_+-]*)?\n([\s\S]*?)```/g, (_, code) => {
    const idx = fenceBlocks.length;
    fenceBlocks.push(`<pre class="md-code-block"><code>${escapeHtml(code.replace(/\n$/, ''))}</code></pre>`);
    return `\n@@MDFENCE_${idx}@@\n`;
  });

  const lines = withoutFences.split('\n');
  const out = [];
  let listMode = null; // 'ul' | 'ol' | null
  const closeList = () => {
    if (listMode) {
      out.push(`</${listMode}>`);
      listMode = null;
    }
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      closeList();
      continue;
    }

    const fenceMatch = trimmed.match(/^@@MDFENCE_(\d+)@@$/);
    if (fenceMatch) {
      closeList();
      out.push(fenceBlocks[Number(fenceMatch[1])] || '');
      continue;
    }

    // Markdown pipe table detection
    if (
      trimmed.startsWith('|') &&
      trimmed.endsWith('|') &&
      i + 1 < lines.length &&
      /^\s*\|[\s\-:|]+\|\s*$/.test(lines[i + 1])
    ) {
      closeList();
      const parseRow = (r) => r.trim().slice(1, -1).split('|').map(c => formatInlineMarkdown(c.trim()));
      const headers = parseRow(trimmed);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().startsWith('|') && lines[i].trim().endsWith('|')) {
        bodyRows.push(parseRow(lines[i]));
        i++;
      }
      i--;
      out.push(
        `<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers.map(h => `<th>${h}</th>`).join('')}</tr></thead>` +
        `<tbody>${bodyRows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
      );
      continue;
    }

    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      closeList();
      const lvl = headingMatch[1].length;
      out.push(`<div class="md-heading md-h${lvl}">${formatInlineMarkdown(headingMatch[2])}</div>`);
      continue;
    }

    if (/^([-*_]){3,}$/.test(trimmed)) {
      closeList();
      out.push('<hr class="md-hr" />');
      continue;
    }

    const quoteMatch = trimmed.match(/^>\s?(.*)$/);
    if (quoteMatch) {
      closeList();
      out.push(`<blockquote class="md-quote">${formatInlineMarkdown(quoteMatch[1])}</blockquote>`);
      continue;
    }

    const ulMatch = line.match(/^\s*[-*•]\s+(.+)$/);
    if (ulMatch) {
      if (listMode !== 'ul') {
        closeList();
        out.push('<ul class="md-list">');
        listMode = 'ul';
      }
      out.push(`<li>${formatInlineMarkdown(ulMatch[1])}</li>`);
      continue;
    }

    const olMatch = line.match(/^\s*(\d+)[.)、]\s+(.+)$/);
    if (olMatch) {
      if (listMode !== 'ol') {
        closeList();
        out.push('<ol class="md-list">');
        listMode = 'ol';
      }
      out.push(`<li value="${Number(olMatch[1])}">${formatInlineMarkdown(olMatch[2])}</li>`);
      continue;
    }

    closeList();
    out.push(`<p class="md-p">${formatInlineMarkdown(trimmed)}</p>`);
  }
  closeList();
  return out.join('');
}

function showToast(msg, duration = 2600) {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = msg;
  toast.classList.add('show');
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.remove('show'), duration);
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n <= 0) return '0 B';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatShortSessionTime(dtStr) {
  if (!dtStr) return '';
  const parts = dtStr.split(' ');
  const datePart = parts[0] || '';
  const timePart = (parts[1] || '').slice(0, 5);
  const today = new Date().toISOString().slice(0, 10);
  if (datePart === today) return timePart;
  if (datePart.slice(0, 4) === today.slice(0, 4)) return datePart.slice(5);
  return datePart.slice(2);
}

function getAvatarColor(name) {
  const palette = ['#3b82f6', '#0d9488', '#6366f1', '#10b981', '#8b5cf6', '#d97706', '#0284c7', '#e11d48'];
  let hash = 0;
  const s = String(name || '');
  for (let i = 0; i < s.length; i++) {
    hash = s.charCodeAt(i) + ((hash << 5) - hash);
  }
  return palette[Math.abs(hash) % palette.length];
}

// 统一 API 请求封装（自动附带同源 JSON 头与应用锁状态拦截）
async function apiFetch(url, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  if (state.authToken) {
    headers['X-Workbench-Token'] = state.authToken;
  }
  if (options.method === 'POST' && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  const resp = await fetch(url, Object.assign({ cache: 'no-store' }, options, { headers }));
  if (resp.status === 423) {
    showLockScreen();
    throw new Error('工作台已锁定');
  }
  return resp;
}

// 外观主题应用（浅色 / 深色 / 跟随系统 + 主题强调色）
function applyTheme(themeMode, accentColor) {
  const mode = themeMode || state.settings.themeMode || 'light';
  const accent = accentColor || state.settings.accentColor || '#07c160';
  state.settings.themeMode = mode;
  state.settings.accentColor = accent;

  let effective = mode;
  if (mode === 'system') {
    effective = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.setAttribute('data-theme', effective);
  document.documentElement.style.setProperty('--accent-color', accent);
  document.documentElement.style.setProperty('--accent-hover', accent);

  const moon = document.getElementById('iconThemeMoon');
  const sun = document.getElementById('iconThemeSun');
  if (moon && sun) {
    moon.style.display = effective === 'dark' ? 'none' : 'block';
    sun.style.display = effective === 'dark' ? 'block' : 'none';
  }
}

// ==========================================================================
// 启动与初始化
// ==========================================================================
let appInitialized = false;
let lightboxControlsInitialized = false;

async function initializeApp() {
  if (appInitialized) return;
  appInitialized = true;

  try {
    setupLightboxControls();
  } catch (e) {
    console.error('灯箱初始化异常', e);
  }
  try {
    setupEventListeners();
  } catch (e) {
    console.error('事件绑定异常', e);
  }

  if (window.matchMedia) {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      if (state.settings.themeMode === 'system') {
        applyTheme('system', state.settings.accentColor);
      }
    });
  }

  await checkAuthAndBoot();
  setInterval(autoSyncCheck, 4000);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initializeApp, { once: true });
} else {
  initializeApp();
}
window.addEventListener('pageshow', () => initializeApp());
window.setTimeout(() => initializeApp(), 0);

async function checkAuthAndBoot() {
  try {
    const res = await fetch(`/api/auth/status?_=${Date.now()}`, { cache: 'no-store' });
    const data = await res.json();
    if (data.status === 'ok') {
      state.touchIdInfo = data.touch_id || { available: false };
      applyTheme(data.theme_mode || 'light', data.accent_color || '#07c160');
      const btnQuickLock = document.getElementById('btnQuickLock');
      if (btnQuickLock) {
        btnQuickLock.style.display = data.auth_enabled ? 'flex' : 'none';
      }
      if (data.locked) {
        showLockScreen(data);
        return;
      }
    }
  } catch (e) {}

  hideLockScreen();
  await bootDataAfterUnlock();
}

async function bootDataAfterUnlock() {
  loadSettingsState().catch(() => {});
  checkStatus().catch(() => {});
  await loadSessions();
}

function showLockScreen(authMeta = null) {
  const overlay = document.getElementById('appLockOverlay');
  const touchBtn = document.getElementById('btnUnlockTouchId');
  const errEl = document.getElementById('lockErrorMsg');
  if (errEl) errEl.textContent = '';
  if (overlay) overlay.style.display = 'flex';
  const canTouch = authMeta
    ? Boolean(authMeta.use_touch_id && authMeta.touch_id && authMeta.touch_id.available)
    : Boolean(state.settings.authUseTouchId && state.touchIdInfo && state.touchIdInfo.available);
  if (touchBtn) touchBtn.style.display = canTouch ? 'inline-flex' : 'none';
  const input = document.getElementById('lockPasswordInput');
  if (input) {
    input.value = '';
    setTimeout(() => input.focus(), 50);
  }
}

function hideLockScreen() {
  const overlay = document.getElementById('appLockOverlay');
  if (overlay) overlay.style.display = 'none';
}

async function loadSettingsState() {
  const res = await apiFetch(`/api/settings?_=${Date.now()}`);
  const data = await res.json();
  if (data.status === 'ok') {
    state.settings = Object.assign(state.settings, data.settings || {});
    state.voiceModels = data.voice_models || null;
    state.touchIdInfo = data.touch_id || { available: false };
    state.apiServiceInfo = data.api_service || {};
    applyTheme(state.settings.themeMode, state.settings.accentColor);
    const btnQuickLock = document.getElementById('btnQuickLock');
    if (btnQuickLock) {
      btnQuickLock.style.display = (state.settings.authEnabled && state.settings.hasPassword) ? 'flex' : 'none';
    }
    updateAiGateIndicators();
  }
}

function updateAiGateIndicators() {
  const badge = document.getElementById('agentAiGateBadge');
  const banner = document.getElementById('agentGateBanner');
  const on = Boolean(state.settings.aiEnabled);
  if (badge) {
    badge.textContent = on ? `AI 已开启 (${state.settings.aiModel || '默认模型'})` : 'AI 默认关闭';
    badge.classList.toggle('on', on);
  }
  if (banner) {
    banner.style.display = on ? 'none' : 'flex';
  }
}

// ==========================================================================
// 全局事件监听绑定
// ==========================================================================
function setupEventListeners() {
  // 左侧窄图标导航栏切换
  document.querySelectorAll('.rail-btn[data-view]').forEach(btn => {
    btn.addEventListener('click', () => switchView(btn.dataset.view));
  });

  // 快捷主题切换
  const btnQuickTheme = document.getElementById('btnQuickTheme');
  if (btnQuickTheme) {
    btnQuickTheme.addEventListener('click', async () => {
      const current = document.documentElement.getAttribute('data-theme') || 'light';
      const next = current === 'dark' ? 'light' : 'dark';
      applyTheme(next, state.settings.accentColor);
      try {
        await apiFetch('/api/settings', {
          method: 'POST',
          body: JSON.stringify({ themeMode: next }),
        });
      } catch (e) {}
    });
  }

  // 立即锁定按钮
  const btnQuickLock = document.getElementById('btnQuickLock');
  if (btnQuickLock) {
    btnQuickLock.addEventListener('click', async () => {
      try {
        await apiFetch('/api/auth/lock', { method: 'POST', body: '{}' });
        state.authToken = '';
        showLockScreen();
      } catch (e) {}
    });
  }

  // 解锁表单
  const btnUnlockPwd = document.getElementById('btnUnlockPassword');
  const lockInput = document.getElementById('lockPasswordInput');
  const unlockWithPwd = async () => {
    const pwd = lockInput ? lockInput.value : '';
    const errEl = document.getElementById('lockErrorMsg');
    if (!pwd) {
      if (errEl) errEl.textContent = '请输入密码';
      return;
    }
    try {
      const res = await fetch('/api/auth/unlock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pwd }),
      });
      const data = await res.json();
      if (res.ok && data.status === 'ok') {
        state.authToken = data.token || '';
        hideLockScreen();
        await bootDataAfterUnlock();
      } else if (errEl) {
        errEl.textContent = data.error || '密码错误';
      }
    } catch (e) {
      if (errEl) errEl.textContent = e.message;
    }
  };
  if (btnUnlockPwd) btnUnlockPwd.addEventListener('click', unlockWithPwd);
  if (lockInput) {
    lockInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') unlockWithPwd();
    });
  }

  const btnUnlockTouchId = document.getElementById('btnUnlockTouchId');
  if (btnUnlockTouchId) {
    btnUnlockTouchId.addEventListener('click', async () => {
      const errEl = document.getElementById('lockErrorMsg');
      if (errEl) errEl.textContent = '正在等待系统 Touch ID 指纹验证...';
      try {
        const res = await fetch('/api/auth/touchid', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        });
        const data = await res.json();
        if (res.ok && data.status === 'ok') {
          state.authToken = data.token || '';
          hideLockScreen();
          await bootDataAfterUnlock();
        } else if (errEl) {
          errEl.textContent = data.error || 'Touch ID 验证未通过';
        }
      } catch (e) {
        if (errEl) errEl.textContent = e.message;
      }
    });
  }

  // 会话搜索框与 ⌘K
  const searchInput = document.getElementById('sessionSearchInput');
  const clearBtn = document.getElementById('btnClearSearch');
  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      state.searchQuery = e.target.value.trim();
      if (clearBtn) clearBtn.style.display = state.searchQuery ? 'block' : 'none';
      loadSessions(true);
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      searchInput.value = '';
      state.searchQuery = '';
      clearBtn.style.display = 'none';
      loadSessions(true);
    });
  }
  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (state.currentView === 'chat' && searchInput) {
        searchInput.focus();
        searchInput.select();
      }
    }
  });

  // 手动同步按钮
  const btnManualSync = document.getElementById('btnManualSync');
  if (btnManualSync) {
    btnManualSync.addEventListener('click', async () => {
      showToast('正在检查增量同步...');
      try {
        const res = await apiFetch('/api/sync', { method: 'POST', body: '{}' });
        const data = await res.json();
        if (data.status === 'ok') {
          await loadSessions(true);
          showToast(`同步检查完成（更新 ${data.result?.synced_count || 0} 个库）`);
        } else {
          showToast('同步未完全成功');
        }
      } catch (e) {
        showToast('同步失败: ' + e.message);
      }
    });
  }

  // 折叠公众号二级目录返回
  const btnBizBack = document.getElementById('btnBizFolderBack');
  if (btnBizBack) {
    btnBizBack.addEventListener('click', () => {
      state.bizFolder = null;
      document.getElementById('bizFolderBar').style.display = 'none';
      document.getElementById('sessionFilterTabs').style.display = 'flex';
      loadSessions(true);
    });
  }

  // 会话分类标签
  document.querySelectorAll('#sessionFilterTabs .filter-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#sessionFilterTabs .filter-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.activeFilter = tab.dataset.type;
      state.bizFolder = null;
      document.getElementById('bizFolderBar').style.display = 'none';
      loadSessions(true);
    });
  });

  // 聊天顶部单行线性控件
  document.querySelectorAll('.type-pill').forEach(pill => {
    pill.addEventListener('click', () => {
      document.querySelectorAll('.type-pill').forEach(p => p.classList.remove('active'));
      pill.classList.add('active');
      state.activeMsgType = pill.dataset.mtype;
      applyMessageFilters();
    });
  });

  const dimSelect = document.getElementById('chatDimSelect');
  if (dimSelect) {
    dimSelect.addEventListener('change', (e) => {
      state.activeChatDimension = e.target.value || 'all';
      applyMessageFilters();
    });
  }

  const datePicker = document.getElementById('chatDatePicker');
  if (datePicker) {
    datePicker.addEventListener('change', (e) => {
      const val = e.target.value;
      if (val && state.currentTalker) {
        selectSession(state.currentTalker, state.currentDisplayName, val);
      }
    });
  }

  const btnChatAiSummary = document.getElementById('btnChatAiSummary');
  if (btnChatAiSummary) {
    btnChatAiSummary.addEventListener('click', () => triggerChatSummary(state.currentTalker));
  }

  const btnGallery = document.getElementById('btnOpenGallery');
  if (btnGallery) btnGallery.addEventListener('click', openMediaGallery);
  const btnCloseGallery = document.getElementById('btnCloseGallery');
  if (btnCloseGallery) {
    btnCloseGallery.addEventListener('click', () => {
      document.getElementById('mediaGalleryModal').style.display = 'none';
    });
  }

  const btnCloseVideo = document.getElementById('btnCloseVideoModal');
  if (btnCloseVideo) {
    btnCloseVideo.addEventListener('click', () => {
      const vp = document.getElementById('resourceVideoPlayer');
      if (vp) {
        vp.pause();
        vp.src = '';
      }
      document.getElementById('videoPreviewModal').style.display = 'none';
    });
  }

  const btnAnalytics = document.getElementById('btnOpenAnalytics');
  if (btnAnalytics) btnAnalytics.addEventListener('click', openSessionAnalyticsModal);
  const btnCloseAnalytics = document.getElementById('btnCloseAnalytics');
  if (btnCloseAnalytics) {
    btnCloseAnalytics.addEventListener('click', () => {
      document.getElementById('analyticsReportModal').style.display = 'none';
    });
  }

  // 导出下拉
  const exportToggle = document.getElementById('btnExportToggle');
  const exportMenu = document.getElementById('exportMenu');
  if (exportToggle && exportMenu) {
    exportToggle.addEventListener('click', (e) => {
      e.stopPropagation();
      exportMenu.classList.toggle('show');
    });
    document.addEventListener('click', () => exportMenu.classList.remove('show'));
    document.querySelectorAll('.dropdown-item[data-export]').forEach(item => {
      item.addEventListener('click', (e) => {
        e.preventDefault();
        handleExport(item.dataset.export);
      });
    });
  }

  // 右侧「档案」面板滑出/收起（默认收起）
  const btnToggleInspector = document.getElementById('btnToggleInspector');
  if (btnToggleInspector) {
    btnToggleInspector.addEventListener('click', () => {
      setDrawerOpen(!state.drawerOpen);
    });
  }
  const btnCloseDrawer = document.getElementById('btnCloseDrawer');
  if (btnCloseDrawer) {
    btnCloseDrawer.addEventListener('click', () => setDrawerOpen(false));
  }

  document.querySelectorAll('.drawer-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      openDrawer(tab.dataset.pane);
    });
  });

  // CRM / Intel / 收藏夹操作
  const btnCopyCrm = document.getElementById('btnCopyCrmSummary');
  if (btnCopyCrm) btnCopyCrm.addEventListener('click', copyCrmSummary);
  const btnAnalyzeCrm = document.getElementById('btnAnalyzeCrm');
  if (btnAnalyzeCrm) btnAnalyzeCrm.addEventListener('click', () => handleAnalyzeCrm(false));
  const btnSaveCrm = document.getElementById('btnSaveCrmToKb');
  if (btnSaveCrm) btnSaveCrm.addEventListener('click', () => handleSaveToKb('crm'));

  const btnAnalyzeIntel = document.getElementById('btnAnalyzeIntel');
  if (btnAnalyzeIntel) btnAnalyzeIntel.addEventListener('click', () => handleAnalyzeIntel(false));
  const btnSaveIntel = document.getElementById('btnSaveIntelToKb');
  if (btnSaveIntel) btnSaveIntel.addEventListener('click', () => handleSaveToKb('intel'));

  const kbSearch = document.getElementById('kbSearchInput');
  if (kbSearch) {
    kbSearch.addEventListener('input', (e) => filterKnowledge(e.target.value.trim().toLowerCase()));
  }

  // 气泡内点击代理（大图预览 + 悬停按钮：复制 / AI解析 / 记约定 / 记报价 / 星标）
  const messagesContainer = document.getElementById('messagesContainer');
  if (messagesContainer) {
    messagesContainer.addEventListener('click', (e) => {
      let target = e.target;
      if (target && target.nodeType !== 1) target = target.parentElement;
      const dockBtn = target && target.closest ? target.closest('.action-dock-btn') : null;
      if (!dockBtn) return;
      e.preventDefault();
      e.stopPropagation();
      const wrap = dockBtn.closest('.msg-bubble-wrap');
      if (!wrap) return;
      const localId = Number(wrap.dataset.localid || 0);
      const time = wrap.dataset.time || '';
      const sender = wrap.dataset.sender || '';
      const act = dockBtn.dataset.act;
      const bubble = wrap.querySelector('.msg-bubble');
      const text = bubble ? (bubble.innerText || bubble.textContent || '').trim() : '';

      if (act === 'copy') {
        copyTextToClipboard(text, '已复制消息文本');
      } else if (act === 'aiparse') {
        triggerDeepMessageParse(state.currentTalker, localId);
      } else if (act === 'commit') {
        addMsgToCommitments(sender, text, time);
      } else if (act === 'fin') {
        addMsgToFinancials(sender, text, time);
      } else if (act === 'star') {
        toggleStarMessage(localId, dockBtn, wrap);
      }
    });
  }

  // 朋友圈事件
  const momentsSearch = document.getElementById('momentsSearchInput');
  if (momentsSearch) {
    let mTimer = null;
    momentsSearch.addEventListener('input', (e) => {
      clearTimeout(mTimer);
      mTimer = setTimeout(() => {
        state.momentsQuery = e.target.value.trim();
        loadMoments(true);
      }, 260);
    });
  }
  const btnRefreshMoments = document.getElementById('btnRefreshMoments');
  if (btnRefreshMoments) btnRefreshMoments.addEventListener('click', () => loadMoments(true));
  const btnLoadMoreMoments = document.getElementById('btnLoadMoreMoments');
  if (btnLoadMoreMoments) btnLoadMoreMoments.addEventListener('click', () => loadMoments(false));

  // AI Agent 页事件
  document.querySelectorAll('[data-goto-settings]').forEach(btn => {
    btn.addEventListener('click', () => switchView('settings'));
  });
  const btnNewThread = document.getElementById('btnNewAgentThread');
  if (btnNewThread) {
    btnNewThread.addEventListener('click', () => {
      state.agentThreadId = null;
      renderAgentWelcome();
      renderAgentThreadList();
    });
  }
  const btnSendAgent = document.getElementById('btnSendAgentQuestion');
  const agentInput = document.getElementById('agentQuestionInput');
  if (btnSendAgent) btnSendAgent.addEventListener('click', () => sendAgentQuestion());
  if (agentInput) {
    agentInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendAgentQuestion();
      }
    });
  }
  document.getElementById('agentMessagesBox')?.addEventListener('click', (e) => {
    const chip = e.target.closest?.('.prompt-chip');
    if (chip && agentInput) {
      agentInput.value = chip.dataset.prompt || '';
      sendAgentQuestion();
    }
    const cit = e.target.closest?.('.citation-chip');
    if (cit && cit.dataset.talker) {
      selectSession(cit.dataset.talker, cit.dataset.session || cit.dataset.talker);
    }
  });

  // 灵感信箱事件
  document.querySelectorAll('#inboxSourceTabs .seg-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#inboxSourceTabs .seg-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.inboxSource = tab.dataset.src;
      loadInboxRecords();
    });
  });
  const inboxSearch = document.getElementById('inboxSearchInput');
  if (inboxSearch) {
    inboxSearch.addEventListener('input', (e) => {
      state.inboxQuery = e.target.value.trim();
      loadInboxRecords();
    });
  }
  document.getElementById('btnMarkAllInsightsRead')?.addEventListener('click', async () => {
    await apiFetch('/api/insights/mark_read', { method: 'POST', body: JSON.stringify({ mark_all: true }) });
    await loadInboxRecords();
    checkStatus();
    showToast('已全部标为已读');
  });
  document.getElementById('btnScanSilentContacts')?.addEventListener('click', () => {
    const panel = document.getElementById('silentContactsPanel');
    if (panel) panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
    if (panel && panel.style.display === 'block') loadSilentContacts(false);
  });
  document.getElementById('btnRefreshSilentLocal')?.addEventListener('click', () => loadSilentContacts(false));
  document.getElementById('btnGenerateSilentAi')?.addEventListener('click', () => loadSilentContacts(true));
  document.getElementById('btnQuickGroupSummary')?.addEventListener('click', () => {
    const sel = document.getElementById('inboxGroupQuickSelect');
    if (sel && sel.value) triggerChatSummary(sel.value);
    else showToast('请先在下拉框选择一个群聊');
  });

  // 通讯录事件
  document.querySelectorAll('#contactsCategoryTabs .filter-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#contactsCategoryTabs .filter-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.contactsCategory = tab.dataset.cat;
      loadContactsPage();
    });
  });
  const contactsSearch = document.getElementById('contactsSearchInput');
  if (contactsSearch) {
    let cTimer = null;
    contactsSearch.addEventListener('input', (e) => {
      clearTimeout(cTimer);
      cTimer = setTimeout(() => {
        state.contactsQuery = e.target.value.trim();
        loadContactsPage();
      }, 220);
    });
  }

  // 资源浏览事件
  document.querySelectorAll('#resourceKindTabs .seg-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#resourceKindTabs .seg-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.resourceKind = tab.dataset.rkind;
      loadResourcesPage(true);
    });
  });
  document.getElementById('resourceSessionSelect')?.addEventListener('change', (e) => {
    state.resourceTalker = e.target.value;
    loadResourcesPage(true);
  });
  const resSearch = document.getElementById('resourceSearchInput');
  if (resSearch) {
    let rTimer = null;
    resSearch.addEventListener('input', (e) => {
      clearTimeout(rTimer);
      rTimer = setTimeout(() => {
        state.resourceQuery = e.target.value.trim();
        loadResourcesPage(true);
      }, 250);
    });
  }
  document.getElementById('btnLoadMoreResources')?.addEventListener('click', () => loadResourcesPage(false));

  // 聊天分析页事件
  document.querySelectorAll('#analyticsSubTabs .seg-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#analyticsSubTabs .seg-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.analyticsSubTab = tab.dataset.atab;
      renderAnalyticsView();
    });
  });
  document.getElementById('analyticsTargetSelect')?.addEventListener('change', () => renderAnalyticsView());
  document.getElementById('btnRefreshAnalytics')?.addEventListener('click', () => {
    state.overviewCache = null;
    renderAnalyticsView();
  });

  // 年度回顾与双人纪念事件
  document.querySelectorAll('#annualModeTabs .seg-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#annualModeTabs .seg-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.annualMode = tab.dataset.amode;
      const dualSel = document.getElementById('dualPartnerSelect');
      if (dualSel) dualSel.style.display = state.annualMode === 'dual' ? 'inline-block' : 'none';
      loadAnnualOrDualReport();
    });
  });
  document.getElementById('annualYearSelect')?.addEventListener('change', loadAnnualOrDualReport);
  document.getElementById('dualPartnerSelect')?.addEventListener('change', loadAnnualOrDualReport);
  document.getElementById('btnGenerateAnnual')?.addEventListener('click', loadAnnualOrDualReport);

  // 我的足迹与关系时间线事件
  document.querySelectorAll('#footprintModeTabs .seg-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#footprintModeTabs .seg-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      state.footprintMode = tab.dataset.fmode;
      document.getElementById('footprintMyControls').style.display = state.footprintMode === 'my' ? 'flex' : 'none';
      document.getElementById('footprintRelationControls').style.display = state.footprintMode === 'relation' ? 'flex' : 'none';
      loadFootprintOrRelation();
    });
  });
  document.getElementById('footprintDaysSelect')?.addEventListener('change', loadFootprintOrRelation);
  document.getElementById('relationPartnerSelect')?.addEventListener('change', loadFootprintOrRelation);
  document.getElementById('btnFootprintAiSummary')?.addEventListener('click', generateFootprintAiSummary);
  document.getElementById('btnExportFootprintCsv')?.addEventListener('click', () => exportFootprintFile('csv'));
  document.getElementById('btnExportFootprintJson')?.addEventListener('click', () => exportFootprintFile('json'));

  // 保存设置按钮
  document.getElementById('btnSaveAllSettings')?.addEventListener('click', saveSettingsFromForm);
}

// ==========================================================================
// 左侧导航切换（11 大功能页）
// ==========================================================================
function switchView(viewName) {
  state.currentView = viewName;

  document.querySelectorAll('.rail-btn[data-view]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.view === viewName);
  });

  // 仅在聊天视图展示会话侧栏与档案抽屉
  const chatSidebar = document.getElementById('chatSessionSidebar');
  const drawer = document.getElementById('inspectorDrawer');
  if (chatSidebar) chatSidebar.style.display = viewName === 'chat' ? 'flex' : 'none';
  if (drawer) drawer.style.display = (viewName === 'chat' && state.drawerOpen) ? 'flex' : 'none';

  const mapIds = {
    chat: 'viewChat',
    agent: 'viewAgent',
    moments: 'viewMoments',
    inbox: 'viewInbox',
    contacts: 'viewContacts',
    resources: 'viewResources',
    analytics: 'viewAnalytics',
    annual: 'viewAnnual',
    footprint: 'viewFootprint',
    export: 'viewExport',
    settings: 'viewSettings',
  };
  Object.entries(mapIds).forEach(([k, domId]) => {
    const el = document.getElementById(domId);
    if (el) el.style.display = k === viewName ? 'flex' : 'none';
  });

  if (viewName === 'moments') {
    if (state.moments.length === 0) loadMoments(true);
  } else if (viewName === 'agent') {
    initAgentView();
  } else if (viewName === 'inbox') {
    initInboxView();
  } else if (viewName === 'contacts') {
    loadContactsPage();
  } else if (viewName === 'resources') {
    populateSessionDropdown('resourceSessionSelect', true);
    loadResourcesPage(true);
  } else if (viewName === 'analytics') {
    renderAnalyticsView();
  } else if (viewName === 'annual') {
    initAnnualView();
  } else if (viewName === 'footprint') {
    initFootprintView();
  } else if (viewName === 'export') {
    renderExportAndBackupPage();
  } else if (viewName === 'settings') {
    renderSettingsPage();
  }
}

function setDrawerOpen(open) {
  state.drawerOpen = Boolean(open);
  const drawer = document.getElementById('inspectorDrawer');
  const btn = document.getElementById('btnToggleInspector');
  if (drawer) drawer.style.display = (state.currentView === 'chat' && state.drawerOpen) ? 'flex' : 'none';
  if (btn) btn.classList.toggle('active', state.drawerOpen);
  if (state.drawerOpen && state.currentTalker) {
    if (state.currentTalker.endsWith('@chatroom')) {
      openDrawer('intel');
      handleAnalyzeIntel(true);
    } else {
      openDrawer('crm');
      handleAnalyzeCrm(true);
    }
  }
}

function openDrawer(targetPane = 'crm') {
  state.drawerOpen = true;
  const drawer = document.getElementById('inspectorDrawer');
  const btn = document.getElementById('btnToggleInspector');
  if (drawer) drawer.style.display = 'flex';
  if (btn) btn.classList.add('active');
  document.querySelectorAll('.drawer-tab').forEach(t => {
    t.classList.toggle('active', t.dataset.pane === targetPane);
  });
  document.querySelectorAll('.pane-content').forEach(p => p.classList.remove('active'));
  state.activePane = targetPane;
  const pane = document.getElementById(`pane${targetPane.charAt(0).toUpperCase() + targetPane.slice(1)}`);
  if (pane) pane.classList.add('active');
  if (targetPane === 'knowledge') loadKnowledge();
}

// ==========================================================================
// 状态心跳与后台自动同步
// ==========================================================================
async function checkStatus() {
  try {
    const res = await apiFetch(`/api/status?_=${Date.now()}`);
    const data = await res.json();
    if (data.status === 'ok') {
      state.account = data.account || '';
      state.accountName = data.account_name || '';
      const wxidEl = document.getElementById('userWxid');
      if (wxidEl) wxidEl.textContent = data.account_name || data.account || '本地微信';
      const badge = document.getElementById('myAvatarBadge');
      if (badge && data.account_name) badge.textContent = data.account_name[0];
      const dot = document.getElementById('statusDot');
      if (dot) dot.className = 'rail-status-dot online';
      const stText = document.getElementById('statusText');
      if (stText) stText.textContent = data.needs_sync ? '待同步' : '已同步';

      const unreadBadge = document.getElementById('inboxUnreadBadge');
      if (unreadBadge) {
        const unread = Number(data.unread_insights || 0);
        unreadBadge.textContent = unread > 99 ? '99+' : String(unread);
        unreadBadge.style.display = unread > 0 ? 'flex' : 'none';
      }
    }
  } catch (e) {}
}

async function autoSyncCheck() {
  if (state.isSyncing) return;
  const overlay = document.getElementById('appLockOverlay');
  if (overlay && overlay.style.display !== 'none') return;

  try {
    const res = await apiFetch(`/api/status?_=${Date.now()}`);
    const data = await res.json();
    if (data.status === 'ok' && data.needs_sync) {
      state.isSyncing = true;
      const dot = document.getElementById('statusDot');
      const stText = document.getElementById('statusText');
      if (dot) dot.className = 'rail-status-dot syncing';
      if (stText) stText.textContent = '同步中...';

      const syncRes = await apiFetch(`/api/sync?_=${Date.now()}`, { method: 'POST', body: '{}' });
      const syncData = await syncRes.json();
      if (syncData.status === 'ok') {
        await loadSessions(true);
        if (state.currentView === 'chat' && state.currentTalker) {
          await silentRefreshCurrentChat();
        }
        if (dot) dot.className = 'rail-status-dot online';
        if (stText) stText.textContent = '已同步';
      }
    }
  } catch (e) {
  } finally {
    state.isSyncing = false;
  }
}

// ==========================================================================
// 会话列表与折叠订阅号/服务号渲染
// ==========================================================================
async function loadSessions(silent = false) {
  const listEl = document.getElementById('sessionList');
  try {
    const params = new URLSearchParams({ limit: '500', offset: '0' });
    if (state.bizFolder) {
      params.set('biz_folder', state.bizFolder);
    } else {
      params.set('type', state.activeFilter || 'all');
      if (state.searchQuery) params.set('search', state.searchQuery);
    }

    const res = await apiFetch(`/api/sessions?${params.toString()}&_=${Date.now()}`);
    const data = await res.json();
    if (data.status !== 'ok') throw new Error(data.error || '读取会话失败');

    state.sessions = data.sessions || [];
    if (!state.bizFolder && state.activeFilter === 'all' && !state.searchQuery) {
      // Cache non-folder sessions for selectors across views
      state.uncollapsedSessions = state.sessions.filter(s => !s.is_biz_folder);
    }

    if (state.bizFolder) {
      const folderCnt = document.getElementById('bizFolderCount');
      if (folderCnt) folderCnt.textContent = `共 ${data.total || state.sessions.length} 个账号`;
    }

    renderSessions();

    if (!silent && !state.currentTalker && state.sessions.length > 0) {
      const firstRegular = state.sessions.find(s => !s.is_biz_folder) || state.sessions[0];
      if (firstRegular && !firstRegular.is_biz_folder) {
        selectSession(firstRegular.username, firstRegular.display_name);
      }
    }
  } catch (err) {
    if (!silent && listEl) {
      listEl.innerHTML = `<div class="pane-placeholder">读取会话失败: ${escapeHtml(err.message)}</div>`;
    }
  }
}

function renderSessions() {
  const listEl = document.getElementById('sessionList');
  if (!listEl) return;
  if (!state.sessions || state.sessions.length === 0) {
    listEl.innerHTML = `<div class="pane-placeholder">无匹配会话</div>`;
    return;
  }

  listEl.innerHTML = state.sessions.map(s => {
    const isFolder = Boolean(s.is_biz_folder);
    const isActive = !isFolder && s.username === state.currentTalker ? 'active' : '';
    const timeStr = formatShortSessionTime(s.last_time);
    const unread = Number(s.unread_count || 0);
    const unreadHtml = unread > 0
      ? `<span class="unread-dot-badge">${unread > 99 ? '99+' : unread}</span>`
      : '';

    let avatarHtml = '';
    if (isFolder && s.folder_type === 'subscription') {
      avatarHtml = `
        <div class="session-avatar biz-sub-folder">
          <svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="2"/><line x1="8" y1="9" x2="16" y2="9"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="12" y2="17"/></svg>
        </div>
      `;
    } else if (isFolder && s.folder_type === 'service') {
      avatarHtml = `
        <div class="session-avatar biz-srv-folder">
          <svg viewBox="0 0 24 24"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
        </div>
      `;
    } else {
      const initial = (s.display_name || s.username || '?')[0].toUpperCase();
      const bg = getAvatarColor(s.display_name || s.username);
      avatarHtml = s.avatar_url ? `
        <div class="session-avatar" style="background: ${bg}">
          <img src="${escapeHtml(s.avatar_url)}" class="session-avatar-img" loading="lazy" onerror="this.style.display='none'; this.nextElementSibling.style.display='flex';" />
          <span style="display:none; width:100%; height:100%; align-items:center; justify-content:center;">${escapeHtml(initial)}</span>
        </div>
      ` : `
        <div class="session-avatar" style="background: ${bg}">${escapeHtml(initial)}</div>
      `;
    }

    return `
      <div class="session-item ${isActive}"
           data-username="${escapeHtml(s.username)}"
           data-name="${escapeHtml(s.display_name)}"
           data-folder="${isFolder ? escapeHtml(s.folder_type) : ''}">
        <div class="session-avatar-box">
          ${avatarHtml}
          ${unreadHtml}
        </div>
        <div class="session-content">
          <div class="session-title-row">
            <span class="session-name" title="${escapeHtml(s.display_name)}">${escapeHtml(s.display_name)}</span>
            <span class="session-time">${escapeHtml(timeStr)}</span>
          </div>
          <div class="session-snippet" title="${escapeHtml(s.summary || '')}">${escapeHtml(s.summary || '暂无消息')}</div>
        </div>
      </div>
    `;
  }).join('');

  listEl.querySelectorAll('.session-item').forEach(item => {
    item.addEventListener('click', async () => {
      const folderType = item.dataset.folder;
      if (folderType) {
        // 点进「订阅号消息」或「服务号」折叠夹
        state.bizFolder = folderType;
        const bar = document.getElementById('bizFolderBar');
        const titleEl = document.getElementById('bizFolderTitle');
        if (bar) bar.style.display = 'flex';
        if (titleEl) titleEl.textContent = folderType === 'subscription' ? '返回 · 订阅号消息' : '返回 · 服务号';
        document.getElementById('sessionFilterTabs').style.display = 'none';
        await loadSessions(true);
        if (state.sessions.length > 0) {
          selectSession(state.sessions[0].username, state.sessions[0].display_name);
        }
        return;
      }
      selectSession(item.dataset.username, item.dataset.name);
    });
  });
}

// ==========================================================================
// 选中会话并渲染消息流（含只读防撤回还原展示）
// ==========================================================================
async function selectSession(username, displayName, targetDate = null) {
  state.currentTalker = username;
  state.currentDisplayName = displayName;
  state.activeDateFilter = targetDate;
  state.isLoadingMore = false;

  if (state.currentView !== 'chat') {
    switchView('chat');
  }

  document.querySelectorAll('.session-item').forEach(el => {
    el.classList.toggle('active', el.dataset.username === username);
  });

  document.getElementById('currentChatTitle').textContent = displayName;
  document.getElementById('currentChatSubtitle').textContent = '正在读取本地只读记录...';
  document.getElementById('chatHeaderTools').style.display = 'flex';

  state.activeChatDimension = 'all';
  const dimSelect = document.getElementById('chatDimSelect');
  if (dimSelect) dimSelect.value = 'all';

  const container = document.getElementById('messagesContainer');
  container.innerHTML = `<div class="wx-empty-chat"><p>正在加载记录...</p></div>`;

  try {
    let url = `/api/messages?talker=${encodeURIComponent(username)}&limit=500&offset=0`;
    if (targetDate) url += `&date=${encodeURIComponent(targetDate)}`;
    const res = await apiFetch(url);
    const data = await res.json();
    if (data.status === 'ok') {
      state.currentDisplayName = data.display_name || displayName;
      state.currentMemberCount = Number(data.member_count || 0);
      state.currentMessages = data.messages || [];
      state.totalMessages = data.total_count || state.currentMessages.length;
      state.hasMoreOlder = (!targetDate && state.totalMessages > state.currentMessages.length);

      const titleSuffix = (username.endsWith('@chatroom') && state.currentMemberCount > 0)
        ? ` (${state.currentMemberCount})`
        : '';
      document.getElementById('currentChatTitle').textContent = `${state.currentDisplayName}${titleSuffix}`;

      updateSubtitleText();
      applyMessageFilters(false);

      // 若右侧「档案」抽屉当前处于展开态，自动同步刷新当前对象档案
      if (state.drawerOpen) {
        if (username.endsWith('@chatroom')) {
          handleAnalyzeIntel(true);
        } else {
          handleAnalyzeCrm(true);
        }
      }
    } else {
      container.innerHTML = `<div class="pane-placeholder">读取失败: ${escapeHtml(data.error || '')}</div>`;
    }
  } catch (err) {
    container.innerHTML = `<div class="pane-placeholder">读取失败: ${escapeHtml(err.message)}</div>`;
  }
}

async function silentRefreshCurrentChat() {
  if (!state.currentTalker || state.activeDateFilter) return;
  try {
    const res = await apiFetch(`/api/messages?talker=${encodeURIComponent(state.currentTalker)}&limit=500&offset=0`);
    const data = await res.json();
    if (data.status === 'ok' && data.messages) {
      const oldLast = state.currentMessages[state.currentMessages.length - 1]?.local_id;
      const newLast = data.messages[data.messages.length - 1]?.local_id;
      if (oldLast !== newLast) {
        state.currentMessages = data.messages;
        state.totalMessages = data.total_count || data.count;
        updateSubtitleText();
        applyMessageFilters(true);
      }
    }
  } catch (e) {}
}

function updateSubtitleText() {
  const sub = document.getElementById('currentChatSubtitle');
  if (!sub) return;
  const loaded = state.currentMessages.length;
  const total = state.totalMessages || loaded;
  if (state.activeDateFilter) {
    sub.textContent = `筛选日期: ${state.activeDateFilter} · 共 ${loaded} 条`;
  } else if (total > loaded) {
    sub.textContent = `显示最近 ${loaded} 条 / 共 ${total.toLocaleString()} 条消息`;
  } else {
    sub.textContent = `共 ${loaded.toLocaleString()} 条消息`;
  }
}

async function loadEarlierMessages() {
  if (!state.currentTalker || state.isLoadingMore || !state.hasMoreOlder) return;
  state.isLoadingMore = true;
  const btn = document.getElementById('btnLoadEarlier');
  if (btn) btn.textContent = '正在读取更早的 500 条消息...';
  try {
    const nextOffset = state.currentMessages.length;
    const res = await apiFetch(`/api/messages?talker=${encodeURIComponent(state.currentTalker)}&limit=500&offset=${nextOffset}`);
    const data = await res.json();
    if (data.status === 'ok' && data.messages && data.messages.length > 0) {
      state.currentMessages = [...data.messages, ...state.currentMessages];
      if (state.currentMessages.length >= state.totalMessages || data.messages.length < 500) {
        state.hasMoreOlder = false;
      }
      updateSubtitleText();
      applyMessageFilters(true);
    } else {
      state.hasMoreOlder = false;
      if (btn) btn.style.display = 'none';
    }
  } catch (e) {
    showToast('加载更早记录失败: ' + e.message);
  } finally {
    state.isLoadingMore = false;
  }
}

function applyMessageFilters(maintainScroll = false) {
  let msgs = state.currentMessages;
  if (state.activeMsgType === 'text') msgs = msgs.filter(m => m.type === 1);
  else if (state.activeMsgType === 'image') msgs = msgs.filter(m => m.type === 3);
  else if (state.activeMsgType === 'voice') msgs = msgs.filter(m => m.type === 34);

  const cdim = state.activeChatDimension || 'all';
  if (cdim === 'other') {
    msgs = msgs.filter(m => !m.is_self && !m.is_recalled);
  } else if (cdim === 'self') {
    msgs = msgs.filter(m => Boolean(m.is_self));
  } else if (cdim === 'commit') {
    const commitRegex = /安排|介绍|发你|发给|对接|下周|明天|核实|跟进|准备|确认|承诺|尽快|联系|处理/;
    msgs = msgs.filter(m => commitRegex.test(m.content || ''));
  } else if (cdim === 'fin') {
    const finRegex = /\d+(?:\.\d+)?\s*(?:元|块|万|k|\/月|服务费|定金|总计|报价|价格|合同|打款)/i;
    msgs = msgs.filter(m => finRegex.test(m.content || ''));
  } else if (cdim === 'recalled') {
    msgs = msgs.filter(m => Boolean(m.is_recalled));
  } else if (cdim === 'star') {
    msgs = msgs.filter(m => localStorage.getItem(`star_${state.currentTalker}_${m.local_id}`) === 'true');
  }

  state.filteredMessages = msgs;
  renderMessages(msgs, maintainScroll);
}

function renderMessages(messages, maintainScroll = false) {
  const container = document.getElementById('messagesContainer');
  if (!container) return;
  if (!messages || messages.length === 0) {
    container.innerHTML = `<div class="wx-empty-chat"><p>当前筛选条件下暂无消息</p></div>`;
    return;
  }

  const prevScrollHeight = container.scrollHeight;
  const prevScrollTop = container.scrollTop;

  let html = '';
  if (state.hasMoreOlder && !state.activeDateFilter) {
    const remaining = Math.max(0, state.totalMessages - state.currentMessages.length);
    html += `
      <div class="load-earlier-wrap">
        <button class="btn-load-earlier" id="btnLoadEarlier">加载更早的 500 条记录（剩余 ${remaining.toLocaleString()} 条）</button>
      </div>
    `;
  }
  if (state.activeDateFilter) {
    html += `
      <div class="load-earlier-wrap">
        <button class="btn-load-earlier" id="btnBackToLatest">当前按日期 ${escapeHtml(state.activeDateFilter)} 筛选 · 点击返回最新消息</button>
      </div>
    `;
  }

  let lastDate = '';
  const items = [];
  let curGroup = null;

  messages.forEach(m => {
    const date = (m.create_time || '').split(' ')[0];
    // 系统提示与撤回消息独立居中渲染
    if (m.type === 10000 || m.type === 10002 || m.is_recalled) {
      curGroup = null;
      items.push({ kind: 'system', date, msg: m });
      return;
    }

    const timeStr = m.create_time || '';
    const timeSec = timeStr ? new Date(timeStr.replace(/-/g, '/')).getTime() / 1000 : 0;
    const isSelf = Boolean(m.is_self);
    const senderName = isSelf ? '我' : (m.sender_name || state.currentDisplayName);
    const senderKey = isSelf ? '__SELF__' : (m.sender_username || senderName);

    const canMerge = curGroup &&
      curGroup.date === date &&
      curGroup.isSelf === isSelf &&
      curGroup.senderKey === senderKey &&
      (timeSec > 0 && curGroup.lastTimeSec > 0 ? (timeSec - curGroup.lastTimeSec <= 180) : true);

    if (canMerge) {
      curGroup.messages.push(m);
      if (timeSec > 0) curGroup.lastTimeSec = timeSec;
    } else {
      curGroup = {
        kind: 'group',
        date,
        firstTime: timeStr,
        lastTimeSec: timeSec,
        isSelf,
        senderKey,
        senderName,
        senderAvatar: m.sender_avatar,
        messages: [m],
      };
      items.push(curGroup);
    }
  });

  items.forEach(entry => {
    if (entry.date && entry.date !== lastDate) {
      html += `<div class="date-divider">${escapeHtml(entry.date)}</div>`;
      lastDate = entry.date;
    }

    if (entry.kind === 'system') {
      const m = entry.msg;
      let recallExtra = '';
      if (m.is_recalled) {
        if (m.recalled_original) {
          const srcLabel = m.recall_source === 'snapshot' ? '本机同步前只读快照还原' : '引用回复残留还原';
          recallExtra = `
            <div>
              <div class="recall-recovered-box">
                <span class="recall-recovered-tag">[防撤回 · ${escapeHtml(srcLabel)}]</span>
                <span>${escapeHtml(m.recalled_original)}</span>
              </div>
            </div>
          `;
        } else {
          recallExtra = `<div class="recall-unrecoverable-note">该历史消息已被微信客户端原地覆写，数据库中无残留原文</div>`;
        }
      }
      html += `
        <div class="system-msg-row">
          <span class="system-msg-pill">${escapeHtml(m.content || '系统消息')}</span>
          ${recallExtra}
        </div>
      `;
      return;
    }

    const g = entry;
    const initial = (g.senderName || '?')[0].toUpperCase();
    const avatarBg = g.isSelf ? 'var(--accent-color)' : getAvatarColor(g.senderName);
    const timeSnippet = (g.firstTime || '').split(' ')[1]?.slice(0, 5) || '';

    const avatarHtml = g.senderAvatar ? `
      <div class="msg-avatar" style="background: ${avatarBg}">
        <img src="${escapeHtml(g.senderAvatar)}" class="msg-avatar-img" loading="lazy" onerror="this.style.display='none'; this.nextElementSibling.style.display='flex';" />
        <span style="display:none; width:100%; height:100%; align-items:center; justify-content:center;">${escapeHtml(initial)}</span>
      </div>
    ` : `
      <div class="msg-avatar" style="background: ${avatarBg}">${escapeHtml(initial)}</div>
    `;

    const showParseBtn = !g.isSelf && state.settings.aiMessageParseEnabled !== false;
    const bubblesHtml = g.messages.map(m => {
      const isStarred = localStorage.getItem(`star_${state.currentTalker}_${m.local_id}`) === 'true';
      return `
        <div class="msg-bubble-wrap ${isStarred ? 'is-starred' : ''}"
             data-localid="${m.local_id}"
             data-time="${escapeHtml(m.create_time || '')}"
             data-sender="${escapeHtml(g.senderName)}">
          <div class="msg-bubble">${renderMessageContent(m)}</div>
          <div class="msg-action-dock">
            <button class="action-dock-btn" data-act="copy">复制</button>
            ${showParseBtn && m.type === 1 ? `<button class="action-dock-btn" data-act="aiparse">AI解析</button>` : ''}
            <button class="action-dock-btn" data-act="commit">记约定</button>
            <button class="action-dock-btn" data-act="fin">记报价</button>
            <button class="action-dock-btn ${isStarred ? 'is-active' : ''}" data-act="star">${isStarred ? '已星标' : '星标'}</button>
          </div>
        </div>
      `;
    }).join('');

    html += `
      <div class="message-group ${g.isSelf ? 'self' : ''}">
        ${avatarHtml}
        <div class="message-group-content">
          <div class="message-group-header">
            <span>${escapeHtml(g.senderName)}</span>
            <span>${escapeHtml(timeSnippet)}</span>
          </div>
          <div class="bubble-stream">${bubblesHtml}</div>
        </div>
      </div>
    `;
  });

  container.innerHTML = html;
  bindImageLightboxInteractions(container);

  document.getElementById('btnLoadEarlier')?.addEventListener('click', loadEarlierMessages);
  document.getElementById('btnBackToLatest')?.addEventListener('click', () => {
    state.activeDateFilter = null;
    const dp = document.getElementById('chatDatePicker');
    if (dp) dp.value = '';
    selectSession(state.currentTalker, state.currentDisplayName);
  });

  container.querySelectorAll('.play-voice-btn').forEach(btn => {
    btn.addEventListener('click', () => handlePlayVoice(btn));
  });

  if (maintainScroll) {
    container.scrollTop = prevScrollTop + (container.scrollHeight - prevScrollHeight);
  } else {
    container.scrollTop = container.scrollHeight;
  }
}

function parseWeChatRichContent(raw) {
  if (!raw) return { isQuote: false, isAppMsg: false, text: '' };
  const cleanedRaw = String(raw).replace(/<a\b[^>]*>([\s\S]*?)<\/a>/gi, '$1');
  const quoteMatch = cleanedRaw.match(/^「([\s\S]*?)」\s*↳\s*引用\s*@([^：“]+)[：“]+([\s\S]*?)(?:”|$)/);
  if (quoteMatch) {
    let referContent = quoteMatch[3].trim();
    if (referContent.endsWith('”')) referContent = referContent.slice(0, -1);
    return {
      isQuote: true,
      mainText: quoteMatch[1].trim(),
      referUser: quoteMatch[2].trim(),
      referContent,
    };
  }
  const cardLinkMatch = cleanedRaw.match(/^\[([\s\S]*?)\]\s*([\s\S]*?)(?:\n(https?:\/\/\S+))?$/);
  if (cardLinkMatch && cardLinkMatch[3]) {
    return {
      isAppMsg: true,
      title: cardLinkMatch[1].trim(),
      desc: cardLinkMatch[2].trim(),
      url: cardLinkMatch[3].trim(),
    };
  }
  return { isQuote: false, isAppMsg: false, text: cleanedRaw };
}

function renderMessageContent(m) {
  if (m.type === 3) {
    if (m.img_url) {
      return `
        <div class="chat-image-wrap lightbox-trigger" data-image-url="${escapeHtml(m.img_url)}" role="button" tabindex="0">
          <img src="${escapeHtml(m.img_url)}" class="chat-img-thumb" loading="lazy" alt="图片"
               onerror="this.style.display='none'; this.parentElement.innerHTML='<div class=\\'chat-img-fallback\\'>图片未缓存或已清理</div>';" />
        </div>
      `;
    }
    return `<div class="chat-img-fallback">图片未缓存</div>`;
  }

  if (m.type === 34) {
    const svrId = m.svr_id || m.server_id;
    const wavUrl = m.wav_url || '';
    const barHeights = [6, 12, 16, 9, 15, 18, 12, 8, 13, 6];
    const barsHtml = barHeights.map(h => `<span class="waveform-bar" style="height:${h}px"></span>`).join('');
    return `
      <div class="waveform-audio-card" id="voice_card_${svrId}">
        <div class="waveform-control-row">
          <button class="waveform-play-btn play-voice-btn" data-svrid="${svrId}" data-wav="${escapeHtml(wavUrl)}">▶</button>
          <div class="waveform-track" id="wave_track_${svrId}">${barsHtml}</div>
          <span style="font-size:11.5px; opacity:0.8;">语音消息</span>
        </div>
        <div class="whisper-card" id="trans_${svrId}">
          <button class="whisper-copy-btn" onclick="decodeAndTranscribeVoice('${svrId}')">转写文字并试听</button>
        </div>
      </div>
    `;
  }

  const parsed = parseWeChatRichContent(m.content || '');
  if (parsed.isQuote) {
    return `
      <div>
        <div>${linkifyEscaped(escapeHtml(parsed.mainText || '回复'))}</div>
        <div class="quote-card"><span class="quote-sender">@${escapeHtml(parsed.referUser)}:</span>${escapeHtml(parsed.referContent)}</div>
      </div>
    `;
  }
  if (parsed.isAppMsg) {
    return `
      <div class="appmsg-card">
        <div class="appmsg-title">${escapeHtml(parsed.title)}</div>
        ${parsed.desc ? `<div class="appmsg-desc">${escapeHtml(parsed.desc)}</div>` : ''}
        ${parsed.url ? `<a class="appmsg-link" href="${escapeHtml(parsed.url)}" target="_blank" rel="noreferrer">打开原文链接 ↗</a>` : ''}
      </div>
    `;
  }

  return linkifyEscaped(escapeHtml(parsed.text || m.content || ''));
}

function linkifyEscaped(escapedText) {
  return escapedText.replace(
    /(https?:\/\/[^\s<]+)/g,
    '<a href="$1" target="_blank" rel="noreferrer" style="color:var(--accent-color); text-decoration:underline;">$1</a>'
  );
}

// ==========================================================================
// 语音播放与离线 Whisper 转写
// ==========================================================================
async function handlePlayVoice(btn) {
  const svrId = btn.dataset.svrid;
  let wavUrl = btn.dataset.wav;
  if (!state.audioPlayer.paused && state.currentPlayingBtn === btn) {
    state.audioPlayer.pause();
    btn.textContent = '▶';
    return;
  }
  if (state.currentPlayingBtn) state.currentPlayingBtn.textContent = '▶';

  if (!wavUrl) {
    btn.textContent = '...';
    try {
      const res = await apiFetch(`/api/voice_decode?svr_id=${svrId}`);
      const data = await res.json();
      if (data.status === 'ok') {
        wavUrl = data.wav_url;
        btn.dataset.wav = wavUrl;
        if (data.text) renderVoiceTranscript(svrId, data.text);
      }
    } catch (e) {
      btn.textContent = '▶';
      showToast('语音解码失败');
      return;
    }
  }
  state.currentPlayingBtn = btn;
  state.audioPlayer.src = wavUrl;
  btn.textContent = '❚❚';
  state.audioPlayer.play();
  state.audioPlayer.onended = () => {
    btn.textContent = '▶';
    state.currentPlayingBtn = null;
  };
}

function renderVoiceTranscript(svrId, text) {
  const transBox = document.getElementById(`trans_${svrId}`);
  if (!transBox) return;
  transBox.innerHTML = `
    <div class="whisper-card-header">
      <span>离线转写</span>
      <button class="whisper-copy-btn" onclick="copyVoiceText('${escapeHtml(text)}')">复制</button>
    </div>
    <div>${escapeHtml(text || '(空白语音)')}</div>
  `;
}

window.copyVoiceText = function(text) {
  copyTextToClipboard(text, '已复制语音文字');
};

window.decodeAndTranscribeVoice = async function(svrId) {
  const transBox = document.getElementById(`trans_${svrId}`);
  if (transBox) transBox.innerHTML = '<span class="muted-note">正在使用本机缓存 Whisper 模型转写...</span>';
  try {
    const res = await apiFetch(`/api/voice_decode?svr_id=${svrId}`);
    const data = await res.json();
    if (data.status === 'ok') {
      renderVoiceTranscript(svrId, data.text || '(未识别出文字)');
    } else if (transBox) {
      transBox.innerHTML = `<span class="muted-note">${escapeHtml(data.error || '转写失败')}</span>`;
    }
  } catch (e) {
    if (transBox) transBox.innerHTML = '<span class="muted-note">转写异常</span>';
  }
};

// ==========================================================================
// AI 能力前端联动（群总结、消息深度解析、AI 问答 Agent、沉默见解、足迹总结）
// ==========================================================================
async function triggerChatSummary(talker) {
  if (!talker) {
    showToast('请先选择一个群聊或会话');
    return;
  }
  if (!state.settings.aiEnabled) {
    showToast('AI 功能默认关闭，请先在【设置 → AI 设置】中开启');
    switchView('settings');
    return;
  }
  showToast('正在调用 AI 模型生成总结并存入灵感信箱...');
  try {
    const res = await apiFetch('/api/ai/group_summary', {
      method: 'POST',
      body: JSON.stringify({ talker, hours: state.settings.aiGroupSummaryIntervalHours || 24 }),
    });
    const data = await res.json();
    if (res.ok && data.status === 'ok') {
      showToast('总结已生成并归档至灵感信箱');
      checkStatus();
      switchView('inbox');
    } else {
      showToast('总结失败: ' + (data.error || '未知错误'));
    }
  } catch (e) {
    showToast('请求异常: ' + e.message);
  }
}

async function triggerDeepMessageParse(talker, localId) {
  if (!state.settings.aiEnabled) {
    showToast('AI 功能默认关闭，请先在【设置 → AI 设置】开启后再使用消息深度解析');
    return;
  }
  showToast('正在结合上下文深度解析消息意图...');
  try {
    const res = await apiFetch('/api/ai/parse_message', {
      method: 'POST',
      body: JSON.stringify({ talker, local_id: localId }),
    });
    const data = await res.json();
    if (res.ok && data.status === 'ok') {
      showToast('深度解析完成，已存入灵感信箱');
      checkStatus();
      switchView('inbox');
    } else {
      showToast('解析失败: ' + (data.error || '未知错误'));
    }
  } catch (e) {
    showToast('解析异常: ' + e.message);
  }
}

async function initAgentView() {
  updateAiGateIndicators();
  populateSessionDropdown('agentScopeSelect', true, '全部聊天记录（跨会话智能检索）');
  try {
    const res = await apiFetch(`/api/agent/threads?thread_id=${state.agentThreadId || 0}`);
    const data = await res.json();
    if (data.status === 'ok') {
      state.agentThreads = data.threads || [];
      renderAgentThreadList();
      if (state.agentThreadId && data.messages) {
        renderAgentMessages(data.messages);
      }
    }
  } catch (e) {}
}

function renderAgentThreadList() {
  const box = document.getElementById('agentThreadList');
  if (!box) return;
  if (!state.agentThreads.length) {
    box.innerHTML = '<div class="pane-placeholder">暂无历史提问对话</div>';
    return;
  }
  box.innerHTML = state.agentThreads.map(t => `
    <div class="thread-item ${t.id === state.agentThreadId ? 'active' : ''}" data-tid="${t.id}" data-scope="${escapeHtml(t.scope_talker || '')}">
      <div style="min-width:0; flex:1;">
        <div class="thread-title">${escapeHtml(t.title)}</div>
        <div class="thread-meta">${escapeHtml(t.scope_name)} · ${escapeHtml(t.updated_time)}</div>
      </div>
      <button class="bento-del-btn thread-del-btn" data-deltid="${t.id}" title="删除对话">✕</button>
    </div>
  `).join('');

  box.querySelectorAll('.thread-item').forEach(el => {
    el.addEventListener('click', async (e) => {
      const delBtn = e.target.closest('.thread-del-btn');
      if (delBtn) {
        e.stopPropagation();
        const tid = Number(delBtn.dataset.deltid);
        await apiFetch('/api/agent/delete_thread', { method: 'POST', body: JSON.stringify({ thread_id: tid }) });
        if (state.agentThreadId === tid) {
          state.agentThreadId = null;
          renderAgentWelcome();
        }
        initAgentView();
        return;
      }
      state.agentThreadId = Number(el.dataset.tid);
      const scopeSel = document.getElementById('agentScopeSelect');
      if (scopeSel) scopeSel.value = el.dataset.scope || '';
      const res = await apiFetch(`/api/agent/threads?thread_id=${state.agentThreadId}`);
      const data = await res.json();
      renderAgentThreadList();
      renderAgentMessages(data.messages || []);
    });
  });
}

function renderAgentWelcome() {
  const box = document.getElementById('agentMessagesBox');
  if (!box) return;
  box.innerHTML = `
    <div class="agent-welcome">
      <h3>向你的本地微信记录提问</h3>
      <p>支持指定单个联系人/群聊或跨全库检索，回答自动标注真实时间与会话出处。</p>
      <div class="quick-prompt-grid">
        <button class="prompt-chip" data-prompt="帮我梳理最近一周各会话里提到的待办事项、排期或约定">梳理近期约定与排期</button>
        <button class="prompt-chip" data-prompt="最近有哪些群聊讨论了 AI 落地、获客或工具实操？">汇总近期群聊 AI 干货</button>
        <button class="prompt-chip" data-prompt="帮我查找最近关于合同、报价或结算的沟通记录">排查近期合同与报价</button>
      </div>
    </div>
  `;
}

function renderAgentMessages(msgs) {
  const box = document.getElementById('agentMessagesBox');
  if (!box) return;
  if (!msgs || !msgs.length) {
    renderAgentWelcome();
    return;
  }
  box.innerHTML = msgs.map(m => {
    const cits = (m.citations || []).map(c => `
      <span class="citation-chip" data-talker="${escapeHtml(c.talker || '')}" data-session="${escapeHtml(c.session || '')}" title="${escapeHtml(c.snippet || '')}">
        ${escapeHtml(c.session || '会话')} · ${escapeHtml((c.time || '').slice(5, 16))}
      </span>
    `).join('');
    return `
      <div class="agent-turn ${m.role === 'user' ? 'user' : 'assistant'}">
        <div class="${m.role === 'user' ? '' : 'md-rendered'}">${m.role === 'user' ? escapeHtml(m.content) : renderSafeMarkdown(m.content)}</div>
        ${cits ? `<div class="agent-citations">${cits}</div>` : ''}
      </div>
    `;
  }).join('');
  box.scrollTop = box.scrollHeight;
}

async function sendAgentQuestion() {
  if (state.agentAsking) return;
  const input = document.getElementById('agentQuestionInput');
  const q = input ? input.value.trim() : '';
  if (!q) return;
  if (!state.settings.aiEnabled) {
    showToast('请先在【设置 → AI 设置】中开启 AI 总开关');
    return;
  }

  state.agentAsking = true;
  input.value = '';
  const box = document.getElementById('agentMessagesBox');
  if (box.querySelector('.agent-welcome')) box.innerHTML = '';
  box.insertAdjacentHTML('beforeend', `
    <div class="agent-turn user">${escapeHtml(q)}</div>
    <div class="agent-turn assistant" id="agentPendingTurn">正在检索本地只读记录并请求 AI 模型...</div>
  `);
  box.scrollTop = box.scrollHeight;

  const scopeTalker = document.getElementById('agentScopeSelect')?.value || '';
  try {
    const res = await apiFetch('/api/agent/ask', {
      method: 'POST',
      body: JSON.stringify({
        question: q,
        scope_talker: scopeTalker,
        thread_id: state.agentThreadId,
      }),
    });
    const data = await res.json();
    if (res.ok && data.status === 'ok') {
      state.agentThreadId = data.thread_id;
      await initAgentView();
    } else {
      const pending = document.getElementById('agentPendingTurn');
      if (pending) pending.textContent = '提问失败: ' + (data.error || '未知错误');
    }
  } catch (e) {
    const pending = document.getElementById('agentPendingTurn');
    if (pending) pending.textContent = '请求异常: ' + e.message;
  } finally {
    state.agentAsking = false;
  }
}

// ==========================================================================
// 灵感信箱 & 沉默重要联系人扫描
// ==========================================================================
async function initInboxView() {
  populateGroupDropdown('inboxGroupQuickSelect');
  await loadInboxRecords();
}

async function loadInboxRecords() {
  const listEl = document.getElementById('inboxRecordsList');
  if (!listEl) return;
  try {
    const params = new URLSearchParams({
      source_type: state.inboxSource || 'all',
      query: state.inboxQuery || '',
      limit: '100',
    });
    const res = await apiFetch(`/api/insights?${params.toString()}`);
    const data = await res.json();
    if (data.status !== 'ok') return;

    const cntEl = document.getElementById('inboxCountAll');
    if (cntEl) cntEl.textContent = `(${data.total || 0})`;

    const records = data.records || [];
    if (!records.length) {
      listEl.innerHTML = `
        <div class="section-card" style="text-align:center; padding:36px 20px;">
          <h3 style="margin-bottom:6px;">灵感信箱暂无记录</h3>
          <p class="muted-note">可通过上方【生成群总结】、【扫描沉默联系人】或聊天气泡悬停【AI解析】生成见解。</p>
        </div>
      `;
      return;
    }

    const typeLabels = {
      group_summary: '群聊总结',
      silence_reminder: '沉默提醒',
      message_parse: '单条消息详析',
      ai_footprint: 'AI 足迹复盘',
    };

    listEl.innerHTML = records.map(r => `
      <div class="inbox-card ${r.is_read ? '' : 'unread'}" data-rid="${r.id}">
        <div class="inbox-card-top">
          <div>
            <span class="badge-tag" style="margin-right:6px;">${escapeHtml(typeLabels[r.source_type] || r.source_type)}</span>
            <span class="inbox-card-title">${escapeHtml(r.title)}</span>
          </div>
          <span class="muted-note">${escapeHtml(r.created_time)}</span>
        </div>
        <div class="inbox-card-body md-rendered">${renderSafeMarkdown(r.content)}</div>
        <div class="inbox-card-actions">
          ${r.session_username ? `<button class="btn btn-outline btn-xs" data-openchat="${escapeHtml(r.session_username)}" data-openname="${escapeHtml(r.display_name || r.session_username)}">打开会话</button>` : ''}
          <button class="btn btn-outline btn-xs" data-copyinsight="${r.id}">复制全文</button>
          <button class="btn btn-outline btn-xs" data-kbinsight="${r.id}">另存知识库</button>
          ${!r.is_read ? `<button class="btn btn-outline btn-xs" data-readinsight="${r.id}">标为已读</button>` : ''}
          <button class="btn btn-danger btn-xs" data-delinsight="${r.id}">删除</button>
        </div>
      </div>
    `).join('');

    listEl.querySelectorAll('[data-openchat]').forEach(b => {
      b.addEventListener('click', () => selectSession(b.dataset.openchat, b.dataset.openname));
    });
    listEl.querySelectorAll('[data-copyinsight]').forEach(b => {
      b.addEventListener('click', () => {
        const rec = records.find(x => String(x.id) === b.dataset.copyinsight);
        if (rec) copyTextToClipboard(`# ${rec.title}\n\n${rec.content}`, '已复制见解内容');
      });
    });
    listEl.querySelectorAll('[data-kbinsight]').forEach(b => {
      b.addEventListener('click', async () => {
        const rec = records.find(x => String(x.id) === b.dataset.kbinsight);
        if (!rec) return;
        if (!window.confirm(`确认将「${rec.title}」另存为长期知识库 Markdown 草稿？`)) return;
        const resp = await apiFetch('/api/save_to_kb', {
          method: 'POST',
          body: JSON.stringify({ title: rec.title, content: `# ${rec.title}\n\n${rec.content}`, type: 'insight' }),
        });
        const d = await resp.json();
        showToast(d.message || d.error || '已处理');
      });
    });
    listEl.querySelectorAll('[data-readinsight]').forEach(b => {
      b.addEventListener('click', async () => {
        await apiFetch('/api/insights/mark_read', { method: 'POST', body: JSON.stringify({ id: Number(b.dataset.readinsight) }) });
        loadInboxRecords();
        checkStatus();
      });
    });
    listEl.querySelectorAll('[data-delinsight]').forEach(b => {
      b.addEventListener('click', async () => {
        await apiFetch('/api/insights/delete', { method: 'POST', body: JSON.stringify({ id: Number(b.dataset.delinsight) }) });
        loadInboxRecords();
        checkStatus();
      });
    });
  } catch (e) {}
}

async function loadSilentContacts(withAi = false) {
  const grid = document.getElementById('silentContactsGrid');
  const days = Number(document.getElementById('silentDaysInput')?.value || 14);
  if (!grid) return;

  if (withAi && !state.settings.aiEnabled) {
    showToast('AI 功能默认关闭，请先前往【设置 → AI 设置】开启后再生成破冰建议');
    return;
  }

  grid.innerHTML = `<div class="muted-note">${withAi ? '正在结合近期对话调用 AI 模型生成破冰建议...' : '正在本地扫描沉默重要联系人...'}</div>`;
  try {
    const res = withAi
      ? await apiFetch('/api/ai/silent_scan', { method: 'POST', body: JSON.stringify({ days, generate_ai: true, max_ai_count: 3 }) })
      : await apiFetch(`/api/ai/silent_contacts?days=${days}`);
    const data = await res.json();
    if (!res.ok || data.status !== 'ok') {
      grid.innerHTML = `<div class="muted-note">${escapeHtml(data.error || '扫描失败')}</div>`;
      return;
    }

    const contacts = data.contacts || [];
    document.getElementById('silentContactsDesc').textContent =
      `共发现 ${data.total_silent_important || 0} 位历史高频互动但已超过 ${days} 天未联系的重要联系人`;

    if (!contacts.length) {
      grid.innerHTML = `<div class="muted-note">没有超过 ${days} 天未联系的重要联系人</div>`;
      return;
    }

    grid.innerHTML = contacts.slice(0, 12).map(c => `
      <div class="silent-contact-card">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>${escapeHtml(c.display_name)}</strong>
          <span class="badge-tag">${c.silence_days} 天未联系</span>
        </div>
        <div class="muted-note">历史往来 ${c.total_messages} 条 · 上次: ${escapeHtml((c.last_time || '').slice(0, 10))}</div>
        <div style="font-size:12px; color:var(--text-secondary); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">
          摘要: ${escapeHtml(c.last_summary || '无')}
        </div>
        <div style="margin-top:4px;">
          <button class="btn btn-outline btn-xs" onclick="selectSession('${escapeHtml(c.username)}', '${escapeHtml(c.display_name)}')">去查看记录</button>
        </div>
      </div>
    `).join('');

    if (withAi && (data.generated_insights || []).length > 0) {
      showToast(`已为前 ${data.generated_insights.length} 位重要联系人生成破冰建议并写入下方信箱`);
      await loadInboxRecords();
      checkStatus();
    }
  } catch (e) {
    grid.innerHTML = `<div class="muted-note">${escapeHtml(e.message)}</div>`;
  }
}

// ==========================================================================
// 通讯录页
// ==========================================================================
async function loadContactsPage() {
  const listBox = document.getElementById('contactsListContainer');
  if (!listBox) return;
  listBox.innerHTML = '<div class="loading-spinner">读取通讯录...</div>';
  try {
    const params = new URLSearchParams({
      category: state.contactsCategory || 'friend',
      query: state.contactsQuery || '',
      limit: '400',
    });
    const res = await apiFetch(`/api/contacts?${params.toString()}`);
    const data = await res.json();
    if (data.status !== 'ok') return;

    state.contactsList = data.contacts || [];
    const totalEl = document.getElementById('contactsTotalBadge');
    if (totalEl) totalEl.textContent = `${data.total || 0} 项`;

    if (!state.contactsList.length) {
      listBox.innerHTML = '<div class="pane-placeholder">未找到匹配联系人</div>';
      return;
    }

    listBox.innerHTML = state.contactsList.map((c, idx) => {
      const initial = (c.display_name || '?')[0].toUpperCase();
      const bg = getAvatarColor(c.display_name || c.username);
      const av = c.avatar_url
        ? `<img src="${escapeHtml(c.avatar_url)}" class="session-avatar-img" loading="lazy" onerror="this.style.display='none';" />`
        : escapeHtml(initial);
      const subInfo = c.category === 'chatroom' && c.member_count
        ? `${c.member_count} 位成员`
        : (c.alias || c.nick_name || '');
      return `
        <div class="session-item ${idx === 0 ? 'active' : ''}" data-cidx="${idx}">
          <div class="session-avatar" style="width:36px; height:36px; background:${bg}; flex-shrink:0;">${av}</div>
          <div class="session-content">
            <div class="session-name">${escapeHtml(c.display_name)}</div>
            <div class="session-snippet">${escapeHtml(subInfo)}</div>
          </div>
        </div>
      `;
    }).join('');

    renderContactDetail(state.contactsList[0]);
    listBox.querySelectorAll('.session-item[data-cidx]').forEach(el => {
      el.addEventListener('click', () => {
        listBox.querySelectorAll('.session-item').forEach(x => x.classList.remove('active'));
        el.classList.add('active');
        const c = state.contactsList[Number(el.dataset.cidx)];
        renderContactDetail(c);
      });
    });
  } catch (e) {
    listBox.innerHTML = `<div class="pane-placeholder">${escapeHtml(e.message)}</div>`;
  }
}

function renderContactDetail(c) {
  const panel = document.getElementById('contactDetailPanel');
  if (!panel || !c) return;
  const initial = (c.display_name || '?')[0].toUpperCase();
  const bg = getAvatarColor(c.display_name || c.username);
  const av = c.avatar_url
    ? `<img src="${escapeHtml(c.avatar_url)}" onerror="this.style.display='none';" />`
    : escapeHtml(initial);
  const catNames = { friend: '微信好友', chatroom: '微信群聊', subscription: '订阅号', service: '服务号' };

  panel.innerHTML = `
    <div class="contact-profile-card">
      <div class="contact-profile-head">
        <div class="contact-profile-avatar" style="background:${bg}">${av}</div>
        <div style="min-width:0;">
          <h2 style="font-size:18px; margin-bottom:4px;">${escapeHtml(c.display_name)}</h2>
          <span class="badge-tag">${escapeHtml(catNames[c.category] || c.category)}</span>
        </div>
      </div>
      ${c.nick_name ? `<div class="contact-kv-row"><span class="contact-kv-label">昵称</span><span>${escapeHtml(c.nick_name)}</span></div>` : ''}
      ${c.remark ? `<div class="contact-kv-row"><span class="contact-kv-label">备注名</span><span>${escapeHtml(c.remark)}</span></div>` : ''}
      ${c.alias ? `<div class="contact-kv-row"><span class="contact-kv-label">微信号</span><span>${escapeHtml(c.alias)}</span></div>` : ''}
      <div class="contact-kv-row"><span class="contact-kv-label">原始标识</span><span class="muted-note">${escapeHtml(c.username)}</span></div>
      ${c.member_count ? `<div class="contact-kv-row"><span class="contact-kv-label">群成员数</span><span>${c.member_count} 人</span></div>` : ''}
      ${c.last_time ? `<div class="contact-kv-row"><span class="contact-kv-label">最近互动</span><span>${escapeHtml(c.last_time)}</span></div>` : ''}
      ${c.description ? `<div class="contact-kv-row"><span class="contact-kv-label">签名/描述</span><span>${escapeHtml(c.description)}</span></div>` : ''}

      <div class="contact-profile-actions">
        <button class="btn btn-primary" id="btnProfileOpenChat">查看聊天记录</button>
        ${c.category === 'friend' ? `
          <button class="btn btn-outline" id="btnProfileDualReport">双人年度报告</button>
          <button class="btn btn-outline" id="btnProfileTimeline">关系时间线</button>
        ` : ''}
      </div>
    </div>
  `;

  document.getElementById('btnProfileOpenChat')?.addEventListener('click', () => {
    selectSession(c.username, c.display_name);
  });
  document.getElementById('btnProfileDualReport')?.addEventListener('click', async () => {
    state.annualMode = 'dual';
    switchView('annual');
    document.querySelectorAll('#annualModeTabs .seg-tab').forEach(t => {
      t.classList.toggle('active', t.dataset.amode === 'dual');
    });
    await initAnnualView(c.username);
  });
  document.getElementById('btnProfileTimeline')?.addEventListener('click', async () => {
    state.footprintMode = 'relation';
    switchView('footprint');
    document.querySelectorAll('#footprintModeTabs .seg-tab').forEach(t => {
      t.classList.toggle('active', t.dataset.fmode === 'relation');
    });
    document.getElementById('footprintMyControls').style.display = 'none';
    document.getElementById('footprintRelationControls').style.display = 'flex';
    await initFootprintView(c.username);
  });
}

// ==========================================================================
// 资源浏览页（图片 / 视频 / 文件）
// ==========================================================================
async function loadResourcesPage(reset = true) {
  const box = document.getElementById('resourcesContentBox');
  const moreBtn = document.getElementById('btnLoadMoreResources');
  if (!box) return;
  if (reset) {
    state.resourceOffset = 0;
    state.resourceItems = [];
    box.innerHTML = '<div class="loading-spinner">正在扫描本机富媒体与文件资源...</div>';
  }
  try {
    const params = new URLSearchParams({
      kind: state.resourceKind,
      talker: state.resourceTalker || '',
      query: state.resourceQuery || '',
      limit: '60',
      offset: String(state.resourceOffset),
    });
    const res = await apiFetch(`/api/resources?${params.toString()}`);
    const data = await res.json();
    if (data.status !== 'ok') return;

    const page = data.items || [];
    state.resourceItems = reset ? page : [...state.resourceItems, ...page];
    state.resourceOffset += page.length;
    state.resourceHasMore = Boolean(data.has_more);

    document.getElementById('resourcesSubtitle').textContent =
      `当前分类共检索到 ${data.total || 0} 项本机资源记录（已展示 ${state.resourceItems.length} 项）`;
    if (moreBtn) moreBtn.style.display = state.resourceHasMore ? 'inline-flex' : 'none';

    renderResourceItems(state.resourceItems);
  } catch (e) {
    box.innerHTML = `<div class="pane-placeholder">${escapeHtml(e.message)}</div>`;
  }
}

function renderResourceItems(items) {
  const box = document.getElementById('resourcesContentBox');
  if (!box) return;
  if (!items.length) {
    box.innerHTML = '<div class="pane-placeholder">当前筛选条件下暂无本地资源</div>';
    return;
  }

  if (state.resourceKind === 'image') {
    box.innerHTML = `
      <div class="resource-image-grid">
        ${items.map((it, idx) => `
          <div class="resource-img-card lightbox-trigger" data-image-url="${escapeHtml(it.preview_url)}" role="button" tabindex="0">
            <div class="resource-thumb-box">
              <img src="${escapeHtml(it.preview_url)}" loading="${idx < 24 ? 'eager' : 'lazy'}" onerror="this.style.display='none'; if(this.nextElementSibling) this.nextElementSibling.style.display='inline';" />
              <span class="muted-note" style="display:none; font-size:11px;">微信未缓存原图</span>
            </div>
            <div class="resource-card-meta">
              <div class="r-title">${escapeHtml(it.session_title)}</div>
              <div class="r-sub">${escapeHtml(it.sender_name)} · ${escapeHtml((it.create_time || '').slice(0, 10))}</div>
            </div>
          </div>
        `).join('')}
      </div>
    `;
    bindImageLightboxInteractions(box);
    return;
  }

  if (state.resourceKind === 'video') {
    box.innerHTML = `
      <div class="resource-image-grid">
        ${items.map((it, i) => `
          <div class="resource-video-card" data-vidx="${i}">
            <div class="resource-thumb-box">
              ${it.thumb_url ? `<img src="${escapeHtml(it.thumb_url)}" loading="${i < 24 ? 'eager' : 'lazy'}" />` : ''}
              <span class="video-play-badge">${it.has_video ? '▶ 可播放' : '微信未缓存'}</span>
            </div>
            <div class="resource-card-meta">
              <div class="r-title">${escapeHtml(it.session_title)}</div>
              <div class="r-sub">${escapeHtml(it.sender_name)} · ${it.size_bytes ? formatBytes(it.size_bytes) : '仅缩略封面'}</div>
              <div class="r-sub">${escapeHtml((it.create_time || '').slice(0, 16))}</div>
            </div>
          </div>
        `).join('')}
      </div>
    `;
    box.querySelectorAll('.resource-video-card').forEach(card => {
      card.addEventListener('click', () => {
        const it = items[Number(card.dataset.vidx)];
        if (!it.has_video || !it.video_url) {
          showToast('该视频仅在本机留有封面缩略图，原视频尚未在微信客户端下载缓存');
          return;
        }
        const modal = document.getElementById('videoPreviewModal');
        const player = document.getElementById('resourceVideoPlayer');
        document.getElementById('videoPreviewTitle').textContent = `${it.session_title} · ${it.create_time}`;
        player.src = it.video_url;
        modal.style.display = 'flex';
        player.play().catch(() => {});
      });
    });
    return;
  }

  // 文件列表
  box.innerHTML = `
    <table class="file-table">
      <thead>
        <tr>
          <th>类型</th>
          <th>文件名</th>
          <th>大小</th>
          <th>所属会话 / 发送人</th>
          <th>时间</th>
          <th>本机状态</th>
        </tr>
      </thead>
      <tbody>
        ${items.map(it => `
          <tr>
            <td><span class="ext-badge">${escapeHtml(it.file_ext || 'FILE')}</span></td>
            <td style="max-width:300px; word-break:break-all; font-weight:500;">${escapeHtml(it.title)}</td>
            <td class="muted-note">${it.size_bytes ? formatBytes(it.size_bytes) : '—'}</td>
            <td>
              <div>${escapeHtml(it.session_title)}</div>
              <div class="muted-note">${escapeHtml(it.sender_name)}</div>
            </td>
            <td class="muted-note">${escapeHtml((it.create_time || '').slice(0, 16))}</td>
            <td>
              ${it.has_local_file && it.download_url
                ? `<a class="btn btn-outline btn-xs" href="${escapeHtml(it.download_url)}" download>下载原件</a>`
                : `<span class="muted-note">微信未落盘</span>`}
            </td>
          </tr>
        `).join('')}
      </tbody>
    </table>
  `;
}

// ==========================================================================
// 聊天分析页（全局总览 / 私聊 / 群聊排行 / 防撤回审计 / 词云）
// ==========================================================================
async function renderAnalyticsView() {
  const body = document.getElementById('analyticsPageBody');
  const targetSel = document.getElementById('analyticsTargetSelect');
  if (!body) return;

  if (state.analyticsSubTab === 'overview') {
    if (targetSel) targetSel.style.display = 'none';
    body.innerHTML = '<div class="loading-spinner">正在汇总全库互动指标与词云...</div>';
    try {
      if (!state.overviewCache) {
        const res = await apiFetch('/api/analytics/overview');
        state.overviewCache = await res.json();
      }
      const d = state.overviewCache;
      const maxHr = Math.max(...(d.hourly_distribution || [1]), 1);
      const hrBars = (d.hourly_distribution || []).map((v, h) => `
        <div class="bar-col" title="${h}:00 - ${v} 条">
          <div class="bar-fill ${h === d.peak_hour ? 'peak' : ''}" style="height:${Math.max(4, Math.round(v / maxHr * 100))}%"></div>
          <span class="bar-lbl">${h % 3 === 0 ? h : ''}</span>
        </div>
      `).join('');

      body.innerHTML = `
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label">全库本地消息总量</div>
            <div class="kpi-value accent">${(d.total_messages || 0).toLocaleString()}</div>
            <div class="kpi-sub">发出 ${(d.sent_count || 0).toLocaleString()} (${d.sent_ratio || 0}%) · 收到 ${(d.received_count || 0).toLocaleString()}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">累计活跃天数</div>
            <div class="kpi-value">${d.active_days || 0}</div>
            <div class="kpi-sub">单日最高 ${d.peak_day || '—'} (${d.peak_day_count || 0} 条)</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">私聊 / 群聊会话数</div>
            <div class="kpi-value">${d.private_chat_count || 0} / ${d.group_chat_count || 0}</div>
            <div class="kpi-sub">已排除折叠系统占位</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">最活跃黄金时段</div>
            <div class="kpi-value">${String(d.peak_hour || 0).padStart(2, '0')}:00</div>
            <div class="kpi-sub">最早记录始于 ${escapeHtml((d.earliest_time || '').slice(0, 10))}</div>
          </div>
        </div>

        <div class="two-col-grid">
          <div class="section-card">
            <div class="section-card-head"><h3>24 小时全库消息分布</h3><span class="muted-note">峰值 ${d.peak_hour}:00</span></div>
            <div class="bar-chart-24">${hrBars}</div>
          </div>
          <div class="section-card">
            <div class="section-card-head"><h3>星期 × 小时活跃热力图</h3><span class="muted-note">颜色越深代表消息越密集</span></div>
            ${renderHeatmapHtml(d.weekday_heatmap)}
          </div>
        </div>

        <div class="two-col-grid">
          <div class="section-card">
            <div class="section-card-head"><h3>私聊互动排行榜 Top 15</h3><span class="muted-note">点击可打开聊天</span></div>
            ${renderRankingListHtml(d.top_contacts || [], false)}
          </div>
          <div class="section-card">
            <div class="section-card-head"><h3>活跃群聊排行榜 Top 15</h3><span class="muted-note">点击可切入群成员排行</span></div>
            ${renderRankingListHtml(d.top_groups || [], true)}
          </div>
        </div>

        <div class="section-card">
          <div class="section-card-head">
            <div>
              <h3>高频互动词云</h3>
              <span class="muted-note">已过滤停用词，支持实时添加排除词刷新词云</span>
            </div>
            <div class="header-controls-row">
              <input type="text" id="quickStopwordInput" class="compact-select" placeholder="输入排除词回车..." style="width:150px;">
              <button class="btn btn-outline btn-xs" id="btnAddStopwordQuick">添加排除词</button>
            </div>
          </div>
          ${renderWordCloudHtml(d.word_cloud || [])}
        </div>
      `;

      bindRankingClicks(body);
      document.getElementById('btnAddStopwordQuick')?.addEventListener('click', addQuickStopword);
      document.getElementById('quickStopwordInput')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') addQuickStopword();
      });
    } catch (e) {
      body.innerHTML = `<div class="pane-placeholder">${escapeHtml(e.message)}</div>`;
    }
    return;
  }

  if (state.analyticsSubTab === 'private') {
    populateFriendOrGroupSelect(targetSel, false);
    targetSel.style.display = 'inline-block';
    const tk = targetSel.value;
    if (!tk) {
      body.innerHTML = '<div class="pane-placeholder">暂无私聊对象</div>';
      return;
    }
    body.innerHTML = '<div class="loading-spinner">正在分析单聊统计...</div>';
    const res = await apiFetch(`/api/stats?talker=${encodeURIComponent(tk)}&limit=5000`);
    const st = await res.json();
    body.innerHTML = renderSingleStatsCardHtml(st);
    return;
  }

  if (state.analyticsSubTab === 'group') {
    populateFriendOrGroupSelect(targetSel, true);
    targetSel.style.display = 'inline-block';
    const tk = targetSel.value;
    if (!tk) {
      body.innerHTML = '<div class="pane-placeholder">暂无群聊对象</div>';
      return;
    }
    body.innerHTML = '<div class="loading-spinner">正在分析群成员发言排行与群词云...</div>';
    const res = await apiFetch(`/api/analytics/group?talker=${encodeURIComponent(tk)}&limit=5000`);
    const gd = await res.json();
    const maxCnt = Math.max(...(gd.members_ranking || []).map(m => m.count), 1);
    body.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">群聊名称</div><div class="kpi-value" style="font-size:17px;">${escapeHtml(gd.display_name)}</div><div class="kpi-sub">登记成员 ${gd.member_count || 0} 人</div></div>
        <div class="kpi-card"><div class="kpi-label">样本消息数</div><div class="kpi-value accent">${(gd.total_messages || 0).toLocaleString()}</div><div class="kpi-sub">活跃天数 ${gd.active_days || 0} 天</div></div>
        <div class="kpi-card"><div class="kpi-label">发言成员数</div><div class="kpi-value">${gd.active_speakers || 0}</div><div class="kpi-sub">统计最近 5,000 条消息</div></div>
      </div>
      <div class="two-col-grid">
        <div class="section-card">
          <div class="section-card-head"><h3>群成员发言龙虎榜 Top 25</h3><span class="muted-note">含深夜发言计数</span></div>
          <div class="rank-list">
            ${(gd.members_ranking || []).map((m, idx) => `
              <div class="rank-row" style="cursor:default;">
                <span class="rank-num ${idx < 3 ? 'top' : ''}">${idx + 1}</span>
                <div class="rank-bar-wrap">
                  <div class="rank-name-line">
                    <span>${escapeHtml(m.display_name)} ${m.night_count > 5 ? `<span class="muted-note">(夜聊 ${m.night_count})</span>` : ''}</span>
                    <strong>${m.count} 条 (${m.ratio}%)</strong>
                  </div>
                  <div class="rank-progress"><div class="rank-progress-fill" style="width:${Math.round(m.count / maxCnt * 100)}%"></div></div>
                </div>
              </div>
            `).join('')}
          </div>
        </div>
        <div class="section-card">
          <div class="section-card-head"><h3>群聊核心热词云</h3></div>
          ${renderWordCloudHtml(gd.word_cloud || [])}
        </div>
      </div>
    `;
    return;
  }

  // 防撤回只读审计页
  if (targetSel) targetSel.style.display = 'none';
  body.innerHTML = '<div class="loading-spinner">正在只读扫描撤回消息与引用残留记录...</div>';
  const res = await apiFetch('/api/recalled_messages?limit=100');
  const rd = await res.json();
  body.innerHTML = `
    <div class="section-card">
      <div class="section-card-head">
        <div>
          <h3>只读防撤回消息核查</h3>
          <p class="muted-note" style="margin-top:4px;">${escapeHtml(rd.note || '')}</p>
        </div>
      </div>
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">扫描到的撤回通知</div><div class="kpi-value">${rd.total_recalled || 0}</div></div>
        <div class="kpi-card"><div class="kpi-label">成功只读还原原文</div><div class="kpi-value accent">${rd.recovered_count || 0}</div><div class="kpi-sub">来自引用残留或前置只读快照</div></div>
        <div class="kpi-card"><div class="kpi-label">已被微信原地覆写</div><div class="kpi-value">${rd.overwritten_count || 0}</div><div class="kpi-sub">源库无原文残留，如实标注</div></div>
      </div>
      <table class="file-table">
        <thead>
          <tr><th>时间</th><th>所属会话</th><th>撤回提示</th><th>只读还原结果</th></tr>
        </thead>
        <tbody>
          ${(rd.items || []).map(it => `
            <tr>
              <td class="muted-note">${escapeHtml(it.create_time)}</td>
              <td><a href="#" onclick="selectSession('${escapeHtml(it.session_username)}','${escapeHtml(it.session_title)}'); return false;" style="color:var(--accent-color); text-decoration:none;">${escapeHtml(it.session_title)}</a></td>
              <td>${escapeHtml(it.notice_text)}</td>
              <td>
                ${it.recalled_original
                  ? `<span class="badge-tag" style="margin-right:6px;">已还原</span>${escapeHtml(it.recalled_original)}`
                  : `<span class="muted-note">微信已原地覆写，库内无原文</span>`}
              </td>
            </tr>
          `).join('')}
        </tbody>
      </table>
    </div>
  `;
}

async function addQuickStopword() {
  const inp = document.getElementById('quickStopwordInput');
  const w = inp ? inp.value.trim() : '';
  if (!w) return;
  const list = Array.from(new Set([...(state.settings.wordCloudExcludeWords || []), w]));
  await apiFetch('/api/settings', { method: 'POST', body: JSON.stringify({ wordCloudExcludeWords: list }) });
  state.settings.wordCloudExcludeWords = list;
  state.overviewCache = null;
  showToast(`已排除热词「${w}」`);
  renderAnalyticsView();
}

function renderHeatmapHtml(matrix) {
  if (!matrix || !matrix.length) return '<div class="muted-note">暂无热力数据</div>';
  const flatMax = Math.max(...matrix.flat(), 1);
  const days = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  let html = '<div class="heatmap-grid"><span></span>';
  for (let h = 0; h < 24; h++) html += `<span style="text-align:center;">${h % 4 === 0 ? h : ''}</span>`;
  matrix.forEach((row, wd) => {
    html += `<span>${days[wd]}</span>`;
    row.forEach((val, hr) => {
      const alpha = val > 0 ? Math.max(0.14, Math.min(0.95, val / flatMax)) : 0;
      const style = val > 0 ? `background: var(--accent-color); opacity: ${alpha.toFixed(2)};` : '';
      html += `<div class="heat-cell" style="${style}" title="${days[wd]} ${hr}:00 · ${val} 条"></div>`;
    });
  });
  html += '</div>';
  return html;
}

function renderRankingListHtml(list, isGroup) {
  if (!list.length) return '<div class="muted-note">暂无排行数据</div>';
  const maxCnt = Math.max(...list.map(x => x.count), 1);
  return `
    <div class="rank-list">
      ${list.slice(0, 15).map((item, idx) => `
        <div class="rank-row" data-rankuser="${escapeHtml(item.username)}" data-rankname="${escapeHtml(item.display_name)}" data-isgroup="${isGroup ? '1' : '0'}">
          <span class="rank-num ${idx < 3 ? 'top' : ''}">${idx + 1}</span>
          <div class="rank-bar-wrap">
            <div class="rank-name-line">
              <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${escapeHtml(item.display_name)}</span>
              <strong>${item.count.toLocaleString()}</strong>
            </div>
            <div class="rank-progress"><div class="rank-progress-fill" style="width:${Math.round(item.count / maxCnt * 100)}%"></div></div>
          </div>
        </div>
      `).join('')}
    </div>
  `;
}

function bindRankingClicks(root) {
  root.querySelectorAll('.rank-row[data-rankuser]').forEach(row => {
    row.addEventListener('click', () => {
      if (row.dataset.isgroup === '1') {
        state.analyticsSubTab = 'group';
        document.querySelectorAll('#analyticsSubTabs .seg-tab').forEach(t => {
          t.classList.toggle('active', t.dataset.atab === 'group');
        });
        const sel = document.getElementById('analyticsTargetSelect');
        populateFriendOrGroupSelect(sel, true, row.dataset.rankuser);
        renderAnalyticsView();
      } else {
        selectSession(row.dataset.rankuser, row.dataset.rankname);
      }
    });
  });
}

function renderWordCloudHtml(words) {
  if (!words || !words.length) return '<div class="pane-placeholder">暂无足够文本生成词云</div>';
  return `
    <div class="wordcloud-canvas">
      ${words.map((w, i) => {
        const tier = i < 5 ? 'tier-1' : (i < 16 ? 'tier-2' : 'tier-3');
        return `<span class="wc-word ${tier}">${escapeHtml(w.word)}<span class="wc-cnt">${w.count}</span></span>`;
      }).join('')}
    </div>
  `;
}

function renderSingleStatsCardHtml(data) {
  if (!data || !data.total_messages) {
    return '<div class="pane-placeholder">该会话暂无足够消息统计</div>';
  }
  const maxHr = Math.max(...(data.hourly_distribution || [1]), 1);
  const hrBars = (data.hourly_distribution || []).map((v, h) => `
    <div class="bar-col" title="${h}:00 - ${v} 条">
      <div class="bar-fill ${h === data.peak_hour ? 'peak' : ''}" style="height:${Math.max(4, Math.round(v / maxHr * 100))}%"></div>
      <span class="bar-lbl">${h % 3 === 0 ? h : ''}</span>
    </div>
  `).join('');

  return `
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">消息总数</div><div class="kpi-value accent">${data.total_messages.toLocaleString()}</div><div class="kpi-sub">我方 ${data.self_ratio}% · 对方 ${data.other_ratio}%</div></div>
      <div class="kpi-card"><div class="kpi-label">活跃天数</div><div class="kpi-value">${data.active_days_count || 1}</div><div class="kpi-sub">始于 ${escapeHtml((data.first_time || '').slice(0, 10))}</div></div>
      <div class="kpi-card"><div class="kpi-label">活跃高峰</div><div class="kpi-value">${data.peak_hour}:00</div><div class="kpi-sub">峰值日 ${escapeHtml(data.peak_day || '—')} (${data.peak_day_count || 0} 条)</div></div>
    </div>
    <div class="two-col-grid">
      <div class="section-card"><div class="section-card-head"><h3>24 小时时段分布</h3></div><div class="bar-chart-24">${hrBars}</div></div>
      <div class="section-card"><div class="section-card-head"><h3>会话高频热词</h3></div>${renderWordCloudHtml(data.top_keywords || [])}</div>
    </div>
  `;
}

// ==========================================================================
// 年度报告 & 双人专属报告页
// ==========================================================================
async function initAnnualView(preferredPartner = '') {
  const dualSel = document.getElementById('dualPartnerSelect');
  populateFriendOrGroupSelect(dualSel, false, preferredPartner);
  if (dualSel) dualSel.style.display = state.annualMode === 'dual' ? 'inline-block' : 'none';
  await loadAnnualOrDualReport();
}

async function loadAnnualOrDualReport() {
  const body = document.getElementById('annualReportBody');
  const year = Number(document.getElementById('annualYearSelect')?.value || 2026);
  if (!body) return;

  if (state.annualMode === 'annual') {
    body.innerHTML = '<div class="loading-spinner">正在编织年度微信报告...</div>';
    const res = await apiFetch(`/api/annual_report?year=${year}`);
    const d = await res.json();
    const maxM = Math.max(...(d.month_12_counts || [1]), 1);
    const monthBars = (d.month_12_counts || []).map((v, idx) => `
      <div class="bar-col" title="${idx + 1} 月: ${v.toLocaleString()} 条">
        <div class="bar-fill ${v === maxM && v > 0 ? 'peak' : ''}" style="height:${Math.max(4, Math.round(v / maxM * 100))}%"></div>
        <span class="bar-lbl">${idx + 1}月</span>
      </div>
    `).join('');

    const nightHtml = d.night_companion ? `
      <div style="display:flex; align-items:center; gap:12px; margin-top:8px;">
        <div class="session-avatar" style="background:var(--accent-color); width:44px; height:44px;">
          ${d.night_companion.avatar_url ? `<img src="${escapeHtml(d.night_companion.avatar_url)}" class="session-avatar-img"/>` : escapeHtml(d.night_companion.display_name[0])}
        </div>
        <div>
          <div style="font-size:16px; font-weight:700;">${escapeHtml(d.night_companion.display_name)}</div>
          <div class="muted-note">在 23:00–05:00 深夜时段与你往来了 <strong>${d.night_companion.night_messages.toLocaleString()}</strong> 条消息</div>
        </div>
      </div>
    ` : '<div class="muted-note">暂无深夜聊天记录</div>';

    body.innerHTML = `
      <div class="story-hero-card">
        <span class="story-tag">${escapeHtml(d.period_label)} · 微信记忆报告</span>
        <h2 style="font-size:22px; margin-bottom:6px;">这一段时光，你在微信留下了 ${(d.total_messages || 0).toLocaleString()} 条足迹</h2>
        <p class="muted-note">横跨 ${d.active_days || 0} 个活跃日子 · 收发平衡率高达 ${d.balance_rate || 0}%（发出 ${(d.sent_count || 0).toLocaleString()} / 收到 ${(d.received_count || 0).toLocaleString()}）</p>
        ${d.first_memory?.quote ? `
          <div class="story-quote-box">
            <div class="muted-note">一切的起点 · ${escapeHtml(d.first_memory.time)} 与 ${escapeHtml(d.first_memory.contact)}</div>
            <div style="margin-top:4px;">“${escapeHtml(d.first_memory.quote)}”</div>
          </div>
        ` : ''}
      </div>

      <div class="two-col-grid">
        <div class="section-card">
          <div class="section-card-head"><h3>深夜时分最常对谈的伙伴</h3><span class="muted-note">23:00 ~ 凌晨 05:00</span></div>
          ${nightHtml}
        </div>
        <div class="section-card">
          <div class="section-card-head"><h3>十二个月长河曲线</h3><span class="muted-note">峰值日 ${escapeHtml(d.peak_day || '—')} (${d.peak_day_count || 0} 条)</span></div>
          <div class="bar-chart-24">${monthBars}</div>
        </div>
      </div>

      <div class="two-col-grid">
        <div class="section-card">
          <div class="section-card-head"><h3>年度十大挚友</h3></div>
          ${renderRankingListHtml(d.top_friends || [], false)}
        </div>
        <div class="section-card">
          <div class="section-card-head"><h3>年度记忆词云</h3></div>
          ${renderWordCloudHtml(d.word_cloud || [])}
        </div>
      </div>
    `;
    bindRankingClicks(body);
    return;
  }

  // 双人专属报告
  const partner = document.getElementById('dualPartnerSelect')?.value || '';
  if (!partner) {
    body.innerHTML = '<div class="pane-placeholder">请先选择一位好友生成双人报告</div>';
    return;
  }
  body.innerHTML = '<div class="loading-spinner">正在计算双人专属记忆报告...</div>';
  const res = await apiFetch(`/api/dual_report?talker=${encodeURIComponent(partner)}&year=${year}`);
  const dr = await res.json();
  if (!dr.total_messages) {
    body.innerHTML = '<div class="pane-placeholder">所选时间范围内与该好友暂无聊天记录</div>';
    return;
  }

  body.innerHTML = `
    <div class="story-hero-card">
      <span class="story-tag">双人专属报告 · ${escapeHtml(dr.period_label)}</span>
      <h2 style="font-size:22px; margin-bottom:6px;">你与「${escapeHtml(dr.display_name)}」共往来 ${dr.total_messages.toLocaleString()} 条消息</h2>
      <p class="muted-note">相识跨度 ${dr.span_days} 天 · 在 ${dr.active_days} 个日子里畅聊 · 最长连续聊天火花 <strong>${dr.max_streak_days} 天</strong></p>
      ${dr.first_story?.content ? `
        <div class="story-quote-box">
          <div class="muted-note">故事的开始 · ${escapeHtml(dr.first_story.time)} · ${escapeHtml(dr.first_story.sender)}</div>
          <div style="margin-top:4px;">“${escapeHtml(dr.first_story.content)}”</div>
        </div>
      ` : ''}
    </div>

    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">最长连续畅聊记录</div><div class="kpi-value accent">${dr.max_streak_days} 天</div><div class="kpi-sub">单日最高 ${escapeHtml(dr.peak_day)} (${dr.peak_day_count} 条)</div></div>
      <div class="kpi-card"><div class="kpi-label">最默契交叠时刻</div><div class="kpi-value" style="font-size:19px;">${escapeHtml(dr.peak_slot_label)}</div><div class="kpi-sub">高频共振时段</div></div>
      <div class="kpi-card"><div class="kpi-label">情感的天平</div><div class="kpi-value">${dr.balance_rate}%</div><div class="kpi-sub">我 ${dr.self_count} 条 (${dr.self_chars}字) / 对方 ${dr.other_count} 条 (${dr.other_chars}字)</div></div>
      <div class="kpi-card"><div class="kpi-label">中位回应速度</div><div class="kpi-value">${dr.median_reply_self_sec || '—'}s / ${dr.median_reply_other_sec || '—'}s</div><div class="kpi-sub">我方回复秒数 / 对方回复秒数</div></div>
    </div>

    <div class="two-col-grid">
      <div class="section-card">
        <div class="section-card-head"><h3>双人作息波纹热力图</h3></div>
        ${renderHeatmapHtml(dr.weekday_heatmap)}
      </div>
      <div class="section-card">
        <div class="section-card-head"><h3>你们的共同专属词典</h3></div>
        ${renderWordCloudHtml(dr.shared_words || [])}
      </div>
    </div>
  `;
}

// ==========================================================================
// 我的足迹 & 好友关系时间线（共同旅程）
// ==========================================================================
async function initFootprintView(preferredPartner = '') {
  const relSel = document.getElementById('relationPartnerSelect');
  populateFriendOrGroupSelect(relSel, false, preferredPartner);
  await loadFootprintOrRelation();
}

async function loadFootprintOrRelation() {
  const body = document.getElementById('footprintPageBody');
  if (!body) return;

  if (state.footprintMode === 'my') {
    const days = Number(document.getElementById('footprintDaysSelect')?.value || 7);
    body.innerHTML = '<div class="loading-spinner">正在梳理联络足迹与群聊 @我 记录...</div>';
    const res = await apiFetch(`/api/footprint?days=${days}`);
    const fp = await res.json();

    body.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">收到消息好友数</div><div class="kpi-value accent">${fp.incoming_contacts || 0}</div><div class="kpi-sub">已回复其中 ${fp.replied_contacts || 0} 人</div></div>
        <div class="kpi-card"><div class="kpi-label">私聊回复率</div><div class="kpi-value">${fp.reply_rate || 0}%</div><div class="kpi-sub">范围: ${escapeHtml(fp.range_label)}</div></div>
        <div class="kpi-card"><div class="kpi-label">主动联系好友数</div><div class="kpi-value">${fp.outgoing_contacts || 0}</div><div class="kpi-sub">涉及活跃群聊 ${fp.involved_groups || 0} 个</div></div>
        <div class="kpi-card"><div class="kpi-label">群聊 @我 次数</div><div class="kpi-value accent">${fp.mention_count || 0}</div><div class="kpi-sub">点击下方条目直达原群</div></div>
      </div>

      ${(fp.mentions || []).length > 0 ? `
        <div class="section-card">
          <div class="section-card-head"><h3>群聊 @我 聚合提醒 (${fp.mentions.length})</h3></div>
          <div style="display:flex; flex-direction:column; gap:8px;">
            ${fp.mentions.slice(0, 15).map(m => `
              <div class="bento-check-item" style="justify-content:space-between; align-items:center;">
                <div style="min-width:0;">
                  <div><strong>${escapeHtml(m.group_name)}</strong> · <span class="muted-note">${escapeHtml(m.sender_name)} · ${escapeHtml(m.create_time)}</span></div>
                  <div style="margin-top:2px;">${escapeHtml(m.content)}</div>
                </div>
                <button class="btn btn-outline btn-xs" onclick="selectSession('${escapeHtml(m.group_username)}','${escapeHtml(m.group_name)}')">跳转群聊</button>
              </div>
            `).join('')}
          </div>
        </div>
      ` : ''}

      <div class="section-card">
        <div class="section-card-head"><h3>联络时间线 (${(fp.timeline || []).length} 个事件节点)</h3><span class="muted-note">按时间倒序展示私聊分段会话与群 @我 节点</span></div>
        <div class="timeline-list">
          ${(fp.timeline || []).map(ev => `
            <div class="timeline-node ${ev.kind === 'mention' ? 'mention' : ''}">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
                <div>
                  <span class="badge-tag" style="margin-right:6px;">${ev.kind === 'mention' ? '群聊 @我' : '私聊分段'}</span>
                  <strong>${escapeHtml(ev.display_name)}</strong>
                </div>
                <div style="display:flex; align-items:center; gap:8px;">
                  <span class="muted-note">${escapeHtml(ev.start_time)}${ev.kind !== 'mention' ? ` · 持续 ${ev.duration_min} 分钟（收 ${ev.incoming_count} / 发 ${ev.outgoing_count}）` : ''}</span>
                  <button class="btn btn-outline btn-xs" onclick="selectSession('${escapeHtml(ev.username)}','${escapeHtml(ev.display_name)}')">打开</button>
                </div>
              </div>
              <div class="muted-note">${escapeHtml(ev.summary || '')}</div>
            </div>
          `).join('')}
        </div>
      </div>
    `;
    return;
  }

  // 好友关系时间线（共同旅程里程碑）
  const partner = document.getElementById('relationPartnerSelect')?.value || '';
  if (!partner) {
    body.innerHTML = '<div class="pane-placeholder">请选择一位好友查看关系时间线</div>';
    return;
  }
  body.innerHTML = '<div class="loading-spinner">正在整理你们的共同旅程里程碑...</div>';
  const res = await apiFetch(`/api/relationship_timeline?talker=${encodeURIComponent(partner)}`);
  const rt = await res.json();
  body.innerHTML = `
    <div class="story-hero-card">
      <span class="story-tag">共同旅程 · 本地关系时间线</span>
      <h2 style="font-size:20px; margin-bottom:4px;">与「${escapeHtml(rt.display_name)}」走过的 ${rt.span_days || 1} 天</h2>
      <p class="muted-note">在 ${rt.active_days || 1} 个有对话的日子里，一共留下了 ${(rt.total_messages || 0).toLocaleString()} 条消息</p>
    </div>
    <div class="section-card">
      <div class="timeline-list">
        ${(rt.milestones || []).map(ms => `
          <div class="timeline-node">
            <div style="display:flex; justify-content:space-between; margin-bottom:4px;">
              <div><span class="badge-tag" style="margin-right:6px;">${escapeHtml(ms.badge)}</span><strong>${escapeHtml(ms.title)}</strong></div>
              <span class="muted-note">${escapeHtml(ms.date)}</span>
            </div>
            <div style="color:var(--text-secondary);">${escapeHtml(ms.desc)}</div>
          </div>
        `).join('')}
      </div>
    </div>
  `;
}

async function generateFootprintAiSummary() {
  if (!state.settings.aiEnabled) {
    showToast('AI 功能默认关闭，请先前往【设置 → AI 设置】开启');
    return;
  }
  const days = Number(document.getElementById('footprintDaysSelect')?.value || 7);
  showToast('正在生成 AI 足迹复盘并保存至灵感信箱...');
  const res = await apiFetch('/api/ai/footprint_summary', { method: 'POST', body: JSON.stringify({ days }) });
  const d = await res.json();
  if (res.ok && d.status === 'ok') {
    showToast('AI 足迹复盘已存入灵感信箱');
    checkStatus();
    switchView('inbox');
  } else {
    showToast('生成失败: ' + (d.error || '未知错误'));
  }
}

async function exportFootprintFile(fmt) {
  const days = Number(document.getElementById('footprintDaysSelect')?.value || 7);
  const res = await apiFetch('/api/footprint/export', { method: 'POST', body: JSON.stringify({ format: fmt, days }) });
  const d = await res.json();
  if (d.status === 'ok') showToast(`已导出至 exports/${d.file_name}`);
}

// ==========================================================================
// 导出中心（6 种格式批量导出 + 定时自动导出 + 数据库快照备份）
// ==========================================================================
async function renderExportAndBackupPage() {
  const body = document.getElementById('exportPageBody');
  if (!body) return;
  await loadSettingsState();
  const res = await apiFetch('/api/backups');
  const bkData = await res.json();
  const tasks = state.settings.exportAutomationTasks || [];
  const sessions = state.uncollapsedSessions.length ? state.uncollapsedSessions : state.sessions.filter(s => !s.is_biz_folder);

  body.innerHTML = `
    <div class="two-col-grid">
      <!-- 手动多格式导出 -->
      <div class="section-card">
        <div class="section-card-head"><h3>多格式聊天记录导出</h3><span class="muted-note">支持单选或按住 ⌘ 多选批量导出</span></div>
        <div style="display:flex; flex-direction:column; gap:10px;">
          <div>
            <label class="field-label">选择导出会话（可多选）</label>
            <select id="exportTalkersSelect" multiple class="form-select" style="height:120px; padding:6px;">
              ${sessions.slice(0, 120).map((s, idx) => `<option value="${escapeHtml(s.username)}" ${idx === 0 ? 'selected' : ''}>${escapeHtml(s.display_name)}</option>`).join('')}
            </select>
          </div>
          <div style="display:grid; grid-template-columns: 1fr 1fr 1fr; gap:8px;">
            <div>
              <label class="field-label">导出格式</label>
              <select id="exportFormatSelect" class="form-select">
                <option value="html">HTML 气泡网页 (.html)</option>
                <option value="xlsx">Excel 电子表格 (.xlsx)</option>
                <option value="md">Markdown 笔记 (.md)</option>
                <option value="csv">CSV 表格 (.csv)</option>
                <option value="txt">TXT 纯文本 (.txt)</option>
                <option value="json">JSON 标准结构 (.json)</option>
              </select>
            </div>
            <div>
              <label class="field-label">消息上限</label>
              <select id="exportLimitSelect" class="form-select">
                <option value="500">最近 500 条</option>
                <option value="2000">最近 2,000 条</option>
                <option value="10000">最近 10,000 条</option>
                <option value="0">全量历史消息</option>
              </select>
            </div>
            <div>
              <label class="field-label">同名文件策略</label>
              <select id="exportStrategySelect" class="form-select">
                <option value="overwrite">更新覆盖同名</option>
                <option value="keep_copy">追加时间戳保留副本</option>
              </select>
            </div>
          </div>
          <button class="btn btn-primary" id="btnRunBatchExport">立即导出所选会话</button>
        </div>
      </div>

      <!-- 定时自动导出 -->
      <div class="section-card">
        <div class="section-card-head"><h3>定时自动导出任务</h3><span class="muted-note">后台按设定周期自动归档至 exports/auto_exports/</span></div>
        <div style="display:grid; grid-template-columns: 1.4fr 0.9fr 0.8fr auto; gap:6px; margin-bottom:12px;">
          <select id="autoExportTalkerSelect" class="form-select">
            ${sessions.slice(0, 80).map(s => `<option value="${escapeHtml(s.username)}">${escapeHtml(s.display_name)}</option>`).join('')}
          </select>
          <select id="autoExportFmtSelect" class="form-select">
            <option value="xlsx">Excel (.xlsx)</option>
            <option value="html">HTML (.html)</option>
            <option value="md">Markdown (.md)</option>
            <option value="json">JSON (.json)</option>
            <option value="txt">TXT (.txt)</option>
            <option value="csv">CSV (.csv)</option>
          </select>
          <select id="autoExportIntervalSelect" class="form-select">
            <option value="6">每 6 小时</option>
            <option value="12">每 12 小时</option>
            <option value="24" selected>每 24 小时</option>
          </select>
          <button class="btn btn-outline" id="btnAddAutoExportTask">新建任务</button>
        </div>
        <div id="autoExportTasksList">
          ${tasks.length === 0 ? '<div class="muted-note">还没有添加自动导出计划</div>' : tasks.map(t => `
            <div class="bento-check-item" style="justify-content:space-between; align-items:center; margin-bottom:6px;">
              <div>
                <div><strong>${escapeHtml(t.name)}</strong> · <span class="ext-badge">${escapeHtml(t.format)}</span> · 每 ${t.intervalHours}h</div>
                <div class="muted-note">${escapeHtml(t.lastRunAt ? `上次运行: ${t.lastRunAt} (${t.lastResult || ''})` : '待首次运行')}</div>
              </div>
              <div style="display:flex; gap:6px;">
                <button class="btn btn-outline btn-xs" data-runautotask="${escapeHtml(t.id)}">立即执行</button>
                <button class="btn btn-danger btn-xs" data-delautotask="${escapeHtml(t.id)}">删除</button>
              </div>
            </div>
          `).join('')}
        </div>
      </div>
    </div>

    <!-- 数据库快照备份 -->
    <div class="section-card">
      <div class="section-card-head">
        <div>
          <h3>数据库只读快照备份 (SQLite Online Backup Snapshots)</h3>
          <span class="muted-note">使用 SQLite 官方只读在线备份接口对 decrypted/*.db 创建一致性 ZIP 快照包与 SHA-256 清单，零源库写入</span>
        </div>
        <button class="btn btn-primary btn-sm" id="btnCreateDbBackup">创建新数据库备份</button>
      </div>
      <table class="file-table">
        <thead>
          <tr><th>备份名称</th><th>文件名</th><th>库 / 表 / 总行数</th><th>压缩包体积</th><th>SHA-256 校验前缀</th><th>创建时间</th></tr>
        </thead>
        <tbody>
          ${(bkData.backups || []).length === 0
            ? '<tr><td colspan="6" class="muted-note" style="text-align:center;">尚无快照备份记录，点击右上角即可创建</td></tr>'
            : (bkData.backups || []).map(b => `
              <tr>
                <td><strong>${escapeHtml(b.backup_name)}</strong></td>
                <td>${escapeHtml(b.file_name)}</td>
                <td>${b.db_count} 库 / ${b.table_count} 表 / ${(b.row_count || 0).toLocaleString()} 行</td>
                <td>${formatBytes(b.size_bytes)}</td>
                <td class="muted-note"><code>${escapeHtml((b.sha256 || '').slice(0, 16))}...</code></td>
                <td class="muted-note">${escapeHtml(b.created_time)}</td>
              </tr>
            `).join('')}
        </tbody>
      </table>
    </div>

    <!-- 最近导出的文件记录 -->
    <div class="section-card">
      <div class="section-card-head"><h3>最近导出的文件 (exports/)</h3></div>
      <div style="display:flex; flex-wrap:wrap; gap:8px;">
        ${(bkData.recent_exports || []).slice(0, 18).map(f => `
          <span class="tag-chip">${escapeHtml(f.name)} <span class="muted-note">(${formatBytes(f.size_bytes)})</span></span>
        `).join('') || '<span class="muted-note">暂无导出文件</span>'}
      </div>
    </div>
  `;

  document.getElementById('btnRunBatchExport')?.addEventListener('click', async () => {
    const sel = document.getElementById('exportTalkersSelect');
    const talkers = Array.from(sel.selectedOptions).map(o => o.value);
    const fmt = document.getElementById('exportFormatSelect').value;
    const limit = Number(document.getElementById('exportLimitSelect').value);
    const strategy = document.getElementById('exportStrategySelect').value;
    if (!talkers.length) {
      showToast('请先勾选要导出的聊天对象');
      return;
    }
    showToast(`正在导出 ${talkers.length} 个会话为 ${fmt.toUpperCase()}...`);
    const resp = await apiFetch('/api/export', {
      method: 'POST',
      body: JSON.stringify({ talkers, format: fmt, limit, strategy }),
    });
    const d = await resp.json();
    if (d.status === 'ok') {
      showToast(`成功导出 ${d.count} 个文件：${(d.files || []).join(', ')}`);
      renderExportAndBackupPage();
    } else {
      showToast('导出失败: ' + (d.error || ''));
    }
  });

  document.getElementById('btnAddAutoExportTask')?.addEventListener('click', async () => {
    const tkSel = document.getElementById('autoExportTalkerSelect');
    const tk = tkSel.value;
    const tkName = tkSel.options[tkSel.selectedIndex]?.text || tk;
    const fmt = document.getElementById('autoExportFmtSelect').value;
    const intervalHours = Number(document.getElementById('autoExportIntervalSelect').value);
    const newTask = {
      id: 'task_' + Date.now(),
      name: tkName,
      talkers: [tk],
      format: fmt,
      intervalHours,
      limit: 2000,
      strategy: 'keep_copy',
      enabled: true,
    };
    const nextTasks = [...(state.settings.exportAutomationTasks || []), newTask];
    await apiFetch('/api/export_tasks/save', { method: 'POST', body: JSON.stringify({ tasks: nextTasks }) });
    showToast('已添加定时自动导出任务');
    renderExportAndBackupPage();
  });

  body.querySelectorAll('[data-runautotask]').forEach(btn => {
    btn.addEventListener('click', async () => {
      showToast('正在执行定时导出任务...');
      const resp = await apiFetch('/api/export_tasks/run', {
        method: 'POST',
        body: JSON.stringify({ task_id: btn.dataset.runautotask }),
      });
      const d = await resp.json();
      if (d.status === 'ok') {
        showToast(d.task?.lastResult || '执行完成');
        renderExportAndBackupPage();
      } else {
        showToast(d.error || '执行失败');
      }
    });
  });

  body.querySelectorAll('[data-delautotask]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const nextTasks = (state.settings.exportAutomationTasks || []).filter(t => String(t.id) !== btn.dataset.delautotask);
      await apiFetch('/api/export_tasks/save', { method: 'POST', body: JSON.stringify({ tasks: nextTasks }) });
      renderExportAndBackupPage();
    });
  });

  document.getElementById('btnCreateDbBackup')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = '正在执行一致性只读快照打包...';
    try {
      const resp = await apiFetch('/api/backups/create', { method: 'POST', body: '{}' });
      const d = await resp.json();
      if (d.status === 'ok') {
        showToast(`快照备份完成：${d.backup?.file_name}`);
        renderExportAndBackupPage();
      } else {
        showToast(d.error || '备份失败');
      }
    } finally {
      btn.disabled = false;
      btn.textContent = '创建新数据库备份';
    }
  });
}

// ==========================================================================
// 工作台设置分组面板
// ==========================================================================
async function renderSettingsPage() {
  const body = document.getElementById('settingsPageBody');
  if (!body) return;
  await loadSettingsState();
  const s = state.settings;
  const swatches = [
    { color: '#07c160', name: '经典微信绿' },
    { color: '#1677ff', name: '商务拂晓蓝' },
    { color: '#6366f1', name: '极光靛青紫' },
    { color: '#0d9488', name: '温润松石青' },
    { color: '#d97706', name: '琥珀暖阳橙' },
  ];
  const groups = (state.uncollapsedSessions || []).filter(x => x.is_chatroom);
  const friends = (state.uncollapsedSessions || []).filter(x => !x.is_chatroom && !x.biz_type);
  const vmList = (state.voiceModels && state.voiceModels.models) || [];

  body.innerHTML = `
    <div class="settings-container">
      <!-- 1. 外观主题 -->
      <div class="section-card">
        <div class="section-card-head"><h3>外观与显示</h3><span class="muted-note">支持浅色、深色、跟随系统与主题强调色</span></div>
        <div class="setting-row">
          <div><div class="setting-title">界面外观模式</div><div class="setting-hint">切换仿微信桌面版浅色或深色高对比主题</div></div>
          <select id="setThemeMode" class="compact-select">
            <option value="light" ${s.themeMode === 'light' ? 'selected' : ''}>浅色模式</option>
            <option value="dark" ${s.themeMode === 'dark' ? 'selected' : ''}>深色模式</option>
            <option value="system" ${s.themeMode === 'system' ? 'selected' : ''}>跟随系统</option>
          </select>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">主题强调色</div><div class="setting-hint">用于导航激活态、主要按钮与高亮图表</div></div>
          <div class="color-swatch-row" id="accentSwatchRow">
            ${swatches.map(sw => `
              <button type="button" class="color-swatch ${s.accentColor === sw.color ? 'active' : ''}"
                      data-color="${sw.color}" title="${sw.name}" style="background:${sw.color}"></button>
            `).join('')}
          </div>
        </div>
      </div>

      <!-- 2. AI 设置（默认关闭） -->
      <div class="section-card">
        <div class="section-card-head">
          <div>
            <h3>AI 接口设置（默认关闭）</h3>
            <span class="muted-note">仅接受本机凭据引用或环境变量引用，不保存明文密钥</span>
          </div>
          <button class="btn btn-outline btn-xs" id="btnTestAiRelay">测试接口连通性</button>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">启用 AI 总开关</div><div class="setting-hint">开启后方可使用 AI 问答、群总结、沉默破冰建议与单条消息详析</div></div>
          <label class="wx-switch"><input type="checkbox" id="setAiEnabled" ${s.aiEnabled ? 'checked' : ''}><span class="wx-slider"></span></label>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">OpenAI 兼容接口地址</div><div class="setting-hint">例如 https://api.openai.com/v1</div></div>
          <input type="text" id="setAiBaseUrl" class="form-input" style="width:290px;" value="${escapeHtml(s.aiBaseUrl || '')}">
        </div>
        <div class="setting-row">
          <div><div class="setting-title">模型名称与凭据引用</div><div class="setting-hint">严禁填入明文密钥，例如填写 env:OPENAI_API_KEY</div></div>
          <div style="display:flex; gap:6px;">
            <input type="text" id="setAiModel" class="form-input" style="width:125px;" value="${escapeHtml(s.aiModel || '')}">
            <input type="text" id="setAiKeyRef" class="form-input" style="width:260px;" value="${escapeHtml(s.aiKeyRef || '')}">
          </div>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">群聊定时 AI 总结</div><div class="setting-hint">按间隔小时自动总结指定群聊并存入灵感信箱</div></div>
          <div style="display:flex; align-items:center; gap:8px;">
            <span class="muted-note">每</span>
            <input type="number" id="setGroupSumHours" class="mini-num-input" value="${s.aiGroupSummaryIntervalHours || 12}" min="1" max="168">
            <span class="muted-note">小时</span>
            <label class="wx-switch"><input type="checkbox" id="setGroupSumEnabled" ${s.aiGroupSummaryEnabled ? 'checked' : ''}><span class="wx-slider"></span></label>
          </div>
        </div>
        <div style="padding:8px 0 12px; border-bottom:1px solid var(--border-subtle);">
          <label class="field-label">参与定时总结的微信群（按住 ⌘ 可多选）</label>
          <select id="setGroupSumList" multiple class="form-select" style="height:84px; padding:4px;">
            ${groups.slice(0, 80).map(g => `<option value="${escapeHtml(g.username)}" ${(s.aiGroupSummaryFilterList || []).includes(g.username) ? 'selected' : ''}>${escapeHtml(g.display_name)}</option>`).join('')}
          </select>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">AI 见解：重要联系人沉默提醒</div><div class="setting-hint">超过设定天数未联系时自动扫描并生成问候建议</div></div>
          <div style="display:flex; align-items:center; gap:8px;">
            <span class="muted-note">沉默</span>
            <input type="number" id="setSilenceDays" class="mini-num-input" value="${s.aiInsightSilenceDays || 14}" min="1" max="365">
            <span class="muted-note">天</span>
            <label class="wx-switch"><input type="checkbox" id="setInsightEnabled" ${s.aiInsightEnabled ? 'checked' : ''}><span class="wx-slider"></span></label>
          </div>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">消息悬停深度解析 & 上下文条数</div><div class="setting-hint">在聊天气泡悬停栏显示「AI解析」，围绕目标消息取前后上下文</div></div>
          <div style="display:flex; align-items:center; gap:8px;">
            <input type="number" id="setContextCount" class="mini-num-input" value="${s.aiContextCount || 10}" min="4" max="40">
            <span class="muted-note">条</span>
            <label class="wx-switch"><input type="checkbox" id="setMsgParseEnabled" ${s.aiMessageParseEnabled !== false ? 'checked' : ''}><span class="wx-slider"></span></label>
          </div>
        </div>
      </div>

      <!-- 3. 新消息桌面通知与防撤回 -->
      <div class="section-card">
        <div class="section-card-head">
          <h3>新消息通知与只读防撤回</h3>
          <button class="btn btn-outline btn-xs" id="btnTestMacNotification">发送测试桌面通知</button>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">macOS 新消息系统通知</div><div class="setting-hint">后台同步检测到新消息时弹出 macOS 原生通知</div></div>
          <label class="wx-switch"><input type="checkbox" id="setNotifEnabled" ${s.notificationEnabled ? 'checked' : ''}><span class="wx-slider"></span></label>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">仅通知重要消息（含 @我 / 合同 / 报价 / 待办）</div><div class="setting-hint">过滤普通群聊日常刷屏消息</div></div>
          <label class="wx-switch"><input type="checkbox" id="setNotifImportant" ${s.notificationImportantOnly ? 'checked' : ''}><span class="wx-slider"></span></label>
        </div>
        <div style="padding:8px 0 12px; border-bottom:1px solid var(--border-subtle);">
          <label class="field-label">通知监控名单（不选代表监控全部，按住 ⌘ 多选仅监控指定对象）</label>
          <select id="setNotifFilterList" multiple class="form-select" style="height:80px; padding:4px;">
            ${[...friends.slice(0, 40), ...groups.slice(0, 40)].map(x => `<option value="${escapeHtml(x.username)}" ${(s.notificationFilterList || []).includes(x.username) ? 'selected' : ''}>${escapeHtml(x.display_name)}</option>`).join('')}
          </select>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">只读防撤回（引用残留提取 + 工作台前置快照）</div><div class="setting-hint">严格只读不注入微信进程；仅展示库内可查或同步前已快照的原文</div></div>
          <label class="wx-switch"><input type="checkbox" id="setAntiRecall" ${s.antiRecallEnabled !== false ? 'checked' : ''}><span class="wx-slider"></span></label>
        </div>
      </div>

      <!-- 4. 语音转写模型管理与高清图缓存 -->
      <div class="section-card">
        <div class="section-card-head"><h3>语音转写模型与媒体解码</h3><span class="muted-note">仅使用本机已有缓存，不自动联网下载大模型</span></div>
        <div class="setting-row">
          <div><div class="setting-title">本机 Whisper 模型状态</div><div class="setting-hint">检测目录 ~/.cache/whisper</div></div>
          <div style="display:flex; gap:6px;">
            ${vmList.map(m => `<span class="tag-chip">${escapeHtml(m.name)}: ${m.cached ? `已就绪 (${m.size_mb}MB)` : '未安装'}</span>`).join('')}
          </div>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">优先解码本机高清原图 (_h.dat / wxgf HEVC)</div><div class="setting-hint">ffmpeg 可用状态: ${state.voiceModels?.ffmpeg_available ? '已就绪' : '未检测到'}</div></div>
          <label class="wx-switch"><input type="checkbox" id="setAutoHd" ${s.autoDownloadHighRes !== false ? 'checked' : ''}><span class="wx-slider"></span></label>
        </div>
      </div>

      <!-- 5. 词云停用词管理 -->
      <div class="section-card">
        <div class="section-card-head"><h3>聊天分析词云排除词</h3></div>
        <div style="display:flex; gap:8px;">
          <input type="text" id="setStopwordsCsv" class="form-input" value="${escapeHtml((s.wordCloudExcludeWords || []).join(', '))}" placeholder="用逗号分隔排除词...">
        </div>
      </div>

      <!-- 6. 安全与应用锁（密码 + Touch ID） -->
      <div class="section-card">
        <div class="section-card-head">
          <h3>安全与应用锁（密码 + Touch ID）</h3>
          ${s.hasPassword ? `<button class="btn btn-outline btn-xs" id="btnLockFromSettings">立即测试锁屏</button>` : ''}
        </div>
        <div class="setting-row">
          <div><div class="setting-title">启用工作台应用锁</div><div class="setting-hint">${s.hasPassword ? '已配置加密密码哈希' : '请先在下方设置至少 4 位应用锁密码'}</div></div>
          <label class="wx-switch"><input type="checkbox" id="setAuthEnabled" ${s.authEnabled ? 'checked' : ''}><span class="wx-slider"></span></label>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">允许使用 macOS Touch ID 指纹解锁</div><div class="setting-hint">${escapeHtml(state.touchIdInfo?.detail || state.touchIdInfo?.reason || '检测本机生物识别硬件')}</div></div>
          <label class="wx-switch"><input type="checkbox" id="setAuthTouchId" ${s.authUseTouchId ? 'checked' : ''} ${state.touchIdInfo?.available ? '' : 'disabled'}><span class="wx-slider"></span></label>
        </div>
        <div class="setting-row">
          <div><div class="setting-title">设置 / 更新应用锁密码</div><div class="setting-hint">采用 PBKDF2-HMAC-SHA256 12 万次迭代加盐存储</div></div>
          <div style="display:flex; gap:8px;">
            <input type="password" id="newLockPwdInput" class="form-input" style="width:180px;" placeholder="输入新密码 (>=4位)">
            <button class="btn btn-outline btn-sm" id="btnSaveLockPassword">保存密码</button>
          </div>
        </div>
      </div>

      <!-- 7. 本地 API 与只读 MCP 状态 -->
      <div class="section-card">
        <div class="section-card-head"><h3>API 服务与只读边界</h3></div>
        <div class="contact-kv-row"><span class="contact-kv-label">HTTP 地址</span><code>${escapeHtml(state.apiServiceInfo.http_origin || location.origin)}</code></div>
        <div class="contact-kv-row"><span class="contact-kv-label">只读 MCP</span><code>${escapeHtml(state.apiServiceInfo.readonly_mcp || '')}</code></div>
        <div class="contact-kv-row"><span class="contact-kv-label">数据库策略</span><span>${escapeHtml(state.apiServiceInfo.db_mode || 'SQLite mode=ro')}</span></div>
      </div>
    </div>
  `;

  document.getElementById('setThemeMode')?.addEventListener('change', (e) => {
    applyTheme(e.target.value, state.settings.accentColor);
  });
  document.querySelectorAll('#accentSwatchRow .color-swatch').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#accentSwatchRow .color-swatch').forEach(x => x.classList.remove('active'));
      btn.classList.add('active');
      applyTheme(document.getElementById('setThemeMode').value, btn.dataset.color);
    });
  });

  document.getElementById('btnTestAiRelay')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = '测试中...';
    try {
      await saveSettingsFromForm(true);
      const resp = await apiFetch('/api/ai/test', { method: 'POST', body: '{}' });
      const d = await resp.json();
      if (resp.ok && d.status === 'ok') {
        showToast(`连通正常：${d.model} 回复「${d.reply}」(${d.duration_ms}ms)`);
      } else {
        showToast('连通测试失败: ' + (d.error || ''));
      }
    } finally {
      btn.disabled = false;
      btn.textContent = '测试中转站连通性';
    }
  });

  document.getElementById('btnTestMacNotification')?.addEventListener('click', async () => {
    const resp = await apiFetch('/api/notifications/test', { method: 'POST', body: '{}' });
    const d = await resp.json();
    showToast(d.message || d.error || '已发送');
  });

  document.getElementById('btnSaveLockPassword')?.addEventListener('click', async () => {
    const pwd = document.getElementById('newLockPwdInput')?.value || '';
    const enableLock = Boolean(document.getElementById('setAuthEnabled')?.checked);
    const resp = await apiFetch('/api/auth/set_password', {
      method: 'POST',
      body: JSON.stringify({ password: pwd, enable_lock: enableLock }),
    });
    const d = await resp.json();
    if (resp.ok && d.status === 'ok') {
      state.authToken = d.token || '';
      showToast('应用锁密码已保存');
      renderSettingsPage();
    } else {
      showToast(d.error || '密码保存失败');
    }
  });

  document.getElementById('btnLockFromSettings')?.addEventListener('click', async () => {
    await apiFetch('/api/auth/lock', { method: 'POST', body: '{}' });
    state.authToken = '';
    showLockScreen();
  });
}

async function saveSettingsFromForm(silent = false) {
  const activeSwatch = document.querySelector('#accentSwatchRow .color-swatch.active');
  const groupSel = document.getElementById('setGroupSumList');
  const notifSel = document.getElementById('setNotifFilterList');
  const stopCsv = document.getElementById('setStopwordsCsv')?.value || '';

  const payload = {
    themeMode: document.getElementById('setThemeMode')?.value || state.settings.themeMode,
    accentColor: activeSwatch ? activeSwatch.dataset.color : state.settings.accentColor,
    aiEnabled: Boolean(document.getElementById('setAiEnabled')?.checked),
    aiBaseUrl: document.getElementById('setAiBaseUrl')?.value.trim() || '',
    aiModel: document.getElementById('setAiModel')?.value.trim() || '',
    aiKeyRef: document.getElementById('setAiKeyRef')?.value.trim() || '',
    aiGroupSummaryEnabled: Boolean(document.getElementById('setGroupSumEnabled')?.checked),
    aiGroupSummaryIntervalHours: Number(document.getElementById('setGroupSumHours')?.value || 12),
    aiGroupSummaryFilterList: groupSel ? Array.from(groupSel.selectedOptions).map(o => o.value) : [],
    aiInsightEnabled: Boolean(document.getElementById('setInsightEnabled')?.checked),
    aiInsightSilenceDays: Number(document.getElementById('setSilenceDays')?.value || 14),
    aiMessageParseEnabled: Boolean(document.getElementById('setMsgParseEnabled')?.checked),
    aiContextCount: Number(document.getElementById('setContextCount')?.value || 10),
    notificationEnabled: Boolean(document.getElementById('setNotifEnabled')?.checked),
    notificationImportantOnly: Boolean(document.getElementById('setNotifImportant')?.checked),
    notificationFilterList: notifSel ? Array.from(notifSel.selectedOptions).map(o => o.value) : [],
    antiRecallEnabled: Boolean(document.getElementById('setAntiRecall')?.checked),
    autoDownloadHighRes: Boolean(document.getElementById('setAutoHd')?.checked),
    wordCloudExcludeWords: stopCsv.split(/[,，]/).map(x => x.trim()).filter(Boolean),
    authEnabled: Boolean(document.getElementById('setAuthEnabled')?.checked),
    authUseTouchId: Boolean(document.getElementById('setAuthTouchId')?.checked),
  };

  const resp = await apiFetch('/api/settings', { method: 'POST', body: JSON.stringify(payload) });
  const data = await resp.json();
  if (resp.ok && data.status === 'ok') {
    state.settings = Object.assign(state.settings, data.settings || {});
    applyTheme(state.settings.themeMode, state.settings.accentColor);
    updateAiGateIndicators();
    const btnQuickLock = document.getElementById('btnQuickLock');
    if (btnQuickLock) {
      btnQuickLock.style.display = (state.settings.authEnabled && state.settings.hasPassword) ? 'flex' : 'none';
    }
    if (!silent) showToast('设置已保存生效');
  } else if (!silent) {
    showToast(data.error || '保存设置失败');
  }
}

// ==========================================================================
// 辅助选择器填充、朋友圈、单会话弹窗、图片墙、右侧档案面板、灯箱
// ==========================================================================
function populateSessionDropdown(domId, includeAllOption = true, allLabel = '全部活跃会话') {
  const sel = document.getElementById(domId);
  if (!sel) return;
  const prev = sel.value;
  const list = state.uncollapsedSessions.length ? state.uncollapsedSessions : state.sessions.filter(s => !s.is_biz_folder);
  let html = includeAllOption ? `<option value="">${escapeHtml(allLabel)}</option>` : '';
  html += list.slice(0, 120).map(s => `<option value="${escapeHtml(s.username)}">${escapeHtml(s.display_name)}</option>`).join('');
  sel.innerHTML = html;
  if (prev) sel.value = prev;
}

function populateGroupDropdown(domId) {
  const sel = document.getElementById(domId);
  if (!sel) return;
  const groups = (state.uncollapsedSessions.length ? state.uncollapsedSessions : state.sessions).filter(s => s.is_chatroom);
  sel.innerHTML = `<option value="">选择群聊快速总结...</option>` +
    groups.slice(0, 80).map(g => `<option value="${escapeHtml(g.username)}">${escapeHtml(g.display_name)}</option>`).join('');
}

function populateFriendOrGroupSelect(sel, onlyGroups = false, preferred = '') {
  if (!sel) return;
  const prev = preferred || sel.value;
  const base = state.uncollapsedSessions.length ? state.uncollapsedSessions : state.sessions.filter(s => !s.is_biz_folder);
  const filtered = onlyGroups
    ? base.filter(s => s.is_chatroom)
    : base.filter(s => !s.is_chatroom && !s.biz_type && !s.username.startsWith('gh_'));
  sel.innerHTML = filtered.slice(0, 120).map(s => `<option value="${escapeHtml(s.username)}">${escapeHtml(s.display_name)}</option>`).join('');
  if (prev && filtered.some(s => s.username === prev)) {
    sel.value = prev;
  }
}

// 朋友圈加载与渲染
async function loadMoments(reset = true) {
  const container = document.getElementById('momentsContainer');
  const subtitle = document.getElementById('momentsSubtitle');
  if (!container || state.momentsLoading || (!reset && !state.momentsHasMore)) return;
  state.momentsLoading = true;
  if (reset) {
    state.moments = [];
    state.momentsOffset = 0;
    container.innerHTML = '<div class="loading-spinner">正在拉取朋友圈动态...</div>';
  }
  try {
    const q = state.momentsQuery || '';
    const res = await apiFetch(`/api/moments?limit=100&offset=${state.momentsOffset}&query=${encodeURIComponent(q)}&_=${Date.now()}`);
    const data = await res.json();
    if (data.status === 'ok') {
      const page = data.moments || [];
      state.moments = reset ? page : [...state.moments, ...page];
      state.momentsTotal = Number(data.total || state.moments.length);
      state.momentsOffset = Number(data.offset || 0) + page.length;
      state.momentsHasMore = Boolean(data.has_more);
      if (subtitle) {
        subtitle.textContent = `已加载 ${state.moments.length.toLocaleString()} / ${state.momentsTotal.toLocaleString()} 条本机朋友圈记录`;
      }
      renderMoments(state.moments);
      const moreBtn = document.getElementById('btnLoadMoreMoments');
      if (moreBtn) moreBtn.style.display = state.momentsHasMore ? 'inline-flex' : 'none';
    }
  } catch (e) {
    if (reset) container.innerHTML = `<div class="pane-placeholder">${escapeHtml(e.message)}</div>`;
  } finally {
    state.momentsLoading = false;
  }
}

function renderMoments(moments) {
  const container = document.getElementById('momentsContainer');
  if (!moments || !moments.length) {
    container.innerHTML = '<div class="pane-placeholder">未检索到朋友圈动态</div>';
    return;
  }
  container.innerHTML = moments.map(item => {
    const authorName = item.author_name || item.username;
    const initial = (authorName || '?')[0].toUpperCase();
    const bg = getAvatarColor(authorName);
    const avatarHtml = item.avatar_url ? `
      <div class="moment-avatar-box" style="background:${bg}">
        <img src="${escapeHtml(item.avatar_url)}" class="moment-avatar-img" loading="lazy" onerror="this.style.display='none';" />
      </div>
    ` : `<div class="moment-avatar-box" style="background:${bg}">${escapeHtml(initial)}</div>`;

    let mediaHtml = '';
    if (item.media && item.media.length > 0) {
      const count = item.media.length;
      const gridClass = count === 1 ? 'grid-1' : (count <= 4 ? 'grid-2' : 'grid-3');
      const thumbs = item.media.map(m => {
        if (m.type === 'video' || String(m.media_type || '') === '6') {
          return `<div class="moment-media-thumb moment-video-placeholder">小视频</div>`;
        }
        const previewUrl = m.local_url || m.remote_thumb_url || m.thumb || m.url;
        const fullUrl = m.local_url || m.remote_url || m.url || previewUrl;
        return `
          <div class="moment-media-thumb lightbox-trigger" data-image-url="${escapeHtml(fullUrl)}" role="button" tabindex="0">
            <img src="${escapeHtml(previewUrl)}" loading="lazy" onerror="this.style.opacity='0.25';" />
          </div>
        `;
      }).join('');
      mediaHtml = `<div class="moment-media-grid ${gridClass}">${thumbs}</div>`;
    }

    return `
      <div class="moment-card">
        ${avatarHtml}
        <div class="moment-main">
          <div class="moment-author-name">${escapeHtml(authorName)}</div>
          ${item.text ? `<div class="moment-text">${escapeHtml(item.text)}</div>` : ''}
          ${mediaHtml}
          ${item.shared_title ? `<div class="moment-link-card">${escapeHtml(item.shared_title)}</div>` : ''}
          ${item.location ? `<div class="moment-location">${escapeHtml(item.location)}</div>` : ''}
          <div class="moment-footer">${escapeHtml(item.create_time || '')}</div>
        </div>
      </div>
    `;
  }).join('');
  bindImageLightboxInteractions(container);
}

// 图片墙与单会话统计弹窗
async function openMediaGallery() {
  if (!state.currentTalker) return;
  const modal = document.getElementById('mediaGalleryModal');
  const grid = document.getElementById('galleryGrid');
  document.getElementById('galleryTitle').textContent = `${state.currentDisplayName} · 聊天图片墙`;
  grid.innerHTML = '<div class="loading-spinner">正在读取聊天图片...</div>';
  modal.style.display = 'flex';

  const res = await apiFetch(`/api/chat_images?talker=${encodeURIComponent(state.currentTalker)}`);
  const data = await res.json();
  if (data.status === 'ok' && data.images && data.images.length > 0) {
    grid.innerHTML = data.images.map(img => `
      <div class="gallery-thumb-item lightbox-trigger" data-image-url="${escapeHtml(img.img_url)}" role="button" tabindex="0">
        <img src="${escapeHtml(img.img_url)}" loading="lazy" />
        <div class="gallery-thumb-caption">${escapeHtml((img.create_time || '').split(' ')[0])}</div>
      </div>
    `).join('');
    bindImageLightboxInteractions(grid);
  } else {
    grid.innerHTML = '<div class="pane-placeholder">本会话暂无本地图片附件</div>';
  }
}

async function openSessionAnalyticsModal() {
  if (!state.currentTalker) return;
  const modal = document.getElementById('analyticsReportModal');
  const body = document.getElementById('analyticsBody');
  document.getElementById('analyticsTitle').textContent = `${state.currentDisplayName} · 互动统计`;
  body.innerHTML = '<div class="loading-spinner">正在统计...</div>';
  modal.style.display = 'flex';

  const res = await apiFetch(`/api/stats?talker=${encodeURIComponent(state.currentTalker)}`);
  const data = await res.json();
  body.innerHTML = renderSingleStatsCardHtml(data);
}

async function handleExport(format) {
  if (!state.currentTalker) return;
  showToast(`正在导出为 ${format.toUpperCase()}...`);
  try {
    const res = await apiFetch('/api/export', {
      method: 'POST',
      body: JSON.stringify({ talker: state.currentTalker, format, limit: 1000 }),
    });
    const data = await res.json();
    if (data.status === 'ok') {
      showToast(`导出完成：exports/${data.file_name}`);
    } else {
      showToast('导出失败: ' + (data.error || ''));
    }
  } catch (e) {
    showToast('导出失败: ' + e.message);
  }
}

// ==========================================================================
// 右侧「档案」面板（CRM / 商机 / 收藏夹）保留全部既有能力
// ==========================================================================
function copyTextToClipboard(text, okMsg = '已复制') {
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => showToast(okMsg));
  } else {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    showToast(okMsg);
  }
}

function getStoredList(prefix, talker) {
  if (!talker) return [];
  try {
    return JSON.parse(localStorage.getItem(`${prefix}_${talker}`) || '[]');
  } catch (e) {
    return [];
  }
}

function saveStoredList(prefix, talker, list) {
  if (talker) localStorage.setItem(`${prefix}_${talker}`, JSON.stringify(list));
}

function addMsgToCommitments(sender, text, time) {
  if (!state.currentTalker || !text) return;
  const list = getStoredList('custom_commitments', state.currentTalker);
  list.unshift({ uid: 'custom_' + Date.now(), sender: sender || '约定', text, time, isCustom: true });
  saveStoredList('custom_commitments', state.currentTalker, list);
  openDrawer('crm');
  renderCrmDossier(state.lastCrmDossier || {});
  showToast('已收录到客户约定清单');
}

function addMsgToFinancials(sender, text, time) {
  if (!state.currentTalker || !text) return;
  const list = getStoredList('custom_financials', state.currentTalker);
  list.unshift({ uid: 'custom_fin_' + Date.now(), sender: sender || '报价', text, time, isCustom: true });
  saveStoredList('custom_financials', state.currentTalker, list);
  openDrawer('crm');
  renderCrmDossier(state.lastCrmDossier || {});
  showToast('已收录到报价款项节点');
}

function toggleStarMessage(localId, btn, wrap) {
  if (!state.currentTalker || !localId) return;
  const key = `star_${state.currentTalker}_${localId}`;
  const starred = localStorage.getItem(key) === 'true';
  if (starred) {
    localStorage.removeItem(key);
    wrap.classList.remove('is-starred');
    btn.classList.remove('is-active');
    btn.textContent = '星标';
  } else {
    localStorage.setItem(key, 'true');
    wrap.classList.add('is-starred');
    btn.classList.add('is-active');
    btn.textContent = '已星标';
  }
}

async function handleAnalyzeCrm(isAuto = false) {
  if (!state.currentTalker) return;
  const body = document.getElementById('crmBody');
  if (!isAuto && body) body.innerHTML = '<div class="loading-spinner">正在分析往来沟通与承诺...</div>';
  try {
    const res = await apiFetch(`/api/crm?talker=${encodeURIComponent(state.currentTalker)}`);
    const data = await res.json();
    if (data.status === 'ok') {
      state.lastCrmDossier = data.dossier;
      renderCrmDossier(data.dossier);
      const saveBtn = document.getElementById('btnSaveCrmToKb');
      if (saveBtn) saveBtn.style.display = 'inline-flex';
    } else if (body) {
      body.innerHTML = `<div class="pane-placeholder">${escapeHtml(data.error || '暂无足够沟通记录')}</div>`;
    }
  } catch (e) {}
}

function renderCrmDossier(dossier) {
  const body = document.getElementById('crmBody');
  if (!body) return;
  const stats = (dossier && dossier.stats) || {};
  const commits = [...getStoredList('custom_commitments', state.currentTalker), ...((dossier && dossier.commitments) || [])];
  const fins = [...getStoredList('custom_financials', state.currentTalker), ...((dossier && dossier.financials) || [])];

  body.innerHTML = `
    <div class="bento-grid">
      <div class="bento-card">
        <div class="bento-card-header">
          <span class="bento-card-title">沟通统计</span>
          <span class="bento-card-badge">${escapeHtml(state.currentDisplayName)}</span>
        </div>
        <div class="bento-stats-row">
          <div class="bento-stat-box"><div class="bento-stat-value">${stats.total_messages || 0}</div><div class="bento-stat-label">总消息</div></div>
          <div class="bento-stat-box"><div class="bento-stat-value">${stats.sent_by_me || 0}</div><div class="bento-stat-label">我方</div></div>
          <div class="bento-stat-box"><div class="bento-stat-value">${stats.received_from_client || 0}</div><div class="bento-stat-label">对方</div></div>
        </div>
      </div>

      <div class="bento-card">
        <div class="bento-card-header"><span class="bento-card-title">双方履约约定</span><span class="bento-card-badge">${commits.length}</span></div>
        <div class="bento-checklist">
          ${commits.slice(0, 15).map(c => `
            <div class="bento-check-item">
              <div class="bento-check-body">
                <div class="bento-check-header"><span>${escapeHtml(c.sender || '')}</span><span>${escapeHtml((c.time || '').split(' ')[0])}</span></div>
                <div>${escapeHtml(c.text || '')}</div>
              </div>
            </div>
          `).join('') || '<div class="muted-note">暂无约定记录</div>'}
        </div>
      </div>

      <div class="bento-card">
        <div class="bento-card-header"><span class="bento-card-title">报价与款项节点</span><span class="bento-card-badge">${fins.length}</span></div>
        <div class="bento-checklist">
          ${fins.slice(0, 12).map(f => `
            <div class="bento-check-item">
              <div class="bento-check-body">
                <div class="bento-check-header"><span>${escapeHtml(f.sender || '')}</span><span>${escapeHtml((f.time || '').split(' ')[0])}</span></div>
                <div>${escapeHtml(f.text || '')}</div>
              </div>
            </div>
          `).join('') || '<div class="muted-note">暂无报价节点</div>'}
        </div>
      </div>
    </div>
  `;
}

function copyCrmSummary() {
  if (!state.lastCrmDossier) return;
  const stats = state.lastCrmDossier.stats || {};
  let md = `# ${state.currentDisplayName} 沟通档案\n- 总消息: ${stats.total_messages || 0}\n`;
  (state.lastCrmDossier.commitments || []).forEach(c => { md += `- [${c.sender}] ${c.text}\n`; });
  copyTextToClipboard(md, '已复制客户档案 Markdown');
}

async function handleAnalyzeIntel(isAuto = false) {
  if (!state.currentTalker) return;
  const body = document.getElementById('intelBody');
  if (!isAuto && body) body.innerHTML = '<div class="loading-spinner">正在提炼社群商机情报...</div>';
  try {
    const res = await apiFetch(`/api/intel?talker=${encodeURIComponent(state.currentTalker)}&limit=500`);
    const data = await res.json();
    if (data.status === 'ok') {
      state.lastIntelReport = data.report;
      renderIntelReport(data.report);
      const saveBtn = document.getElementById('btnSaveIntelToKb');
      if (saveBtn) saveBtn.style.display = 'inline-flex';
    }
  } catch (e) {}
}

function renderIntelReport(report) {
  const body = document.getElementById('intelBody');
  if (!body || !report) return;
  const opps = report.opportunities || [];
  const tech = report.tech_trends || [];
  body.innerHTML = `
    <div class="bento-card" style="margin-bottom:10px;">
      <div class="bento-card-header"><span class="bento-card-title">有效讨论漏斗</span><span class="bento-card-badge">${report.effective_count ?? report.effective_message_count ?? 0} 条</span></div>
      <div class="muted-note">自动过滤点赞表情噪音，提取合作诉求与行业趋势</div>
    </div>
    <div style="font-weight:600; margin:8px 0 6px;">合作与采购诉求 (${opps.length})</div>
    ${opps.slice(0, 8).map(o => `<div class="intel-card"><div class="intel-card-header"><span class="badge-tag">${escapeHtml(o.sender)}</span><span class="muted-note">${escapeHtml(o.time || '')}</span></div><div>${escapeHtml(o.text)}</div></div>`).join('') || '<div class="muted-note">暂无</div>'}
    <div style="font-weight:600; margin:10px 0 6px;">技术与行业趋势 (${tech.length})</div>
    ${tech.slice(0, 8).map(t => `<div class="intel-card"><div class="intel-card-header"><span class="badge-tag">${escapeHtml(t.sender)}</span><span class="muted-note">${escapeHtml(t.time || '')}</span></div><div>${escapeHtml(t.text)}</div></div>`).join('') || '<div class="muted-note">暂无</div>'}
  `;
}

async function handleSaveToKb(type) {
  let title = '';
  let content = '';
  if (type === 'crm' && state.lastCrmDossier) {
    title = `${state.currentDisplayName}-客户CRM沟通档案`;
    content = `# ${title}\n\n往来消息: ${state.lastCrmDossier.stats?.total_messages || 0} 条\n`;
  } else if (type === 'intel' && state.lastIntelReport) {
    title = `${state.currentDisplayName}-社群商业情报简报`;
    content = `# ${title}\n\n有效讨论: ${state.lastIntelReport.effective_count ?? state.lastIntelReport.effective_message_count ?? 0} 条\n`;
  } else {
    return;
  }
  if (!window.confirm('将另存一份知识库草稿（不覆盖已有文件），是否继续？')) return;
  const res = await apiFetch('/api/save_to_kb', { method: 'POST', body: JSON.stringify({ title, content, type }) });
  const data = await res.json();
  showToast(data.message || data.error || '已处理');
}

let cachedKnowledgeItems = [];
async function loadKnowledge() {
  const body = document.getElementById('knowledgeBody');
  if (!body) return;
  if (cachedKnowledgeItems.length > 0) {
    renderKnowledge(cachedKnowledgeItems);
    return;
  }
  const res = await apiFetch('/api/knowledge');
  const data = await res.json();
  if (data.status === 'ok') {
    cachedKnowledgeItems = data.items || [];
    renderKnowledge(cachedKnowledgeItems);
  }
}

function filterKnowledge(kw) {
  if (!kw) return renderKnowledge(cachedKnowledgeItems);
  renderKnowledge(cachedKnowledgeItems.filter(it =>
    (it.title || '').toLowerCase().includes(kw) || (it.desc || '').toLowerCase().includes(kw)
  ));
}

function renderKnowledge(items) {
  const body = document.getElementById('knowledgeBody');
  if (!body) return;
  body.innerHTML = items.map(it => `
    <div class="intel-card">
      <div class="intel-card-header"><span class="badge-tag">${escapeHtml(it.type_name || '收藏')}</span><span class="muted-note">${escapeHtml(it.time || '')}</span></div>
      <div style="font-weight:600; margin-bottom:4px;">${escapeHtml(it.title || '无标题')}</div>
      <div class="muted-note">${escapeHtml(it.desc || '')}</div>
    </div>
  `).join('') || '<div class="pane-placeholder">未找到收藏记录</div>';
}

// ==========================================================================
// 高清图片灯箱控制器
// ==========================================================================
function setupLightboxControls() {
  if (lightboxControlsInitialized) return;
  const modal = document.getElementById('imageLightboxModal');
  const viewport = document.getElementById('lightboxViewport');
  const img = document.getElementById('lightboxImg');
  if (!modal || !img) return;
  lightboxControlsInitialized = true;

  function updateTransform() {
    img.style.transform = `translate(${state.lightbox.posX}px, ${state.lightbox.posY}px) scale(${state.lightbox.scale}) rotate(${state.lightbox.rotate}deg)`;
    const zoomText = document.getElementById('lightboxZoomLevel');
    if (zoomText) zoomText.textContent = `${Math.round(state.lightbox.scale * 100)}%`;
  }

  function resetTransform() {
    state.lightbox = { scale: 1, rotate: 0, posX: 0, posY: 0, isDragging: false, startX: 0, startY: 0 };
    updateTransform();
  }

  function closeLightbox() {
    modal.style.display = 'none';
    img.src = '';
    img.style.display = 'none';
  }

  document.getElementById('btnZoomIn')?.addEventListener('click', () => { state.lightbox.scale = Math.min(5, state.lightbox.scale + 0.25); updateTransform(); });
  document.getElementById('btnZoomOut')?.addEventListener('click', () => { state.lightbox.scale = Math.max(0.2, state.lightbox.scale - 0.25); updateTransform(); });
  document.getElementById('btnZoomReset')?.addEventListener('click', resetTransform);
  document.getElementById('btnRotateImg')?.addEventListener('click', () => { state.lightbox.rotate = (state.lightbox.rotate + 90) % 360; updateTransform(); });
  document.getElementById('btnCloseLightbox')?.addEventListener('click', closeLightbox);
  modal.addEventListener('click', (e) => { if (e.target === modal || e.target === viewport) closeLightbox(); });
  window.addEventListener('keydown', (e) => { if (modal.style.display !== 'none' && e.key === 'Escape') closeLightbox(); });

  window.openLightbox = function(imgUrl) {
    resetTransform();
    modal.style.display = 'flex';
    const spinner = document.getElementById('lightboxSpinner');
    const dim = document.getElementById('lightboxDim');
    const badge = document.getElementById('lightboxBadge');
    if (spinner) { spinner.style.display = 'block'; spinner.textContent = '正在读取原图...'; }
    img.style.display = 'none';
    document.getElementById('btnDownloadImg').href = imgUrl;
    document.getElementById('btnOpenNewTab').href = imgUrl;
    img.onload = () => {
      if (spinner) spinner.style.display = 'none';
      img.style.display = 'block';
      const w = img.naturalWidth || 0;
      const h = img.naturalHeight || 0;
      if (dim) dim.textContent = `${w} × ${h}`;
      if (badge) badge.textContent = (w <= 320 && h <= 320) ? '本机缩略图' : (w >= 1000 || h >= 1000 ? '高清原图' : '标准图');
    };
    img.onerror = () => {
      if (spinner) spinner.textContent = '本机未找到该图片缓存';
    };
    img.src = imgUrl;
  };
}

function bindImageLightboxInteractions(root) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  root.querySelectorAll('.lightbox-trigger').forEach(wrap => {
    if (wrap.dataset.lightboxBound === '1') return;
    wrap.dataset.lightboxBound = '1';
    wrap.addEventListener('click', (e) => {
      const imgUrl = wrap.dataset.imageUrl || wrap.querySelector('img')?.src || '';
      if (imgUrl && typeof window.openLightbox === 'function') {
        e.preventDefault();
        e.stopPropagation();
        window.openLightbox(imgUrl);
      }
    });
  });
}

window.selectSession = selectSession;

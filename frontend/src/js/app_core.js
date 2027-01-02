/* Multi-JAgent — Tix Enterprise Monochrome 3-Pane Workspace */
(() => {
  'use strict';

  const {
    PACE_MODES,
    icon, formatNumber, formatCompactTokens, formatBytes, shortTime,
    formatDurationRun, workspaceFolderName, isActive,
  } = window.MJ.constants;
  const { computeTrajectoryMetrics, renderContextCacheSvg, renderInspector } = window.MJ.inspector;
  // Sprint 1：任务账本 / 策略徽标 / 门禁拦截卡片（由 src/js/inspector.js 挂载）
  const { renderTaskLedgerHtml, renderPolicyBadge, renderGateBlockedCard } = window.MJ.inspector;
  const {
    renderBillingView, renderEvalsView, resolveActiveProjectPath,
    renderMemoryView, renderRulesView, renderMcpView, renderSettingsView, renderAgentsView,
  } = window.MJ.views;
  // 用户与权限管理视图（由 src/js/users.js 在 app.js 之前挂载到 window.MJ）
  const { renderUsersView } = window.MJ;
  // Sprint 3 / BUG-UI-SYNC-01：状态同步纯函数层（src/js/ui_sync.js，constants 之后、app 之前求值）
  const {
    runView, needsResync, shouldResubscribe, shouldCloseStream,
    isActiveStatus, isTerminalStatus, SYNC_POLL_MS,
  } = window.MJ.uiSync;

  // PERSONAS / STATUS_LABEL / EVENT_LABELS / PERMISSION_MODES / ICONS 统一由
  // src/js/constants.js 定义并挂在 window.MJ.constants 上；这里只保留模块级别名，
  // 避免同一份数据维护两份（src/main.js 保证 constants.js 先于 app.js 求值）。
  const PERSONAS = window.MJ.constants.PERSONAS;
  const STATUS_LABEL = window.MJ.constants.STATUS_LABEL;
  const TASK_STATUS_LABEL = window.MJ.constants.TASK_STATUS_LABEL;
  const EVENT_LABELS = window.MJ.constants.EVENT_LABELS;
  const PERMISSION_MODES = window.MJ.constants.PERMISSION_MODES;
  const ICONS = window.MJ.constants.ICONS;

  const IS_MAC = window.MJ.constants.IS_MAC;
  const KBD_SEARCH = window.MJ.constants.KBD_SEARCH;


  const render = (...args) => window.MJ._app.render(...args);
  const renderOverlays = (...args) => window.MJ._app.renderOverlays(...args);

  const state = {
    theme: document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light',
    themeLocked: false,
    siderCollapsed: false,
    navView: 'chat', // 'home' | 'chat' | 'agents' | 'billing' | 'evals' | 'memory' | 'rules' | 'mcp' | 'settings' | 'users'
    usersView: { loaded: false },
    inspectorOpen: (() => {
      try { return localStorage.getItem('tix_inspector') === '1'; } catch (e) { return false; }
    })(),
    inspectorTab: 'overview', // 'overview' | 'tools' | 'members' | 'files' | 'tasks'
    chartMode: 'fused', // 'fused' | 'split'
    chartScope: 'main', // 'main' | 'all'
    meta: null,
    metaError: null,
    authRequired: false,
    authError: null,
    runs: [],
    currentRun: null,
    selectedRunId: null,
    selectedAgentFilter: null,
    wsFiles: [],
    checkpoints: [],
    expandedDiffs: {},
    pendingApprovals: [],
    tasks: [],
    tasksLoadedForRun: null,
    gitInfo: null,
    gitDiffOpen: false,
    homeAttachments: [],
    followupAttachments: [],
    pendingAttachTarget: 'chat',
    desktopNotify: (() => {
      try { return localStorage.getItem('tix_desktop_notify') === '1'; } catch (e) { return false; }
    })(),
    extModal: { loading: false, memories: [], mcpServers: [], rules: null, memDraft: '', memScope: 'global', memCat: 'preference', settingsDraft: null, settingsSaving: false },
    projects: [],
    activeProjectPath: '',
    memFilter: 'all',
    rulesDraft: '',
    rulesSaving: false,
    mcpForm: {
      editing: false,
      name: '',
      scope: 'global',
      transport: 'http',
      url: '',
      auth_type: 'none',
      auth_header_name: 'X-API-Key',
      auth_token: '',
      headersJson: '',
      command: '',
      args: '',
      envJson: '',
      saving: false,
      testing: false,
      testResult: null,
    },
    mcpSavedTests: {},
    analytics: { loading: false, usage: null, evals: [], evalCases: [], runningEval: false, collectingFailures: false },
    liveStream: { active: false, agentLabel: '', reasoning: '', content: '', shellLines: [] },
    selectedFilePath: null,
    selectedFileContent: null,
    selectedFileLoading: false,
    permMenuOpen: false,
    searchOpen: false,
    searchQuery: '',
    deleteTarget: null,
    deleteSending: false,
    renameTarget: null,
    renameDraft: '',
    renameSending: false,
    homeDraft: '',
    homeWorkspace: '',
    homeShowWs: false,
    homePermission: 'workspace_write',
    homePace: 'standard',
    homePlanMode: false,
    homeSending: false,
    chatPace: 'standard',
    chatPlanMode: false,
    planReviseDraft: '',
    planActionSending: false,
    lastRenderSig: '',
    scrollChatToBottom: false,
    lastRenderedRunId: null,
    optimisticMessages: {},
    followupDrafts: {},             // runId -> 未发送的追问草稿（按会话隔离）
    followupAttachmentsByRun: {},   // runId -> 未发送的附件（按会话隔离）
    followupDraft: '',
    followupSending: false,
    stoppingRunId: null,
    directiveOpen: false,
    directiveSending: false,
    directiveError: null,
    directiveDraft: { title: '', description: '', workspace_path: '', permission_mode: 'workspace_write' },
    reworkOpen: false,
    reworkNote: '',
    reworkSending: false,
    artifact: { open: false, loading: false, record: null, error: null, mode: 'source' },
    xray: { open: false, loading: false, step: 1, totalSteps: 0, data: null, error: null, tab: 'messages', onlyChanged: false, query: '', expanded: {} },
    wsPicker: { open: false, target: 'chat', loading: false, sending: false, pathInput: '', browseData: null, error: null },
    eventSource: null,
    streamRunId: null,
    streamReconnectTimer: null,   // SSE 断线重连的 pending timer（防止"幽灵流"）
    streamReconnectRunId: null,   // pending timer 归属的 runId
    streamRetryDelay: 1000,       // SSE 重连退避：1000 → 2000 → 4000 → 8000 → 上限 15000
    streamLastEventId: 0,         // SSE 已收到的最大事件序号（重连时作为 after= 游标）
    streamCursorRunId: null,      // 上述游标归属的 runId
    refreshTimer: null,
    runCache: new Map(),
    selectAbort: null,
    filesLoadedForRun: null,
    gitLoadedForRun: null,
    toastTimer: null,
    lastThemeToggleAt: 0,
    // BUG-UI-SYNC-01：外部追问 / 后端重启后的自动同步
    syncInFlight: false,   // 防重入：同一时刻只允许一个 syncSelectedRun 在跑
    syncTimer: null,       // 低频后台轮询定时器
    syncWarnAt: 0,         // 同步失败的控制台告警节流时间戳
  };

  /* ============================================================================
     BUG-UI-SYNC-01：唯一「当前 run 视图模型」
     顶部徽章 / 左侧会话列表 / 底部输入框状态栏三处都从这里取值，不再各自读
     state.runs 的陈旧 stub 或 state.currentRun 的旧快照，避免状态分裂。
     ============================================================================ */
  function currentRunView() {
    const run = state.currentRun;
    const runId = run ? run.id : state.selectedRunId;
    // 任务计数只认「属于当前 run」的账本：state.tasksLoadedForRun === runId
    return runView(run, state.tasks, state.tasksLoadedForRun, runId, (state.pendingApprovals || []).length);
  }

  // XSS 转义统一复用 constants.js 的实现（转义字符集完全一致：[&<>"']），
  // 保留同名绑定，避免改动数百处调用点。
  const escapeHtml = window.MJ.constants.escapeHtml;

  function syncThemeColor() {
    try {
      const bg = getComputedStyle(document.documentElement).getPropertyValue('--tix-bg').trim();
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta && bg) meta.setAttribute('content', bg);
    } catch (e) { /* ignore */ }
  }

  function applyTheme(theme, persist = false) {
    state.theme = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = state.theme;
    document.documentElement.style.colorScheme = state.theme;
    if (persist) {
      state.themeLocked = true;
      try { localStorage.setItem('tix_theme', state.theme); } catch (e) { /* ignore */ }
    }
    syncThemeColor();
    render();
  }

  function toggleTheme() {
    const now = Date.now();
    if (now - state.lastThemeToggleAt < 250) return;
    state.lastThemeToggleAt = now;
    applyTheme(state.theme === 'dark' ? 'light' : 'dark', true);
  }

  try {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    if (mq && mq.addEventListener) {
      mq.addEventListener('change', (ev) => {
        const hasUrl = new URLSearchParams(window.location.search).get('theme');
        let hasSaved = false;
        try { hasSaved = !!localStorage.getItem('tix_theme'); } catch (e) { /* ignore */ }
        if (!hasUrl && !hasSaved && !state.themeLocked) {
          applyTheme(ev.matches ? 'dark' : 'light', false);
        }
      });
    }
  } catch (e) { /* ignore */ }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      ...options,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    });
    let payload = null;
    try { payload = await res.json(); } catch (e) { payload = null; }
    if (!res.ok) {
      const msg = payload?.detail || payload?.error || `请求失败 (${res.status})`;
      throw new Error(msg);
    }
    return payload;
  }

  /* Safe Markdown Renderer (XSS-hardened, preserving MJBLOCKPLACEHOLDER) */
  function renderInline(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    return html;
  }

  const _mdCache = new Map();
  window.MJ.renderMarkdown = renderMarkdown;

  function renderMarkdown(raw) {
    const src = String(raw || '').replace(/\r\n/g, '\n');
    const cachedHtml = _mdCache.get(src);
    if (cachedHtml !== undefined) return cachedHtml;
    const blocks = [];
    const tokenized = src.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = blocks.length;
      blocks.push(`<pre class="md-code"><code class="lang-${escapeHtml(lang || 'text')}">${escapeHtml(code.replace(/\n$/, ''))}</code></pre>`);
      return `\n\n@@MJBLOCKPLACEHOLDER_${idx}@@\n\n`;
    });

    const lines = tokenized.split('\n');
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!trimmed) { i += 1; continue; }

      const blockMatch = trimmed.match(/^@@MJBLOCKPLACEHOLDER_(\d+)@@$/);
      if (blockMatch) {
        out.push(blocks[Number(blockMatch[1])] || '');
        i += 1;
        continue;
      }

      if (/^#{1,4}\s/.test(trimmed)) {
        const level = trimmed.match(/^(#+)/)[1].length;
        out.push(`<h${level}>${renderInline(trimmed.slice(level + 1))}</h${level}>`);
        i += 1;
        continue;
      }

      if (trimmed.startsWith('|') && i + 1 < lines.length && /^\s*\|?\s*[-:| ]+\|/.test(lines[i + 1])) {
        const parseRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
        const headers = parseRow(trimmed);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith('|')) {
          rows.push(parseRow(lines[i]));
          i += 1;
        }
        out.push(
          `<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${renderInline(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
        );
        continue;
      }

      if (/^[-*]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
          items.push(`<li>${renderInline(lines[i].trim().replace(/^[-*]\s+/, ''))}</li>`);
          i += 1;
        }
        out.push(`<ul>${items.join('')}</ul>`);
        continue;
      }

      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${renderInline(lines[i].trim().replace(/^\d+\.\s+/, ''))}</li>`);
          i += 1;
        }
        out.push(`<ol>${items.join('')}</ol>`);
        continue;
      }

      if (trimmed.startsWith('>')) {
        const quotes = [];
        while (i < lines.length && lines[i].trim().startsWith('>')) {
          quotes.push(renderInline(lines[i].trim().replace(/^>\s?/, '')));
          i += 1;
        }
        out.push(`<blockquote>${quotes.join('<br/>')}</blockquote>`);
        continue;
      }

      const para = [];
      while (i < lines.length && lines[i].trim() && !/^#{1,4}\s|^[-*]\s+|^\d+\.\s+|^>|^@@MJBLOCKPLACEHOLDER_/.test(lines[i].trim())) {
        para.push(renderInline(lines[i].trim()));
        i += 1;
      }
      if (para.length) out.push(`<p>${para.join(' ')}</p>`);
    }
    const html = `<div class="markdown-body">${out.join('\n')}</div>`;
    if (_mdCache.size >= 200) {
      const oldestKey = _mdCache.keys().next().value;
      if (oldestKey !== undefined) _mdCache.delete(oldestKey);
    }
    _mdCache.set(src, html);
    return html;
  }

  /* ============================================================================
     RENDER: LEFT SIDEBAR (.tix-sider)
     ============================================================================ */

  const flags = { pageUnloaded: false, syncInFlight: false };
  window.MJ._app = {
    state, flags,
    PACE_MODES, PERSONAS, STATUS_LABEL, TASK_STATUS_LABEL, EVENT_LABELS,
    PERMISSION_MODES, ICONS, IS_MAC, KBD_SEARCH,
    icon, escapeHtml, formatNumber, formatCompactTokens, formatBytes, shortTime,
    formatDurationRun, workspaceFolderName, isActive,
    computeTrajectoryMetrics, renderContextCacheSvg, renderInspector,
    renderTaskLedgerHtml, renderPolicyBadge, renderGateBlockedCard,
    renderBillingView, renderEvalsView, resolveActiveProjectPath,
    renderMemoryView, renderRulesView, renderMcpView, renderSettingsView, renderAgentsView,
    renderUsersView,
    runView, needsResync, shouldResubscribe, shouldCloseStream,
    isActiveStatus, isTerminalStatus, SYNC_POLL_MS,
    currentRunView, syncThemeColor, applyTheme, toggleTheme, api,
    renderInline, renderMarkdown,
  };
})();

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
  function renderSidebar(run) {
    const curView = currentRunView();
    return `
      <aside class="tix-sider ${state.siderCollapsed ? 'is-collapsed' : ''}" aria-label="导航与会话">
        <div class="sider-brand">
          <button class="brand-btn" type="button" data-action="set-nav" data-nav="chat" title="Multi-JAgent">
            <span class="brand-mark">${icon('cpu', 15)}</span>
            <span class="brand-label">本地空间</span>
          </button>
          <button class="icon-btn" type="button" data-action="toggle-sider" aria-label="折叠侧栏" title="折叠/展开侧栏">
            ${icon('sidebar', 15)}
          </button>
        </div>

        <div class="sider-new-wrap">
          <button class="sider-new-btn" type="button" data-action="new-chat-home" title="新建对话">
            <span class="sider-new-left">${icon('plus', 15)} <span class="sider-item-text">新建会话</span></span>
          </button>
        </div>

        <div class="sider-scroll">
          <div class="sider-group-label"><span>工作区</span></div>
          <button class="sider-nav-item ${state.navView === 'chat' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="chat" title="对话工作台">
            ${icon('chat', 15)} <span class="sider-item-text">对话</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'agents' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="agents" title="SubAgent 角色模板库（角色模板，不是本次运行的成员）">
            ${icon('users', 15)} <span class="sider-item-text">角色模板</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'billing' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="billing" title="用量统计与费用账单">
            ${icon('receipt', 15)} <span class="sider-item-text">用量账单</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'evals' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="evals" title="确定性工程回归与失败回放（不是模型能力基准）">
            ${icon('activity', 15)} <span class="sider-item-text">工程回归</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'memory' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="memory" title="持久化记忆管理">
            ${icon('bookmark', 15)} <span class="sider-item-text">记忆管理</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'rules' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="rules" title="项目规则文件">
            ${icon('file', 15)} <span class="sider-item-text">项目规则</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'mcp' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="mcp" title="MCP 工具扩展">
            ${icon('box', 15)} <span class="sider-item-text">MCP 扩展</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'settings' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="settings" title="运行设置与安全沙盒">
            ${icon('sliders', 15)} <span class="sider-item-text">运行与安全</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'users' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="users" title="用户与权限管理">
            ${icon('shieldCheck', 15)} <span class="sider-item-text">用户权限</span>
          </button>

          <div class="sider-rule"></div>

          <div class="sider-group-label">
            <span>项目会话 (${state.runs.length})</span>
            <button class="icon-btn" type="button" data-action="open-search" aria-label="搜索会话" title="搜索会话 (${KBD_SEARCH})">${icon('search', 13)}</button>
          </div>
          <div class="sider-sessions">
            ${state.runs.length ? state.runs.map((r) => {
              const sel = run && r.id === run.id && state.navView === 'chat';
              // BUG-UI-SYNC-01：选中行一律用更权威的 currentRun 视图（state.runs 里的
              // 列表 stub 可能滞后于详情接口）；非选中行才用列表数据。
              const rowView = (curView && curView.id === r.id)
                ? curView
                : runView(r, null, null, r.id, r.pending_approvals || 0);
              const dotClass = rowView.dotClass;
              const statusText = rowView.statusLabel;
              return `
                <div class="session-row-wrap">
                  <button class="session-row ${sel ? 'active' : ''}" type="button" data-action="select-run" data-run-id="${escapeHtml(r.id)}">
                    <div class="session-row-top">
                      <span class="status-dot dot-${escapeHtml(dotClass)}"></span>
                      <span class="session-row-title">${escapeHtml(r.title)}</span>
                    </div>
                    <div class="session-row-meta tix-mono">
                      <span>${r.completed_subagents || 0}/${r.subagent_count || 0} 子代理</span>
                      <span>${escapeHtml(statusText)}</span>
                    </div>
                  </button>
                  <div class="session-row-actions">
                    <button class="session-act-btn" type="button" data-action="open-rename-run" data-run-id="${escapeHtml(r.id)}" data-run-title="${escapeHtml(r.title)}" aria-label="重命名会话" title="重命名">${icon('edit', 12)}</button>
                    <button class="session-act-btn session-del-btn" type="button" data-action="confirm-delete-run" data-run-id="${escapeHtml(r.id)}" data-run-title="${escapeHtml(r.title)}" aria-label="删除会话" title="删除会话">${icon('trash', 12)}</button>
                  </div>
                </div>`;
            }).join('') : '<p class="subagent-meta" style="padding:8px 9px;">暂无会话，点击上方新建。</p>'}
          </div>
        </div>

        <div class="sider-footer">
          <div class="sider-footer-left">
            <span class="status-dot dot-${state.runs.some(isActive) ? 'running' : 'completed'}"></span>
            <span class="sider-footer-label">${escapeHtml(state.meta?.provider?.model || 'local')}</span>
          </div>
          <div class="sider-footer-actions">
            <button class="icon-btn" type="button" data-action="toggle-theme" aria-pressed="${state.theme === 'dark' ? 'true' : 'false'}" aria-label="切换深浅主题" title="切换深浅主题">
              ${icon(state.theme === 'dark' ? 'sun' : 'moon', 15)}
              <span class="tix-sr-only">切换主题</span>
            </button>
          </div>
        </div>
      </aside>`;
  }

  /* ============================================================================
     RENDER: TOP UNIFIED HEADER (.tix-header) — AI Team on Top!
     ============================================================================ */
  function renderTopHeader(run) {
    const subs = run?.subagents || [];
    const wsName = workspaceFolderName(run?.workspace_path);
    const toolCount = (run?.events || []).filter((e) => e.type === 'tool_call').length;
    // BUG-UI-SYNC-01：任务计数只认当前 run 的任务账本（view.showTaskCount 已校验归属），
    // 未加载完就省略计数，绝不复用上一个 run 的任务数。
    const view = currentRunView();
    const taskTotal = view.showTaskCount ? view.totalTasks : 0;
    const taskDone = view.showTaskCount ? view.doneTasks : 0;
    const taskBlocked = view.showTaskCount ? view.blockedTasks : 0;

    const teamChips = PERSONAS.map((p) => {
      const matched = subs.filter((s) => p.types.includes(s.agent_type));
      const latest = matched[matched.length - 1] || null;
      let dotCls = '';
      if (latest) {
        if (latest.status === 'running' || latest.status === 'queued') dotCls = 'dot-running';
        else if (latest.status === 'completed') dotCls = 'dot-completed';
        else if (latest.status === 'failed' || latest.status === 'cancelled') dotCls = 'dot-failed';
      }
      const active = state.selectedAgentFilter === p.id;
      return `
        <button class="team-chip ${active ? 'active' : ''}" type="button" data-action="select-agent" data-agent-id="${escapeHtml(p.id)}" title="${escapeHtml(p.name)} · ${escapeHtml(p.role)}">
          <span class="status-dot ${dotCls}"></span>
          <span>${escapeHtml(p.name)}</span>
          ${matched.length ? `<span class="team-chip-count">${matched.length}</span>` : ''}
        </button>`;
    }).join('');

    return `
      <header class="tix-header">
        <div class="header-left">
          <span class="header-ws-chip">${icon('folder', 13)} <span>${escapeHtml(wsName)}</span></span>
          ${taskTotal ? `
            <span class="header-ws-chip" title="任务账本进度：${taskDone}/${taskTotal} 已完成">
              <span class="task-badge is-${taskBlocked ? 'blocked' : 'done'}">${escapeHtml(taskBlocked ? TASK_STATUS_LABEL.blocked : TASK_STATUS_LABEL.done)}</span>
              <span class="tix-mono">${taskDone}/${taskTotal}</span>
            </span>` : ''}
          <span class="header-sep">/</span>
          <h1 class="header-session-title">${run ? escapeHtml(run.title) : 'Multi-JAgent 多智能体协同工作台'}</h1>
        </div>

        <div class="header-team" role="toolbar" aria-label="AI 团队成员">
          ${teamChips}
        </div>

        <div class="header-actions">
          <button class="icon-btn is-bordered" type="button" data-action="open-search" aria-label="搜索会话" title="快速搜索会话 (${KBD_SEARCH})">
            ${icon('search', 14)}
          </button>
          <button class="icon-btn is-bordered" type="button" data-action="toggle-theme" aria-pressed="${state.theme === 'dark' ? 'true' : 'false'}" aria-label="切换夜间/日间模式" title="切换夜间/日间模式">
            ${icon(state.theme === 'dark' ? 'sun' : 'moon', 14)}
            <span class="tix-sr-only">切换主题</span>
          </button>
          ${run ? `
            <a class="icon-btn is-bordered" href="/api/runs/${encodeURIComponent(run.id)}/export" download data-action="approve-export" aria-label="导出交付包" title="导出交付包 (.zip)">
              ${icon('download', 14)}
            </a>` : ''}
          <button class="header-badge-btn ${state.inspectorOpen ? 'active' : ''}" type="button" data-action="toggle-inspector" aria-pressed="${state.inspectorOpen ? 'true' : 'false'}" title="展开/收起执行轨迹">
            ${icon('activity', 14)}
            <span>执行轨迹</span>
            ${toolCount ? `<span class="tix-mono">${toolCount}</span>` : ''}
          </button>
          <button class="header-btn-primary" type="button" data-action="open-directive">
            ${icon('plus', 14)} <span>新建任务</span>
          </button>
        </div>
      </header>`;
  }

  /* ============================================================================
     RENDER: RIGHT SIDE INSPECTOR — 「执行轨迹」
     ============================================================================ */
  /* ============================================================================
     RENDER: CENTER MAIN AREA (Chat / Board / Agents)
     ============================================================================ */
  function renderHomeView() {
    const goals = state.meta?.starter_goals || [];
    const curPerm = PERMISSION_MODES.find((m) => m.id === state.homePermission) || PERMISSION_MODES[1];
    return `
      <div class="canvas-scroll home-canvas">
        <div class="home-stage">
          <div class="home-greeting">
            <h2>你好，今天想推进什么工作？</h2>
            <p>直接输入你的目标（周报、方案、财务核算、客户话术或代码任务），系统会自动调度团队协作交付。</p>
          </div>

          <div class="composer-shell">
            <form id="home-form" class="composer-form">
              <textarea id="home-input" rows="3" placeholder="例如：帮我整理本周业务复盘与下周决策简报…（Enter 立即开始，Shift+Enter 换行）">${escapeHtml(state.homeDraft)}</textarea>
              ${state.homeShowWs ? `
                <div style="display:flex;gap:6px;align-items:center;">
                  <input id="home-ws" class="home-ws-input" style="flex:1;" type="text" value="${escapeHtml(state.homeWorkspace)}" placeholder="可选：输入本地工作区目录路径（留空则自动新建沙盒目录）" />
                  <button class="file-chip" type="button" data-action="open-ws-picker" data-target="home">${icon('folder', 12)} 浏览</button>
                </div>` : ''}
              ${state.homeAttachments.length ? `
                <div class="chip-row">${state.homeAttachments.map((a) => `
                  <span class="file-chip">${escapeHtml(a.name)} (${formatBytes(a.size)}) <button type="button" class="chip-x" data-action="remove-attachment" data-target="home" data-aid="${escapeHtml(a.id)}">×</button></span>`).join('')}</div>` : ''}
              <div class="composer-toolbar">
                <div class="composer-left-tools">
                  <button class="icon-btn is-bordered" type="button" data-action="pick-attachment" data-target="home" aria-label="添加附件" title="上传代码/文档/截图附件">${icon('paperclip', 14)}</button>
                  <div class="perm-switcher">
                    <button class="perm-trigger ${curPerm.id === 'full_access' ? 'is-full' : ''}" type="button" data-action="toggle-perm-menu" aria-haspopup="menu" aria-expanded="${state.permMenuOpen ? 'true' : 'false'}" title="${escapeHtml(curPerm.desc)}">
                      ${icon(curPerm.icon, 13)}
                      <span>${escapeHtml(curPerm.label)}</span>
                      ${icon('chevronUp', 12)}
                    </button>
                    ${state.permMenuOpen ? `
                      <div class="perm-menu" role="menu" aria-label="工作区权限模式">
                        ${PERMISSION_MODES.map((m) => `
                          <button class="perm-option ${m.id === curPerm.id ? 'active' : ''}" type="button" role="menuitemradio" aria-checked="${m.id === curPerm.id ? 'true' : 'false'}" data-action="set-home-perm" data-mode="${m.id}">
                            <span class="perm-option-icon">${icon(m.icon, 15)}</span>
                            <span class="perm-option-body">
                              <strong>${escapeHtml(m.label)}</strong>
                              <span>${escapeHtml(m.desc)}</span>
                            </span>
                            <span class="perm-option-check">${m.id === curPerm.id ? icon('check', 14) : ''}</span>
                          </button>`).join('')}
                      </div>` : ''}
                  </div>
                  <button class="file-chip" type="button" data-action="open-ws-picker" data-target="home" title="点击绑定或切换工作区目录">
                    ${icon('folder', 12)}
                    <span class="tix-mono">${escapeHtml(state.homeWorkspace.trim() ? workspaceFolderName(state.homeWorkspace) : '沙盒目录')}</span>
                  </button>
                  <div class="chip-row" style="gap:3px;margin:0;" title="执行节奏档位">
                    ${PACE_MODES.map((pm) => `<button class="file-chip ${state.homePace === pm.id ? 'active' : ''}" style="${state.homePace === pm.id ? 'background:var(--tix-accent);color:#fff;border-color:var(--tix-accent);' : ''}" type="button" data-action="set-home-pace" data-pace="${pm.id}" title="${escapeHtml(pm.desc)}">${escapeHtml(pm.label)}</button>`).join('')}
                  </div>
                  <button class="file-chip ${state.homePlanMode ? 'active' : ''}" style="${state.homePlanMode ? 'background:#1d4ed8;color:#fff;border-color:#1d4ed8;' : ''}" type="button" data-action="toggle-home-plan" title="开启后先只读调研并输出执行计划，经你批准后再动手">
                    <span>${state.homePlanMode ? '✓ Plan 先行' : 'Plan 先行'}</span>
                  </button>
                </div>
                <div class="composer-right-tools">
                  <span class="model-chip">${escapeHtml(state.meta?.provider?.model || 'local')}</span>
                  <button class="btn-send-circle" type="submit" ${state.homeSending ? 'disabled' : ''} aria-label="开始任务" title="立即开始">${icon('send', 15)}</button>
                </div>
              </div>
            </form>
          </div>

          <div>
            <div class="sider-group-label" style="padding:2px 0 8px;"><span>按岗位一键开局</span></div>
            <div class="template-grid">
              ${goals.map((g, idx) => `
                <button class="template-card" type="button" data-action="use-template" data-idx="${idx}">
                  <span class="template-role">${escapeHtml(g.role || '通用')}</span>
                  <strong>${escapeHtml(g.label)}</strong>
                  <span class="template-desc">${escapeHtml(g.summary || g.brief?.description || '')}</span>
                </button>`).join('')}
            </div>
          </div>
        </div>
      </div>`;
  }

  function renderChatView(run) {
    if (!run) return renderHomeView();

    // BUG-UI-SYNC-01：底部状态栏 / 停止按钮 / 占位符与顶部徽章读同一个视图模型
    const view = currentRunView();
    const active = view.isActive;
    const totalTok = (run.input_tokens || 0) + (run.output_tokens || 0);
    const subs = run.subagents || [];
    const runningSubs = subs.filter((s) => s.status === 'running' || s.status === 'queued');
    const toolEvents = (run.events || []).filter((e) => e.type === 'tool_call');
    const policyEvents = (run.events || []).filter((e) => e.type === 'policy_decision');
    const gateBlockedEvents = (run.events || []).filter((e) => e.type === 'completion_gate_blocked');
    // 审批 comment 回灌：tool_call 摘要里的 approval_comment（后端 _SUMMARY_KEYS 新增字段）
    const commentedTools = toolEvents.filter((e) => {
      const summary = e.data?.result || e.data?.summary || null;
      return Boolean(summary && summary.approval_comment);
    });
    const latestEvent = (run.events || []).filter((e) => e.type !== 'tool_call' && e.type !== 'llm_call').slice(-1)[0];
    const currentPerm = PERMISSION_MODES.find((m) => m.id === (run.permission_mode || 'workspace_write')) || PERMISSION_MODES[1];

    const serverConv = Array.isArray(run.conversation) && run.conversation.length
      ? run.conversation
      : [
          { role: 'user', kind: 'initial', content: run.brief?.description || run.title, ts: run.created_at },
          ...(run.final_response ? [{ role: 'assistant', kind: 'reply', content: run.final_response, ts: run.finished_at }] : []),
        ];
    const serverUserTexts = new Set(serverConv.filter((m) => m.role === 'user').map((m) => m.content));
    const pendingOpts = (state.optimisticMessages[run.id] || []).filter((m) => !serverUserTexts.has(m.content));
    if (state.optimisticMessages[run.id] && pendingOpts.length !== state.optimisticMessages[run.id].length) {
      state.optimisticMessages[run.id] = pendingOpts;
    }
    const conversation = [...serverConv, ...pendingOpts];

    return `
      <div class="canvas-scroll">
        <div class="chat-thread">
          ${conversation.map((turn, idx) => {
            if (turn.role === 'user') {
              return `
                <div class="chat-row chat-row-user">
                  <div class="chat-user-meta tix-mono">${turn.ts ? escapeHtml(shortTime(turn.ts)) : '你'}</div>
                  <div class="chat-msg-user">${escapeHtml(turn.content)}${turn.pending ? '<span class="chat-pending">发送中…</span>' : ''}</div>
                </div>`;
            }
            return `
              <div class="chat-row chat-row-assistant">
                <div class="chat-assistant-head">
                  <span class="chat-assistant-brand">
                    <span class="chat-avatar">${icon('cpu', 12)}</span>
                    <span>Multi-JAgent</span>
                    <span class="subagent-meta">${escapeHtml(run.model)}</span>
                  </span>
                  <div class="chat-assistant-tools">
                    ${subs.length ? `<button class="mini-pill" type="button" data-action="open-inspector-tab" data-tab="members"><span class="status-dot dot-${escapeHtml(view.dotClass)}"></span><span>${subs.length} 个子代理协同</span></button>` : ''}
                    <button class="file-chip" type="button" data-action="copy-msg" data-msg-idx="${idx}">${icon('copy', 12)} 复制</button>
                  </div>
                </div>
                <div class="chat-assistant-body">${renderMarkdown(turn.content)}</div>
              </div>`;
          }).join('')}

          ${active ? `
            <div class="chat-thinking">
              <span class="thinking-dot"></span>
              <div class="chat-thinking-body">
                <strong>${runningSubs.length ? `正在协同 ${runningSubs.map((s) => escapeHtml(s.role)).join(' · ')}` : '主 Agent 正在思考与调度…'}</strong>
                ${latestEvent ? `<span>${escapeHtml(latestEvent.message)}</span>` : ''}
              </div>
            </div>
            <div id="live-stream-slot">${renderLiveStreamHtml()}</div>` : ''}
          ${(toolEvents.length || state.checkpoints.length) ? `
            <details class="inline-trace-card">
              <summary class="inline-trace-sum tix-mono">
                <span>执行过程：${toolEvents.length} 次工具调用 · ${state.checkpoints.length} 处文件变更</span>
                <span class="subagent-meta">点击展开</span>
              </summary>
              <div class="inline-trace-body">
                ${toolEvents.slice(-8).reverse().map((ev) => `
                  <div class="inline-trace-row">
                    <span class="status-dot ${ev.data?.ok !== false ? 'dot-completed' : 'dot-failed'}"></span>
                    <span class="tix-mono">${escapeHtml(ev.data?.tool || 'tool')}</span>
                    <span class="subagent-meta" style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(ev.message)}</span>
                  </div>`).join('')}
                ${state.checkpoints.length ? `
                  <div class="chip-row" style="margin-top:4px;">
                    ${state.checkpoints.slice(-6).map((cp) => `<button class="file-chip tix-mono" type="button" data-action="open-inspector-tab" data-tab="files">${escapeHtml(cp.path)} +${cp.added_lines || 0}/-${cp.removed_lines || 0}</button>`).join('')}
                  </div>` : ''}
              </div>
            </details>` : ''}
          ${run.status === 'awaiting_plan' ? `
            <div class="tix-card" style="padding:14px 16px;border-color:#3b82f6;background:rgba(59,130,246,0.06);display:flex;flex-direction:column;gap:10px;">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                <strong style="font-size:13.5px;">📋 执行计划已就绪，等待你的批准</strong>
                <span class="subagent-meta">当前未做任何修改</span>
              </div>
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                <button class="tix-btn primary" type="button" data-action="approve-plan" ${state.planActionSending ? 'disabled' : ''}>${state.planActionSending ? '正在启动…' : '✅ 批准并开始执行'}</button>
                <input id="plan-revise-input" type="text" value="${escapeHtml(state.planReviseDraft)}" placeholder="如需调整计划，输入修改意见…" style="flex:1;min-width:180px;padding:6px 10px;border-radius:8px;border:1px solid var(--tix-border);background:var(--tix-surface);color:var(--tix-text);font-size:12.5px;" />
                <button class="tix-btn" type="button" data-action="revise-plan" ${state.planActionSending ? 'disabled' : ''}>修改计划</button>
              </div>
            </div>` : ''}
          ${gateBlockedEvents.length ? `<div class="chat-gate-blockers">${gateBlockedEvents.slice(-3).reverse().map((ev) => renderGateBlockedCard(ev)).join('')}</div>` : ''}
          ${(policyEvents.length || commentedTools.length) ? `
            <details class="inline-trace-card">
              <summary class="inline-trace-sum tix-mono">
                <span>策略判定 ${policyEvents.length} 次 · 审批理由 ${commentedTools.length} 条</span>
                <span class="subagent-meta">点击展开</span>
              </summary>
              <div class="inline-trace-body">
                ${policyEvents.slice(-8).reverse().map((ev) => `
                  <div class="policy-hit-row">
                    ${renderPolicyBadge(ev.data?.decision || 'allow')}
                    <code class="tix-mono">${escapeHtml(ev.data?.rule_id || '')}</code>
                    <span class="subagent-meta" style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(ev.message)}</span>
                  </div>`).join('')}
                ${commentedTools.slice(-5).reverse().map((ev) => `
                  <div class="policy-hit-row">
                    <span class="task-evidence">审批理由：${escapeHtml(String((ev.data?.result || ev.data?.summary || {}).approval_comment || ''))}</span>
                  </div>`).join('')}
              </div>
            </details>` : ''}
          ${state.tasks.length ? `<div class="chat-task-dock">${renderTaskLedgerHtml(state.tasks)}</div>` : ''}
          ${run.error ? `<div class="chat-error-banner">${escapeHtml(run.error)}</div>` : ''}
        </div>
      </div>

      ${state.pendingApprovals.length ? `<div class="sticky-approval-dock">${renderApprovalBannerHtml()}</div>` : ''}
      <footer class="composer-dock">
        <div class="composer-shell">
          <div class="composer-ws-bar">
            <button class="composer-ws-btn" type="button" data-action="open-ws-picker" data-target="chat" title="点击切换或绑定本地工作区目录">
              ${icon('folder', 13)}
              <span class="tix-mono">${escapeHtml(workspaceFolderName(run.workspace_path))}</span>
              <span class="ws-kind-pill">${String(run.workspace_path || '').includes('runs') ? '沙盒' : '本地'}</span>
              <span>·</span>
              <span class="status-tag"><span class="status-dot dot-${escapeHtml(view.dotClass)}"></span><span>${escapeHtml(view.statusLabel)}</span></span>
            </button>
            <button class="composer-ws-link" type="button" data-action="open-inspector-tab" data-tab="files">
              <span>代码工作区 (${state.wsFiles.length})</span>
              ${icon('chevronRight', 13)}
            </button>
          </div>
          <form id="followup-form" class="composer-form">
            ${state.followupAttachments.length ? `
              <div class="chip-row">${state.followupAttachments.map((a) => `
                <span class="file-chip">${escapeHtml(a.name)} (${formatBytes(a.size)}) <button type="button" class="chip-x" data-action="remove-attachment" data-target="chat" data-aid="${escapeHtml(a.id)}">×</button></span>`).join('')}</div>` : ''}
            <textarea id="followup-input" rows="2" placeholder="${active ? '任务运行中，可直接发送实时纠偏指令（Enter 发送，下一轮立即生效）…' : '随心输入，继续追问或下达新要求（Enter 发送，Shift+Enter 换行）…'}">${escapeHtml(state.followupDraft)}</textarea>
            <div class="composer-toolbar">
              <div class="composer-left-tools">
                <button class="icon-btn is-bordered" type="button" data-action="open-directive" aria-label="新建任务" title="新建任务">${icon('plus', 14)}</button>
                <button class="icon-btn is-bordered" type="button" data-action="pick-attachment" data-target="chat" aria-label="添加附件" title="上传代码/文档/截图附件">${icon('paperclip', 14)}</button>
                <div class="perm-switcher">
                  <button class="perm-trigger ${currentPerm.id === 'full_access' ? 'is-full' : ''}" type="button" data-action="toggle-perm-menu" aria-haspopup="menu" aria-expanded="${state.permMenuOpen ? 'true' : 'false'}" title="${escapeHtml(currentPerm.desc)}">
                    ${icon(currentPerm.icon, 13)}
                    <span>${escapeHtml(currentPerm.label)}</span>
                    ${icon('chevronUp', 12)}
                  </button>
                  ${state.permMenuOpen ? `
                    <div class="perm-menu" role="menu" aria-label="工作区权限模式">
                      ${PERMISSION_MODES.map((m) => `
                        <button class="perm-option ${m.id === currentPerm.id ? 'active' : ''}" type="button" role="menuitemradio" aria-checked="${m.id === currentPerm.id ? 'true' : 'false'}" data-action="set-perm-mode" data-mode="${m.id}">
                          <span class="perm-option-icon">${icon(m.icon, 15)}</span>
                          <span class="perm-option-body">
                            <strong>${escapeHtml(m.label)}</strong>
                            <span>${escapeHtml(m.desc)}</span>
                          </span>
                          <span class="perm-option-check">${m.id === currentPerm.id ? icon('check', 14) : ''}</span>
                        </button>`).join('')}
                    </div>` : ''}
                </div>
                <div class="chip-row" style="gap:3px;margin:0;" title="执行节奏档位">
                  ${PACE_MODES.map((pm) => `<button class="file-chip ${state.chatPace === pm.id ? 'active' : ''}" style="${state.chatPace === pm.id ? 'background:var(--tix-accent);color:#fff;border-color:var(--tix-accent);' : ''}" type="button" data-action="set-chat-pace" data-pace="${pm.id}" title="${escapeHtml(pm.desc)}">${escapeHtml(pm.label)}</button>`).join('')}
                </div>
                <button class="file-chip ${state.chatPlanMode ? 'active' : ''}" style="${state.chatPlanMode ? 'background:#1d4ed8;color:#fff;border-color:#1d4ed8;' : ''}" type="button" data-action="toggle-chat-plan" title="追问时先出计划并等我批准后再执行">
                  <span>${state.chatPlanMode ? '✓ Plan' : 'Plan'}</span>
                </button>
              </div>
              <div class="composer-right-tools">
                <span class="model-chip">${escapeHtml(run.model)}</span>
                ${active
                  ? `${state.stoppingRunId === run.id
                      ? `<button class="btn-stop-pill" type="button" data-action="freeze-run" disabled>${icon('octagon', 12)} <span>正在停止…</span></button>`
                      : `<button class="btn-stop-pill" type="button" data-action="freeze-run">${icon('octagon', 12)} <span>停止</span></button>`}
                     <button class="btn-send-circle" type="submit" ${state.followupSending ? 'disabled' : ''} aria-label="发送实时纠偏" title="发送实时纠偏 (Enter)">${icon('send', 15)}</button>`
                  : `<button class="btn-send-circle" type="submit" ${state.followupSending ? 'disabled' : ''} aria-label="发送" title="发送 (Enter)">${icon('send', 15)}</button>`}
              </div>
            </div>
          </form>
        </div>
        <div class="composer-telemetry tix-mono">
          <span>会话累计 ${conversation.length} 条对话 · ${subs.length} 个子代理 · ${toolEvents.length} 次工具调用${view.showTaskCount ? ` · 任务 ${view.doneTasks}/${view.totalTasks}` : ''}</span>
          <span>耗时 ${escapeHtml(formatDurationRun(run))} · ${formatNumber(totalTok)} tok</span>
        </div>
      </footer>`;
  }

  /* ============================================================================
     RENDER: MODALS & ARTIFACT DRAWER
     ============================================================================ */
  function renderOverlays() {
    const root = document.getElementById('modal-root');
    if (!root) return;
    const parts = [];
    if (state.directiveOpen) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-directive"></div>
          <form id="directive-form" class="modal" role="dialog" aria-modal="true" aria-labelledby="dir-title">
            <header class="modal-head">
              <h2 id="dir-title">下达新任务指令</h2>
              <button class="icon-btn" type="button" data-action="close-directive" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="dir-name">任务标题 *</label>
              <input id="dir-name" type="text" required value="${escapeHtml(state.directiveDraft.title)}" placeholder="例如：实现高并发分布式限流网关模块" />
            </div>
            <div class="field">
              <label for="dir-desc">任务目标与验收要求 *</label>
              <textarea id="dir-desc" rows="4" required placeholder="清晰描述要完成的功能模块、技术约束与测试要求…">${escapeHtml(state.directiveDraft.description)}</textarea>
            </div>
            <div class="field">
              <label for="dir-ws">目标工作区路径（可选）</label>
              <input id="dir-ws" type="text" value="${escapeHtml(state.directiveDraft.workspace_path)}" placeholder="留空则新建隔离沙盒目录" />
            </div>
            <div class="field">
              <label>工作区权限</label>
              <div class="perm-radio-group" role="radiogroup" aria-label="工作区权限">
                ${PERMISSION_MODES.map((m) => {
                  const active = (state.directiveDraft.permission_mode || 'workspace_write') === m.id;
                  return `
                    <button class="perm-radio-card ${active ? 'active' : ''}" type="button" role="radio" aria-checked="${active ? 'true' : 'false'}" data-action="select-directive-perm" data-mode="${m.id}">
                      <span class="perm-option-icon">${icon(m.icon, 15)}</span>
                      <span class="perm-option-body">
                        <strong>${escapeHtml(m.label)}</strong>
                        <span>${escapeHtml(m.desc)}</span>
                      </span>
                      <span class="perm-option-check">${active ? icon('check', 14) : ''}</span>
                    </button>`;
                }).join('')}
              </div>
            </div>
            ${state.directiveError ? `<p class="form-error">${escapeHtml(state.directiveError)}</p>` : ''}
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-directive">取消</button>
              <button class="btn-primary" type="submit" ${state.directiveSending ? 'disabled' : ''}>${state.directiveSending ? '启动中…' : '立即启动'}</button>
            </div>
          </form>
        </div>`);
    }
    if (state.searchOpen) {
      const q = state.searchQuery.trim().toLowerCase();
      const matched = state.runs.filter((r) => !q || String(r.title || '').toLowerCase().includes(q) || String(r.id || '').toLowerCase().includes(q));
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-search"></div>
          <div class="modal" role="dialog" aria-modal="true" aria-labelledby="search-title">
            <header class="modal-head">
              <h2 id="search-title">快速切换会话 (${KBD_SEARCH})</h2>
              <button class="icon-btn" type="button" data-action="close-search" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <input id="search-input" type="text" value="${escapeHtml(state.searchQuery)}" placeholder="输入任务标题或 Run ID 搜索…" autofocus />
            </div>
            <div style="max-height:280px;overflow-y:auto;display:flex;flex-direction:column;gap:4px;">
              ${matched.length ? matched.map((r) => `
                <button class="board-item" type="button" data-action="pick-search-run" data-run-id="${escapeHtml(r.id)}">
                  <div style="display:flex;align-items:center;gap:7px;">
                    <span class="status-dot dot-${escapeHtml(r.status)}"></span>
                    <strong>${escapeHtml(r.title)}</strong>
                  </div>
                  <span class="tix-mono">${escapeHtml(r.id)} · ${escapeHtml(STATUS_LABEL[r.status] || r.status)}</span>
                </button>`).join('') : '<p class="subagent-meta">无匹配会话</p>'}
            </div>
          </div>
        </div>`);
    }
    if (state.renameTarget) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-rename"></div>
          <form id="rename-form" class="modal" role="dialog" aria-modal="true" aria-labelledby="ren-title">
            <header class="modal-head">
              <h2 id="ren-title">重命名会话</h2>
              <button class="icon-btn" type="button" data-action="close-rename" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="ren-input">会话标题 *</label>
              <input id="ren-input" type="text" required maxlength="120" value="${escapeHtml(state.renameDraft)}" />
            </div>
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-rename">取消</button>
              <button class="btn-primary" type="submit" ${state.renameSending ? 'disabled' : ''}>${state.renameSending ? '保存中…' : '保存'}</button>
            </div>
          </form>
        </div>`);
    }
    if (state.deleteTarget) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-delete"></div>
          <div class="modal" role="dialog" aria-modal="true" aria-labelledby="del-title">
            <header class="modal-head">
              <h2 id="del-title">确认删除会话</h2>
              <button class="icon-btn" type="button" data-action="close-delete" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <p style="margin:0 0 10px;font-size:13px;color:var(--tix-text-secondary);line-height:1.6;">
              确定要删除会话「<strong>${escapeHtml(state.deleteTarget.title)}</strong>」吗？该操作将永久移除其对话记录、子代理轨迹与隔离沙盒数据，无法恢复。
            </p>
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-delete">取消</button>
              <button class="btn-danger" type="button" data-action="execute-delete-run" ${state.deleteSending ? 'disabled' : ''}>${state.deleteSending ? '删除中…' : '确认删除'}</button>
            </div>
          </div>
        </div>`);
    }
    if (state.reworkOpen) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-rework"></div>
          <form id="rework-form" class="modal" role="dialog" aria-modal="true" aria-labelledby="rw-title">
            <header class="modal-head">
              <h2 id="rw-title">打回重做 · 附加修改指令</h2>
              <button class="icon-btn" type="button" data-action="close-rework" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="rw-note">修改要求 *</label>
              <textarea id="rw-note" rows="3" required placeholder="说明需要补充或修改的具体问题…">${escapeHtml(state.reworkNote)}</textarea>
            </div>
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-rework">取消</button>
              <button class="btn-primary" type="submit" ${state.reworkSending ? 'disabled' : ''}>${state.reworkSending ? '提交中…' : '确认打回'}</button>
            </div>
          </form>
        </div>`);
    }
    if (state.artifact.open) {
      const rec = state.artifact.record;
      const isHtml = rec && String(rec.name || '').toLowerCase().endsWith('.html');
      const isMd = rec && String(rec.name || '').toLowerCase().endsWith('.md');
      let body = '<p class="subagent-meta">正在读取产物…</p>';
      if (state.artifact.error) body = `<p class="form-error">${escapeHtml(state.artifact.error)}</p>`;
      else if (rec) {
        if (isHtml && state.artifact.mode === 'preview') {
          body = `<iframe class="artifact-iframe" sandbox="" srcdoc="${escapeHtml(rec.content || '')}"></iframe>`;
        } else if (isMd && state.artifact.mode === 'rendered') {
          body = renderMarkdown(rec.content || '');
        } else {
          body = `<pre class="code-viewer" style="max-height:none;"><code>${escapeHtml(rec.content || '')}</code></pre>`;
        }
      }
      parts.push(`
        <div class="overlay-layer overlay-artifact-layer">
          <div class="overlay-backdrop" data-action="close-artifact"></div>
          <aside class="artifact-drawer" role="dialog" aria-modal="true" aria-labelledby="art-title" tabindex="-1">
            <header class="artifact-head">
              <div><span class="subagent-meta">EVIDENCE ARTIFACT</span><h2 id="art-title">${rec ? escapeHtml(rec.title || rec.name) : '读取产物'}</h2></div>
              <button class="icon-btn" type="button" data-action="close-artifact" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            ${rec ? `<div class="artifact-toolbar">
              <div class="artifact-meta"><code>${escapeHtml(rec.name)}</code><span>${formatBytes(rec.size)}</span></div>
              <div class="artifact-actions">
                ${(isHtml || isMd) ? `<button class="file-chip" type="button" data-action="artifact-mode" data-mode="${state.artifact.mode === 'source' ? (isHtml ? 'preview' : 'rendered') : 'source'}">${state.artifact.mode === 'source' ? '渲染预览' : '查看源码'}</button>` : ''}
                <button class="file-chip" type="button" data-action="copy-artifact">${icon('copy', 12)} 复制</button>
              </div>
            </div>` : ''}
            <div class="artifact-body">${body}</div>
          </aside>
        </div>`);
    }
    if (state.xray.open) {
      const d = state.xray.data;
      const curStep = d?.step || state.xray.step || 1;
      const totSteps = d?.total_steps || state.xray.totalSteps || 1;
      const turnIndex = Number(d?.turn_index) || 1;
      const stepInTurn = Number(d?.step_in_turn ?? d?.turn) || curStep;
      const ctxLimit = d?.context_window_tokens
        ? ` · 窗口 ${formatNumber(d.context_window_tokens)} tok · 阈值 ${formatNumber(d.context_threshold_tokens || 0)} tok`
        : '';
      const prevPct = d?.prev_hit_rate != null ? `${(d.prev_hit_rate * 100).toFixed(1)}%` : null;
      const curPct = d ? `${((d.cache_hit_rate || 0) * 100).toFixed(1)}%` : '--';
      const msgs = d?.messages || [];
      const sysMsgs = d?.system_messages || [];
      const toolsList = d?.tools || [];
      const q = (state.xray.query || '').trim().toLowerCase();
      const filteredMsgs = msgs.filter((m) => {
        if (state.xray.onlyChanged && m.reused) return false;
        if (q && !String(m.content || m.preview || '').toLowerCase().includes(q) && !String(m.role || '').toLowerCase().includes(q)) return false;
        return true;
      });
      const roleMap = { system: '系统', user: '用户', assistant: '助手', tool: '工具' };

      let xrayBody = '<p class="subagent-meta">正在加载上下文快照…</p>';
      if (state.xray.error) {
        xrayBody = `<p class="form-error">${escapeHtml(state.xray.error)}</p>`;
      } else if (d) {
        let tabHtml = '';
        if (state.xray.tab === 'messages') {
          tabHtml = `
            <div class="xray-filter-row">
              <label class="xray-check"><input id="xray-only-changed" type="checkbox" ${state.xray.onlyChanged ? 'checked' : ''} /> <span>仅看本步变化</span></label>
              <input id="xray-search" class="xray-search" type="text" value="${escapeHtml(state.xray.query)}" placeholder="搜索消息关键字…" />
            </div>
            <div style="display:flex;flex-direction:column;gap:7px;">
              ${filteredMsgs.length ? filteredMsgs.map((m) => {
                const isExp = Boolean(state.xray.expanded[m.index]);
                return `
                  <div class="xray-msg-card">
                    <div class="xray-msg-head">
                      <div class="xray-msg-tags">
                        <span class="tix-mono" style="font-size:11px;font-weight:600;">#${m.index} ${escapeHtml(roleMap[m.role] || m.role)}</span>
                        <span class="xray-pill ${m.reused ? '' : 'is-new'}">${m.reused ? '前缀复用' : '本步新增'}</span>
                      </div>
                      <div style="display:flex;align-items:center;gap:8px;">
                        <span class="tix-mono" style="font-size:10.5px;color:var(--tix-text-tertiary);">${formatBytes(m.size_bytes)}</span>
                        <button class="file-chip" type="button" data-action="xray-toggle-msg" data-idx="${m.index}">${isExp ? '收起' : '展开'}</button>
                      </div>
                    </div>
                    ${isExp ? `<pre class="xray-msg-full">${escapeHtml(m.content || '')}</pre>` : `<div class="xray-msg-preview">${escapeHtml(m.preview || '')}</div>`}
                  </div>`;
              }).join('') : '<p class="subagent-meta">当前筛选条件下无消息。</p>'}
            </div>`;
        } else if (state.xray.tab === 'system') {
          tabHtml = sysMsgs.length ? sysMsgs.map((m) => `
            <div class="xray-msg-card">
              <div class="xray-msg-head">
                <span class="tix-mono" style="font-size:11px;font-weight:600;">#${m.index} 系统提示词</span>
                <span class="tix-mono" style="font-size:10.5px;color:var(--tix-text-tertiary);">${formatBytes(m.size_bytes)}</span>
              </div>
              <pre class="xray-msg-full">${escapeHtml(m.content || '')}</pre>
            </div>`).join('') : '<p class="subagent-meta">该历史快照暂无独立系统提示词记录。</p>';
        } else {
          tabHtml = toolsList.length ? toolsList.map((tl, idx) => `
            <div class="xray-msg-card">
              <div class="xray-msg-head">
                <span class="tix-mono" style="font-size:11.5px;font-weight:600;">#${idx + 1} ${escapeHtml(tl.name)}</span>
              </div>
              <div style="font-size:12px;color:var(--tix-text-secondary);">${escapeHtml(tl.description)}</div>
            </div>`).join('') : '<p class="subagent-meta">该步调用未挂载工具声明。</p>';
        }

        xrayBody = `
          <div style="display:flex;flex-direction:column;gap:12px;">
            <div class="xray-banner">
              <div>
                <div class="xray-banner-title"><span class="status-dot dot-${d.attribution?.kind === 'cache_break' ? 'failed' : 'running'}"></span><span>${escapeHtml(d.attribution?.title || '本步缓存归因')}</span></div>
                <p class="xray-banner-detail">${escapeHtml(d.attribution?.detail || '')}</p>
              </div>
              <span class="xray-pill tix-mono">${prevPct ? `${prevPct} → ${curPct}` : curPct}</span>
            </div>

            <div class="xray-diff-grid">
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">系统提示词</span>
                <strong>${d.system_changed ? '已变化' : '未变化'}</strong>
              </div>
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">工具声明</span>
                <strong>${d.tools_changed ? '已变化' : '未变化'}</strong>
              </div>
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">前缀完全复用</span>
                <strong class="tix-mono">${d.prefix_reused_count || 0} / ${msgs.length} 条</strong>
              </div>
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">本步估算增量</span>
                <strong class="tix-mono">${d.delta_messages >= 0 ? `+${d.delta_messages}` : d.delta_messages} 条 · ${d.delta_tokens >= 0 ? `+${formatNumber(d.delta_tokens)}` : formatNumber(d.delta_tokens)} tok</strong>
              </div>
            </div>

            <div class="mode-seg" role="tablist" style="align-self:flex-start;">
              <button class="mode-seg-btn ${state.xray.tab === 'messages' ? 'active' : ''}" type="button" data-action="xray-tab" data-tab="messages">对话消息 (${msgs.length})</button>
              <button class="mode-seg-btn ${state.xray.tab === 'system' ? 'active' : ''}" type="button" data-action="xray-tab" data-tab="system">系统提示词 (${sysMsgs.length})</button>
              <button class="mode-seg-btn ${state.xray.tab === 'tools' ? 'active' : ''}" type="button" data-action="xray-tab" data-tab="tools">工具目录 (${toolsList.length})</button>
            </div>

            ${tabHtml}
          </div>`;
      }

      parts.push(`
        <div class="overlay-layer overlay-artifact-layer">
          <div class="overlay-backdrop" data-action="close-xray"></div>
          <aside class="artifact-drawer xray-drawer" role="dialog" aria-modal="true" aria-labelledby="xray-title" tabindex="-1">
            <header class="artifact-head">
              <div>
                <div style="display:flex;align-items:center;gap:8px;">
                  <h2 id="xray-title" style="margin:0;">模型上下文透视</h2>
                  <span class="xray-pill tix-mono">Turn ${turnIndex} · Step ${stepInTurn} · 快照 #${curStep}</span>
                </div>
                <div class="xray-head-meta">${d ? `${escapeHtml(d.agent_label || d.agent_id)} · ${escapeHtml(d.model)} · 输入 ${formatNumber(d.prompt_tokens)} tok${ctxLimit} · 上限输出 ${formatNumber(d.max_output_tokens)} tok · ${formatBytes(d.total_bytes)}` : '加载中…'}</div>
              </div>
              <div style="display:flex;align-items:center;gap:6px;">
                <button class="file-chip" type="button" data-action="xray-step" data-step="${curStep - 1}" ${curStep <= 1 ? 'disabled' : ''}>上一步</button>
                <button class="file-chip" type="button" data-action="xray-step" data-step="${curStep + 1}" ${curStep >= totSteps ? 'disabled' : ''}>下一步</button>
                <button class="file-chip" type="button" data-action="copy-xray" ${d ? '' : 'disabled'}>${icon('copy', 12)} 复制快照</button>
                <button class="icon-btn" type="button" data-action="close-xray" aria-label="关闭">${icon('x', 16)}</button>
              </div>
            </header>
            <div class="artifact-body">${xrayBody}</div>
          </aside>
        </div>`);
    }
    if (state.wsPicker.open) {
      const bd = state.wsPicker.browseData;
      const roots = bd?.roots || [];
      const recent = bd?.recent || [];
      const dirs = bd?.dirs || [];
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-ws-picker"></div>
          <div class="modal" role="dialog" aria-modal="true" aria-labelledby="ws-picker-title" style="max-width:560px;">
            <header class="modal-head">
              <h2 id="ws-picker-title">绑定 / 切换工作区目录</h2>
              <button class="icon-btn" type="button" data-action="close-ws-picker" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="ws-picker-input">目标工作区路径（若目录不存在将自动创建）</label>
              <div style="display:flex;gap:6px;">
                <input id="ws-picker-input" class="tix-mono" style="flex:1;font-size:12px;" type="text" value="${escapeHtml(state.wsPicker.pathInput)}" placeholder="例如：D:\\测试工作\\ego_lite_test" />
                <button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(state.wsPicker.pathInput)}">定位</button>
              </div>
            </div>
            <div class="ws-chip-row">
              ${roots.map((r) => `<button class="file-chip tix-mono" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(r)}">${escapeHtml(r)}</button>`).join('')}
              ${bd?.home ? `<button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(bd.home)}">用户目录</button>` : ''}
              ${bd?.cwd ? `<button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(bd.cwd)}">当前项目</button>` : ''}
            </div>
            ${recent.length ? `
              <div class="field" style="gap:4px;">
                <label>最近使用</label>
                <div class="ws-chip-row">
                  ${recent.map((p) => `<button class="file-chip tix-mono" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(p)}" title="${escapeHtml(p)}">${escapeHtml(workspaceFolderName(p))}</button>`).join('')}
                </div>
              </div>` : ''}
            <div class="ws-browser-box">
              <div class="ws-browser-head">
                <span class="tix-mono" style="font-size:11px;color:var(--tix-text-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(bd?.path || '请选择磁盘或目录')}</span>
                ${bd?.parent ? `<button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(bd.parent)}">上一级</button>` : ''}
              </div>
              <div class="ws-browser-list">
                ${state.wsPicker.loading ? '<p class="subagent-meta" style="padding:8px;">正在读取目录…</p>' : (
                  dirs.length
                    ? dirs.map((d) => `<button class="ws-browser-item" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(d.path)}">${icon('folder', 13)}<span>${escapeHtml(d.name)}</span></button>`).join('')
                    : `<p class="subagent-meta" style="padding:8px;">${bd?.path && !bd?.exists ? '该目录尚未创建，确认绑定时将自动新建。' : '当前目录下无子文件夹'}</p>`
                )}
              </div>
            </div>
            ${state.wsPicker.error ? `<p class="form-error">${escapeHtml(state.wsPicker.error)}</p>` : ''}
            <div class="modal-actions" style="justify-content:space-between;">
              <button class="btn-ghost" type="button" data-action="ws-picker-sandbox" ${state.wsPicker.sending ? 'disabled' : ''}>恢复隔离沙盒</button>
              <div style="display:flex;gap:8px;">
                <button class="btn-ghost" type="button" data-action="close-ws-picker">取消</button>
                <button class="btn-primary" type="button" data-action="ws-picker-confirm" ${state.wsPicker.sending ? 'disabled' : ''}>${state.wsPicker.sending ? '保存中…' : '确认绑定'}</button>
              </div>
            </div>
          </div>
        </div>`);
    }
    root.innerHTML = parts.join('');
  }

  function render() {
    const app = document.getElementById('app');
    if (!app) return;
    if (state.authRequired) {
      app.innerHTML = `<div class="boot-screen"><form id="auth-form" class="modal"><h2>访问令牌验证</h2><div class="field"><input id="auth-token-input" type="password" placeholder="输入 MULTIJ_ACCESS_TOKEN" /></div><p class="form-error">${escapeHtml(state.authError || '')}</p><button class="btn-primary" type="submit">登录</button></form></div>`;
      return;
    }
    if (!state.meta) {
      app.innerHTML = `<div class="boot-screen"><p class="boot-title">${escapeHtml(state.metaError || '正在连接 Multi-JAgent…')}</p></div>`;
      return;
    }

    const activeEl = document.activeElement;
    const activeId = activeEl && app.contains(activeEl) ? activeEl.id : null;
    const selStart = activeId && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;
    const selEnd = activeId && typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null;

    const currentRunId = state.currentRun ? state.currentRun.id : null;
    const sameRun = state.lastRenderedRunId === currentRunId;
    const scrollSelectors = ['.canvas-scroll', '.sider-scroll', '.inspector-body', '.ws-file-list', '.code-viewer'];
    const savedScrolls = {};
    if (sameRun) {
      for (const sel of scrollSelectors) {
        const el = app.querySelector(sel);
        if (el) savedScrolls[sel] = el.scrollTop;
      }
    }

    let centerHtml = '';
    if (state.navView === 'home') centerHtml = renderHomeView();
    else if (state.navView === 'agents') centerHtml = renderAgentsView(state, state.currentRun);
    else if (state.navView === 'billing') centerHtml = renderBillingView(state);
    else if (state.navView === 'evals') centerHtml = renderEvalsView(state);
    else if (state.navView === 'memory') centerHtml = renderMemoryView(state);
    else if (state.navView === 'rules') centerHtml = renderRulesView(state);
    else if (state.navView === 'mcp') centerHtml = renderMcpView(state);
    else if (state.navView === 'settings') centerHtml = renderSettingsView(state);
    else if (state.navView === 'users') centerHtml = typeof renderUsersView === 'function' ? renderUsersView(state) : '<div class="tix-card" style="padding:18px;">用户模块未加载</div>';
    else centerHtml = renderChatView(state.currentRun);

    app.innerHTML = `
      <input id="att-file-input" type="file" multiple style="display:none;" />
      <div class="tix-shell">
        ${renderSidebar(state.currentRun)}
        <div class="tix-workspace">
          ${renderTopHeader(state.currentRun)}
          <div class="tix-split">
            <main id="main-content" class="tix-center">${centerHtml}</main>
            ${state.navView === 'chat' ? renderInspector(state.currentRun, state) : ''}
          </div>
        </div>
      </div>`;

    state.lastRenderedRunId = currentRunId;
    if (sameRun) {
      for (const [sel, top] of Object.entries(savedScrolls)) {
        const el = app.querySelector(sel);
        if (el) el.scrollTop = top;
      }
    }
    if (state.scrollChatToBottom) {
      state.scrollChatToBottom = false;
      const cs = app.querySelector('.canvas-scroll');
      if (cs) cs.scrollTop = cs.scrollHeight;
    }

    if (activeId) {
      const restored = document.getElementById(activeId);
      if (restored) {
        restored.focus();
        if (selStart !== null && selEnd !== null && typeof restored.setSelectionRange === 'function') {
          try { restored.setSelectionRange(selStart, selEnd); } catch (e) { /* ignore */ }
        }
      }
    }
  }

  function showToast(msg) {
    const region = document.getElementById('toast-region');
    if (!region) return;
    region.innerHTML = `<div class="toast">${escapeHtml(msg)}</div>`;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { region.innerHTML = ''; }, 3000);
  }

  // --- SSE 断线自动重连（指数退避）----------------------------------------
  // 退避基数：1s → 2s → 4s → 8s → 上限 15s；连接成功（onopen）后重置回 1s。
  const STREAM_RETRY_BASE = 1000;
  const STREAM_RETRY_MAX = 15000;
  // 后端终态：这些状态不会再产出新事件，断线后不应再重连。
  const STREAM_TERMINAL_STATUSES = ['completed', 'failed', 'interrupted', 'cancelled'];
  // 页面卸载后停止重连（避免关闭标签页后仍留着"幽灵流"定时器）。
  let pageUnloaded = false;

  function streamRunIsTerminal(run) {
    if (!run) return true;
    return STREAM_TERMINAL_STATUSES.indexOf(run.status) !== -1;
  }

  function clearStreamReconnect() {
    if (state.streamReconnectTimer) {
      clearTimeout(state.streamReconnectTimer);
      state.streamReconnectTimer = null;
    }
    state.streamReconnectRunId = null;
  }

  function scheduleStreamReconnect(runId) {
    if (pageUnloaded) return;
    if (state.streamReconnectTimer) return;
    // 只对"仍是当前会话 + 仍非终态"的 run 重连，其余情况直接放弃。
    if (state.selectedRunId !== runId) return;
    const run = state.currentRun;
    if (!run || run.id !== runId || streamRunIsTerminal(run)) return;
    const delay = Math.min(state.streamRetryDelay || STREAM_RETRY_BASE, STREAM_RETRY_MAX);
    state.streamRetryDelay = Math.min(delay * 2, STREAM_RETRY_MAX);
    state.streamReconnectRunId = runId;
    state.streamReconnectTimer = setTimeout(() => {
      state.streamReconnectTimer = null;
      state.streamReconnectRunId = null;
      if (pageUnloaded) return;
      if (state.selectedRunId !== runId) return;
      const cur = state.currentRun;
      if (!cur || cur.id !== runId || streamRunIsTerminal(cur)) return;
      attachStream(runId);
    }, delay);
  }

  function closeStream() {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    state.streamRunId = null;
    // 语义补充（不改变既有调用方的预期）：关闭连接时一并取消 pending 的重连定时器，
    // 这样切换 run / 视图卸载 / run 终态 / 删除会话都不再留下"幽灵流"。
    clearStreamReconnect();
  }

  function emptyLiveStream() {
    return { active: false, agentLabel: '', reasoning: '', content: '', shellLines: [] };
  }

  // Every session owns its composer, stream and inspector data. ``state`` only
  // holds the values for the *selected* run, so a switch must stash the old
  // composer and drop every other run-scoped transient value.
  function stashFollowupComposer() {
    const rid = state.currentRun && state.currentRun.id;
    if (!rid) return;
    state.followupDrafts[rid] = state.followupDraft;
    state.followupAttachmentsByRun[rid] = state.followupAttachments;
  }

  function loadFollowupComposer(runId) {
    state.followupDraft = runId ? (state.followupDrafts[runId] || '') : '';
    state.followupAttachments = runId ? (state.followupAttachmentsByRun[runId] || []) : [];
  }

  function resetRunScopedUi() {
    state.wsFiles = [];
    state.checkpoints = [];
    state.pendingApprovals = [];
    state.tasks = [];
    state.tasksLoadedForRun = null;
    state.gitInfo = null;
    state.gitDiffOpen = false;
    state.expandedDiffs = {};
    state.filesLoadedForRun = null;
    state.gitLoadedForRun = null;
    state.liveStream = emptyLiveStream();
    state.followupSending = false;
    state.selectedFilePath = null;
    state.selectedFileContent = null;
    state.selectedFileLoading = false;
    state.xray = { ...state.xray, open: false, loading: false, data: null, error: null, expanded: {} };
    state.artifact = { ...state.artifact, open: false, loading: false, record: null, error: null };
    state.reworkOpen = false;
    state.reworkNote = '';
    state.reworkSending = false;
    state.lastRenderSig = '';
  }

  function renderLiveStreamHtml() {
    const ls = state.liveStream;
    if (!ls || (!ls.content && !ls.reasoning && (!ls.shellLines || !ls.shellLines.length))) return '';
    return `
      <div class="live-stream-card">
        <div class="live-stream-head">
          <span class="tix-mono" style="font-size:11px;font-weight:600;">${escapeHtml(ls.agentLabel || 'Agent')} · 实时输出流</span>
        </div>
        ${ls.reasoning ? `<details class="live-reasoning"><summary>思考过程</summary><pre class="live-pre">${escapeHtml(ls.reasoning.slice(-2400))}</pre></details>` : ''}
        ${ls.content ? `<div class="live-content">${renderMarkdown(ls.content)}</div>` : ''}
        ${ls.shellLines && ls.shellLines.length ? `<pre class="live-shell-pre">${escapeHtml(ls.shellLines.slice(-12).join(''))}</pre>` : ''}
      </div>`;
  }

  function renderApprovalBannerHtml() {
    return state.pendingApprovals.map((apr) => `
      <div class="approval-banner" role="alert">
        <div class="approval-head">
          ${icon('shieldAlert', 15)}
          <strong>高危操作等待审批 · ${escapeHtml(apr.reason)}</strong>
          ${renderPolicyBadge(apr.decision || 'ask', apr.rule_id || '')}
          <span class="subagent-meta">${escapeHtml(apr.agent_label || apr.agent_id)} · ${escapeHtml(apr.tool)}</span>
        </div>
        <pre class="approval-preview">${escapeHtml(apr.preview || '')}</pre>
        <textarea class="approval-comment" rows="1" maxlength="500"
          data-comment-for="${escapeHtml(apr.approval_id)}"
          placeholder="可选：填写审批意见（会回传给 Agent）"></textarea>
        <div class="approval-actions">
          <button class="btn-primary" type="button" data-action="resolve-approval" data-aid="${escapeHtml(apr.approval_id)}" data-decision="allow_once">允许一次</button>
          <button class="btn-ghost" type="button" data-action="resolve-approval" data-aid="${escapeHtml(apr.approval_id)}" data-decision="allow_session">本会话同类放行</button>
          <button class="btn-danger" type="button" data-action="resolve-approval" data-aid="${escapeHtml(apr.approval_id)}" data-decision="deny">拒绝</button>
        </div>
      </div>`).join('');
  }

  function notifyDesktop(title, body) {
    if (!state.desktopNotify || typeof Notification === 'undefined') return;
    if (Notification.permission === 'granted' && document.hidden) {
      try { new Notification(title, { body }); } catch (e) { /* ignore */ }
    }
  }

  function attachStream(runId) {
    if (typeof EventSource === 'undefined') return;
    if (state.streamRunId === runId && state.eventSource) return;
    closeStream();
    // 游标归属校验：换了 run 就重置游标与退避，避免用上一个会话的事件序号拉流
    if (state.streamCursorRunId !== runId) {
      state.streamCursorRunId = runId;
      state.streamLastEventId = 0;
      state.streamRetryDelay = STREAM_RETRY_BASE;
    }
    // 重连时用 SSE 已收到的 lastEventId 作为 after= 游标，不回退到 0（否则重复回放全量事件）
    const after = state.streamLastEventId || (state.currentRun?.events?.slice(-1)[0]?.id) || 0;
    const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events/stream?after=${after}`);
    state.eventSource = es;
    state.streamRunId = runId;
    es.onopen = () => {
      if (state.streamRunId !== runId) return;
      // 握手成功：退避重置回 1s（长任务里网络抖动后不会一直卡在 15s）
      state.streamRetryDelay = STREAM_RETRY_BASE;
    };
    es.addEventListener('live_delta', (evt) => {
      if (state.selectedRunId !== runId) return;
      try {
        const d = JSON.parse(evt.data);
        if (d.type === 'llm_delta') {
          state.liveStream.active = true;
          state.liveStream.agentLabel = d.agent_label || d.agent_id || 'Agent';
          if (d.kind === 'reasoning') state.liveStream.reasoning += (d.text || '');
          else if (d.kind === 'content') state.liveStream.content += (d.text || '');
        } else if (d.type === 'shell_delta') {
          state.liveStream.active = true;
          state.liveStream.agentLabel = d.agent_label || d.agent_id || 'Shell';
          state.liveStream.shellLines.push(d.text || '');
          if (state.liveStream.shellLines.length > 30) state.liveStream.shellLines.shift();
        } else if (d.type === 'llm_turn_done') {
          state.liveStream = emptyLiveStream();
        }
        const slot = document.getElementById('live-stream-slot');
        if (slot) slot.innerHTML = renderLiveStreamHtml();
      } catch (e) { /* ignore malformed delta */ }
    });
    es.onmessage = (evt) => {
      if (state.selectedRunId !== runId) return;
      // 服务端为每条事件写了 `id:`，EventSource 会把它放在 evt.lastEventId 上；
      // 记下来作为断线重连的 after= 游标。
      const seq = Number(evt && evt.lastEventId);
      if (!Number.isNaN(seq) && seq > state.streamLastEventId) state.streamLastEventId = seq;
      try {
        const ev = JSON.parse(evt.data);
        if (ev.type === 'approval_required' || ev.type === 'approval_resolved') {
          if (ev.type === 'approval_required') notifyDesktop('Multi-JAgent · 等待高危操作审批', ev.message || '');
          api(`/api/runs/${encodeURIComponent(runId)}/approvals`).then((list) => {
            if (state.selectedRunId !== runId) return;
            state.pendingApprovals = Array.isArray(list) ? list : [];
            render();
          }).catch(() => {});
        } else if (ev.type === 'run_completed' || ev.type === 'circuit_breaker') {
          notifyDesktop('Multi-JAgent · 任务状态更新', ev.message || '');
        }
      } catch (e) { /* ignore */ }
      clearTimeout(state.refreshTimer);
      state.refreshTimer = setTimeout(() => {
        if (state.selectedRunId === runId) selectRun(runId, { silent: true });
      }, 220);
    };
    es.addEventListener('done', () => {
      if (state.streamRunId !== runId) return;
      state.liveStream = emptyLiveStream();
      closeStream();
      if (state.selectedRunId === runId) selectRun(runId, { silent: true });
    });
    es.addEventListener('stream_end', () => {
      if (state.streamRunId !== runId) return;
      state.liveStream = emptyLiveStream();
      closeStream();
      if (state.selectedRunId === runId) selectRun(runId, { silent: true });
    });
    es.onerror = () => {
      if (state.streamRunId !== runId) return;
      closeStream();
      // 网络抖动 / 后端重启：指数退避自动重连（1000 → 2000 → 4000 → 8000 → 上限 15000ms），
      // 重连 URL 带上 after=<lastEventId>，不丢事件。终态 run 与页面卸载后不重连。
      scheduleStreamReconnect(runId);
    };
  }

  async function loadBillingData() {
    state.analytics.loading = true;
    render();
    try {
      const usage = await api('/api/analytics/usage').catch(() => null);
      state.analytics = { ...state.analytics, loading: false, usage };
    } catch (err) {
      state.analytics.loading = false;
    }
    render();
  }

  async function loadEvalsData() {
    state.analytics.loading = true;
    render();
    try {
      const [evals, evalCases] = await Promise.all([
        api('/api/evals').catch(() => []),
        api('/api/evals/cases').catch(() => []),
      ]);
      state.analytics = {
        ...state.analytics,
        loading: false,
        evals: Array.isArray(evals) ? evals : [],
        evalCases: Array.isArray(evalCases) ? evalCases : [],
      };
    } catch (err) {
      state.analytics.loading = false;
    }
    render();
  }

  async function loadWorkspaceSection(nav) {
    const prov = state.meta?.provider || {};
    state.extModal = {
      ...state.extModal,
      loading: true,
      settingsDraft: {
        planner_model: prov.planner_model || '',
        fast_model: prov.fast_model || '',
        max_cost_usd: prov.max_cost_usd ?? 0,
        require_approval: Boolean(prov.require_approval),
        allow_shell: Boolean(prov.allow_shell),
        sandbox_mode: prov.sandbox_mode || 'process',
      },
    };
    render();
    try {
      const projects = await api('/api/projects').catch(() => state.projects);
      if (Array.isArray(projects) && projects.length) {
        state.projects = projects;
        if (!state.activeProjectPath) {
          const runWs = String(state.currentRun?.workspace_path || '').trim();
          const matched = projects.find((p) => p.path === runWs);
          state.activeProjectPath = matched ? matched.path : projects[0].path;
        }
      }
      const projPath = resolveActiveProjectPath(state);
      if (nav === 'memory') {
        const memories = await api('/api/memories').catch(() => []);
        state.extModal = { ...state.extModal, loading: false, memories };
      } else if (nav === 'mcp') {
        const mcpServers = await api(`/api/mcp/servers${projPath ? `?workspace_path=${encodeURIComponent(projPath)}` : ''}`).catch(() => []);
        state.extModal = { ...state.extModal, loading: false, mcpServers };
      } else if (nav === 'rules') {
        const rules = await api(`/api/projects/rules${projPath ? `?workspace_path=${encodeURIComponent(projPath)}` : ''}`).catch(() => null);
        state.rulesDraft = rules?.primary_content || '';
        state.extModal = { ...state.extModal, loading: false, rules };
      } else if (nav === 'settings') {
        const usage = await api('/api/analytics/usage').catch(() => null);
        if (usage) state.analytics.usage = usage;
        state.extModal = { ...state.extModal, loading: false };
      } else {
        state.extModal = { ...state.extModal, loading: false };
      }
    } catch (err) {
      state.extModal = { ...state.extModal, loading: false };
    }
    render();
  }

  async function openContextXray(step) {
    if (!state.currentRun) return;
    const llmEvents = (state.currentRun.events || []).filter((e) => e.type === 'llm_call');
    const stepEvents = llmEvents.filter((e) => Number(e.data?.step) > 0);
    const total = stepEvents.length ? Number(stepEvents[stepEvents.length - 1].data.step) : llmEvents.length;
    const targetStep = step || (stepEvents.length ? Number(stepEvents[stepEvents.length - 1].data.step) : (total || 1));
    state.xray = { ...state.xray, open: true, loading: true, step: targetStep, totalSteps: total, error: null, expanded: {} };
    renderOverlays();
    try {
      const data = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/context-snapshots/${targetStep}`);
      state.xray = { ...state.xray, open: true, loading: false, step: data.step, totalSteps: data.total_steps || total, data, error: null };
    } catch (err) {
      state.xray = { ...state.xray, open: true, loading: false, data: null, error: err.message };
    }
    renderOverlays();
  }

  async function browseWorkspaceDir(dirPath) {
    state.wsPicker = { ...state.wsPicker, loading: true, error: null };
    if (typeof dirPath === 'string' && dirPath.trim()) {
      state.wsPicker.pathInput = dirPath.trim();
    }
    renderOverlays();
    try {
      const q = dirPath ? `?path=${encodeURIComponent(dirPath)}` : '';
      const data = await api(`/api/workspace/browse${q}`);
      state.wsPicker = { ...state.wsPicker, loading: false, browseData: data, pathInput: data.path || state.wsPicker.pathInput };
    } catch (err) {
      state.wsPicker = { ...state.wsPicker, loading: false, error: err.message };
    }
    renderOverlays();
  }

  async function openWorkspacePicker(target) {
    const initialPath = target === 'home' ? state.homeWorkspace : (state.currentRun?.workspace_path || '');
    state.wsPicker = { open: true, target, loading: true, sending: false, pathInput: initialPath, browseData: null, error: null };
    renderOverlays();
    await browseWorkspaceDir(initialPath);
  }

  async function loadWsFile(runId, filePath) {
    state.selectedFilePath = filePath;
    state.selectedFileLoading = true;
    render();
    try {
      const res = await api(`/api/runs/${encodeURIComponent(runId)}/files/content?path=${encodeURIComponent(filePath)}`);
      state.selectedFileContent = res.content ?? '';
    } catch (err) {
      state.selectedFileContent = `// 读取失败: ${err.message}`;
    } finally {
      state.selectedFileLoading = false;
      render();
    }
  }

  function runSignature(run, files, runs) {
    const rSig = run
      ? `${run.id}|${run.status}|${run.updated_at}|${(run.events || []).length}|${(run.subagents || []).length}|${(run.final_response || '').length}|${run.permission_mode}|${run.title}|${(files || []).length}`
      : 'none';
    const listSig = (runs || []).map((r) => `${r.id}:${r.status}:${r.title}:${r.completed_subagents}`).join(',');
    return `${rSig}__${listSig}`;
  }

  function cacheRunEntry(runId, patch) {
    if (!runId) return;
    const prev = state.runCache.get(runId) || {};
    state.runCache.delete(runId);
    state.runCache.set(runId, { ...prev, ...patch, ts: Date.now() });
    if (state.runCache.size > 30) {
      const oldest = state.runCache.keys().next().value;
      if (oldest) state.runCache.delete(oldest);
    }
  }

  async function ensureInspectorFilesLoaded(runId) {
    if (!runId || state.selectedRunId !== runId) return;
    const needFiles = state.filesLoadedForRun !== runId;
    const needGit = state.gitLoadedForRun !== runId;
    if (!needFiles && !needGit) {
      if (state.wsFiles.length && (!state.selectedFilePath || !state.wsFiles.some((f) => f.path === state.selectedFilePath))) {
        await loadWsFile(runId, state.wsFiles[0].path);
      }
      return;
    }
    try {
      const [files, checkpoints, gitInfo] = await Promise.all([
        needFiles ? api(`/api/runs/${encodeURIComponent(runId)}/files`).catch(() => []) : Promise.resolve(state.wsFiles),
        needFiles ? api(`/api/runs/${encodeURIComponent(runId)}/checkpoints`).catch(() => []) : Promise.resolve(state.checkpoints),
        needGit ? api(`/api/runs/${encodeURIComponent(runId)}/git`).catch(() => null) : Promise.resolve(state.gitInfo),
      ]);
      if (state.selectedRunId !== runId) return;
      state.wsFiles = files || [];
      state.checkpoints = checkpoints || [];
      state.gitInfo = gitInfo;
      state.filesLoadedForRun = runId;
      state.gitLoadedForRun = runId;
      cacheRunEntry(runId, { files: state.wsFiles, checkpoints: state.checkpoints, gitInfo: state.gitInfo });
      if (state.wsFiles.length && (!state.selectedFilePath || !state.wsFiles.some((f) => f.path === state.selectedFilePath))) {
        await loadWsFile(runId, state.wsFiles[0].path);
      } else {
        render();
      }
    } catch (err) { /* ignore */ }
  }

  async function selectRun(runId, { silent = false } = {}) {
    const previousRunId = state.currentRun ? state.currentRun.id : state.selectedRunId;
    if (previousRunId !== runId) {
      stashFollowupComposer();
      loadFollowupComposer(runId);
      resetRunScopedUi();
    }
    state.selectedRunId = runId;
    if (state.streamRunId && state.streamRunId !== runId) {
      closeStream();
      clearTimeout(state.refreshTimer);
    }
    let signal = null;
    if (!silent) {
      if (state.selectAbort) {
        try { state.selectAbort.abort(); } catch (e) { /* ignore */ }
      }
      state.selectAbort = typeof AbortController !== 'undefined' ? new AbortController() : null;
      signal = state.selectAbort ? state.selectAbort.signal : null;
      const targetHash = `#/runs/${encodeURIComponent(runId)}`;
      if (window.location.hash !== targetHash) window.location.hash = targetHash;

      const cached = state.runCache.get(runId);
      if (cached && cached.run) {
        state.currentRun = cached.run;
        state.wsFiles = cached.files || [];
        state.checkpoints = cached.checkpoints || [];
        state.pendingApprovals = cached.approvals || [];
        state.tasks = cached.tasks || [];
        state.tasksLoadedForRun = cached.tasks ? runId : null;
        state.gitInfo = cached.gitInfo || null;
        state.filesLoadedForRun = cached.files ? runId : null;
        state.gitLoadedForRun = cached.gitInfo ? runId : null;
        state.lastRenderSig = '';
        render();
      } else {
        const stub = (state.runs || []).find((r) => r.id === runId);
        if (stub) {
          state.currentRun = { ...stub, events: [], subagents: [], artifacts: [], _loading: true };
          state.wsFiles = [];
          state.checkpoints = [];
          state.pendingApprovals = [];
          state.gitInfo = null;
          state.filesLoadedForRun = null;
          state.gitLoadedForRun = null;
          state.lastRenderSig = '';
          render();
        }
      }
    }

    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}`, signal ? { signal } : {});
      if (state.selectedRunId !== runId) return;
      if (!isActive(run) && state.stoppingRunId === runId) state.stoppingRunId = null;

      state.currentRun = run;
      cacheRunEntry(runId, { run });

      const sigBase = runSignature(run, state.wsFiles, state.runs);
      if (!silent) {
        state.lastRenderSig = sigBase;
        render();
      } else {
        const sel = window.getSelection ? window.getSelection() : null;
        const hasSelection = Boolean(sel && !sel.isCollapsed && String(sel.toString()).trim());
        if (sigBase !== state.lastRenderSig && !hasSelection) {
          state.lastRenderSig = sigBase;
          render();
        }
      }

      if (isActive(run)) attachStream(runId);
      else closeStream();

      // Fetch secondary data in background without blocking chat render
      const needGit = state.inspectorOpen && state.inspectorTab === 'files';
      const sidebarRow = (state.runs || []).find((r) => r.id === runId);
      const needRunsRefresh = silent || !sidebarRow || sidebarRow.status !== run.status;
      Promise.all([
        api(`/api/runs/${encodeURIComponent(runId)}/files`, signal ? { signal } : {}).catch(() => null),
        api(`/api/runs/${encodeURIComponent(runId)}/tasks`, signal ? { signal } : {}).catch(() => null),
        api(`/api/runs/${encodeURIComponent(runId)}/checkpoints`, signal ? { signal } : {}).catch(() => null),
        isActive(run) ? api(`/api/runs/${encodeURIComponent(runId)}/approvals`, signal ? { signal } : {}).catch(() => []) : Promise.resolve([]),
        needGit ? api(`/api/runs/${encodeURIComponent(runId)}/git`, signal ? { signal } : {}).catch(() => null) : Promise.resolve(undefined),
        needRunsRefresh ? api('/api/runs?limit=60', signal ? { signal } : {}).catch(() => null) : Promise.resolve(null),
      ]).then(async ([files, tasks, checkpoints, approvals, gitInfo, runs]) => {
        if (state.selectedRunId !== runId) return;
        let changed = false;
        if (Array.isArray(files)) {
          if (files.length !== state.wsFiles.length) changed = true;
          state.wsFiles = files;
          state.filesLoadedForRun = runId;
        }
        if (Array.isArray(tasks)) {
          if (tasks.length !== state.tasks.length) changed = true;
          state.tasks = tasks;
          state.tasksLoadedForRun = runId;
        }
        if (Array.isArray(checkpoints)) {
          if (checkpoints.length !== state.checkpoints.length) changed = true;
          state.checkpoints = checkpoints;
        }
        if (Array.isArray(approvals)) {
          if (approvals.length !== state.pendingApprovals.length) changed = true;
          state.pendingApprovals = approvals;
        }
        if (gitInfo !== undefined) {
          state.gitInfo = gitInfo;
          state.gitLoadedForRun = runId;
          changed = true;
        }
        if (Array.isArray(runs)) {
          state.runs = runs;
          changed = true;
        }
        cacheRunEntry(runId, {
          run: state.currentRun,
          files: state.wsFiles,
          tasks: state.tasks,
          checkpoints: state.checkpoints,
          approvals: state.pendingApprovals,
          gitInfo: state.gitInfo,
        });
        if (needGit && state.wsFiles.length && (!state.selectedFilePath || !state.wsFiles.some((f) => f.path === state.selectedFilePath))) {
          await loadWsFile(runId, state.wsFiles[0].path);
        } else if (changed) {
          const sel = window.getSelection ? window.getSelection() : null;
          const hasSelection = Boolean(sel && !sel.isCollapsed && String(sel.toString()).trim());
          if (!silent || !hasSelection) render();
        }
      }).catch(() => {});
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      console.error('[selectRun]', err);
      if (!silent) showToast(err.message);
    }
  }

  /* ============================================================================
     Sprint 3 / BUG-UI-SYNC-01：外部追问 / 后端重启后的状态自动同步
     ----------------------------------------------------------------------------
     现象：同一会话被 API/CLI 续跑（followup / resume）或后端重启后，前端本地仍停在旧的
     failed 快照 —— 顶部徽章显示「已完成 4/9」、左侧列表与底部状态栏却显示「失败」，
     对话流停在旧红框不拉新消息。
     方案：焦点 / 可见性 / bfcache 恢复 / 低频轮询触发 syncSelectedRun()，先用纯函数
     needsResync 做轻量比对，确认有变化才走 selectRun 的重活（六请求 + 重渲染），
     再按 shouldResubscribe / shouldCloseStream 修正 SSE 订阅。
     ============================================================================ */

  // 同步失败只打一次控制台告警（60s 节流），绝不弹 toast 刷屏
  function warnSyncFailure(err) {
    const now = Date.now();
    if (now - state.syncWarnAt < 60000) return;
    state.syncWarnAt = now;
    console.warn('[ui-sync] 状态同步失败（稍后静默重试）：', (err && err.message) || err);
  }

  // 把详情里的最新 status 写回左侧列表那一行，避免「列表说失败、详情说执行中」
  function syncRunsRow(run) {
    if (!run || !run.id) return;
    const list = state.runs || [];
    const idx = list.findIndex((r) => r.id === run.id);
    if (idx === -1) return;
    const prev = list[idx];
    if (!prev) return;
    if (prev.status === run.status && prev.updated_at === run.updated_at && prev.title === run.title) return;
    const next = list.slice();
    next[idx] = { ...prev, status: run.status, updated_at: run.updated_at, title: run.title, error: run.error || null };
    state.runs = next;
  }

  // 按后端真实状态修正 SSE 订阅：活动态必须重新订阅（本地终态也要），终态则关流并清重连定时器
  function reconcileStream(runId, remoteRun) {
    const cur = state.currentRun && state.currentRun.id === runId ? state.currentRun : null;
    const target = cur || remoteRun || null;
    if (!target) return;
    if (isActiveStatus(target.status)) {
      if (shouldResubscribe(cur, target, Boolean(state.eventSource), state.streamRunId, runId)) {
        attachStream(runId);
      }
      return;
    }
    if (shouldCloseStream(target, Boolean(state.eventSource), state.streamRunId, runId)) {
      closeStream(); // 内含 clearStreamReconnect()，不留"幽灵流"
    }
  }

  /* 拉后端真值并与本地快照比对；只在「确实变了」时做重活。
   * light=true（轮询用）只发 GET /api/runs/{id} 一条做轻量比对。
   */
  async function syncSelectedRun({ reason = 'poll', light = false } = {}) {
    const runId = state.selectedRunId;
    if (!runId || state.syncInFlight || pageUnloaded) return false;
    state.syncInFlight = true; // 防重入
    let remote = null;
    let remoteTasks = null;
    try {
      remote = await api(`/api/runs/${encodeURIComponent(runId)}`);
      if (state.selectedRunId !== runId) return false;
      if (!light) {
        remoteTasks = await api(`/api/runs/${encodeURIComponent(runId)}/tasks`).catch(() => null);
      }
    } catch (err) {
      warnSyncFailure(err);
      return false;
    } finally {
      state.syncInFlight = false;
    }
    if (state.selectedRunId !== runId) return false;

    const localRun = state.currentRun && state.currentRun.id === runId ? state.currentRun : null;
    const changed = needsResync(localRun, remote, state.tasks, Array.isArray(remoteTasks) ? remoteTasks : null);
    if (!changed) {
      // 无变化：只兜底修正 SSE 订阅（例如本地仍 active 但连接已丢）
      reconcileStream(runId, remote);
      return false;
    }
    // 有变化：重活一次到位 —— 详情 + 文件/任务/检查点/审批/git/列表 六请求 + 重渲染 + SSE 重建
    syncRunsRow(remote);
    state.lastRenderSig = ''; // 强制本轮重渲染（任务账本变化不进 runSignature）
    await selectRun(runId, { silent: true });
    reconcileStream(runId, remote);
    return true;
  }

  async function refreshAll(preferRunId = null) {
    const [meta, runs] = await Promise.all([api('/api/meta'), api('/api/runs?limit=60')]);
    state.meta = meta;
    state.runs = runs;
    const targetId = preferRunId || state.selectedRunId || (runs[0] && runs[0].id) || null;
    if (targetId) await selectRun(targetId, { silent: true });
    else render();
  }

  async function boot() {
    try {
      const auth = await api('/api/auth/status');
      if (auth.required && !auth.authenticated) {
        state.authRequired = true;
        render();
        return;
      }
      const m = (window.location.hash || '').match(/^#\/runs\/([^/]+)/);
      const hashId = m ? decodeURIComponent(m[1]) : null;
      await refreshAll(hashId);
    } catch (err) {
      state.metaError = err.message;
      render();
    }
  }

  document.addEventListener('click', async (e) => {
    if (state.permMenuOpen && !e.target.closest('.perm-switcher')) {
      state.permMenuOpen = false;
      render();
    }
    const t = e.target.closest('[data-action]');
    if (!t) return;
    const act = t.dataset.action;

    if (act && act.startsWith('u-')) {
      const handler = window.MJ.usersView && window.MJ.usersView.handleAction;
      if (handler) {
        try {
          await handler(act, t, state, { api, refresh: () => render(), toast: showToast });
        } catch (err) {
          showToast((err && err.message) || '操作失败');
        }
      } else {
        showToast('用户模块未加载');
      }
      return;
    }

    if (act === 'toggle-theme') {
      toggleTheme();
    } else if (act === 'toggle-sider') {
      state.siderCollapsed = !state.siderCollapsed;
      render();
    } else if (act === 'set-nav') {
      const nav = t.dataset.nav || 'chat';
      state.navView = nav;
      if (nav === 'billing') {
        await loadBillingData();
      } else if (nav === 'evals') {
        await loadEvalsData();
      } else if (nav === 'memory' || nav === 'rules' || nav === 'mcp' || nav === 'settings') {
        await loadWorkspaceSection(nav);
      } else if (nav === 'users') {
        if (window.MJ.usersView && window.MJ.usersView.ensureLoaded) {
          await window.MJ.usersView.ensureLoaded(state);
        }
        render();
      } else {
        render();
      }
    } else if (act === 'collect-failed-evals') {
      state.analytics.collectingFailures = true;
      render();
      try {
        const res = await api('/api/evals/collect-failures', { method: 'POST' });
        state.analytics.collectingFailures = false;
        state.analytics.evalCases = Array.isArray(res.cases) ? res.cases : [];
        showToast(`已新收集 ${res.collected || 0} 条失败任务，当前回归集共 ${res.total_cases || state.analytics.evalCases.length} 条`);
        render();
      } catch (err) {
        state.analytics.collectingFailures = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'delete-eval-case') {
      const ecId = t.dataset.ecid;
      try {
        await api(`/api/evals/cases/${encodeURIComponent(ecId)}`, { method: 'DELETE' });
        state.analytics.evalCases = (state.analytics.evalCases || []).filter((c) => c.id !== ecId);
        showToast('已移除回归用例');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'run-eval-suite') {
      state.analytics.runningEval = true;
      render();
      try {
        const rep = await api('/api/evals/run', { method: 'POST', body: JSON.stringify({ suite: 'default' }) });
        state.analytics.runningEval = false;
        state.analytics.evals = [rep, ...(state.analytics.evals || [])];
        showToast(`评测完成：${rep.passed_cases}/${rep.total_cases} 通过 (${(rep.pass_rate * 100).toFixed(1)}%)`);
        await loadEvalsData();
      } catch (err) {
        state.analytics.runningEval = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'toggle-inspector') {
      state.inspectorOpen = !state.inspectorOpen;
      try { localStorage.setItem('tix_inspector', state.inspectorOpen ? '1' : '0'); } catch (e) { /* ignore */ }
      render();
      if (state.inspectorOpen && state.inspectorTab === 'files' && state.currentRun) {
        await ensureInspectorFilesLoaded(state.currentRun.id);
      }
    } else if (act === 'switch-inspector-tab') {
      state.inspectorTab = t.dataset.tab || 'overview';
      render();
      if (state.inspectorTab === 'files' && state.currentRun) {
        await ensureInspectorFilesLoaded(state.currentRun.id);
      }
    } else if (act === 'set-chart-mode') {
      state.chartMode = t.dataset.mode === 'split' ? 'split' : 'fused';
      render();
    } else if (act === 'set-chart-scope') {
      state.chartScope = t.dataset.scope === 'all' ? 'all' : 'main';
      render();
    } else if (act === 'open-inspector-tab') {
      // The inspector is rendered only in the chat workspace; from the role-template page
      // switch back to the conversation first or the requested tab is invisible.
      state.navView = 'chat';
      state.selectedAgentFilter = null;
      state.inspectorOpen = true;
      try { localStorage.setItem('tix_inspector', '1'); } catch (e) { /* ignore */ }
      state.inspectorTab = t.dataset.tab || 'overview';
      render();
      if (state.inspectorTab === 'files' && state.currentRun) {
        await ensureInspectorFilesLoaded(state.currentRun.id);
      }
    } else if (act === 'new-chat-home') {
      state.navView = 'home';
      render();
      setTimeout(() => document.getElementById('home-input')?.focus(), 20);
    } else if (act === 'toggle-home-ws') {
      state.homeShowWs = !state.homeShowWs;
      render();
    } else if (act === 'set-home-perm') {
      state.homePermission = t.dataset.mode || 'workspace_write';
      state.permMenuOpen = false;
      render();
    } else if (act === 'use-template') {
      const g = (state.meta?.starter_goals || [])[Number(t.dataset.idx)];
      if (g?.brief?.description) {
        state.homeDraft = g.brief.description;
        render();
        setTimeout(() => document.getElementById('home-input')?.focus(), 20);
      }
    } else if (act === 'open-rename-run') {
      state.renameTarget = { id: t.dataset.runId };
      state.renameDraft = t.dataset.runTitle || '';
      renderOverlays();
      setTimeout(() => document.getElementById('ren-input')?.focus(), 20);
    } else if (act === 'close-rename') {
      state.renameTarget = null;
      renderOverlays();
    } else if (act === 'refresh-run' && state.currentRun) {
      await selectRun(state.currentRun.id, { silent: true });
      showToast('已刷新执行轨迹');
    } else if (act === 'select-agent') {
      const id = t.dataset.agentId;
      state.selectedAgentFilter = state.selectedAgentFilter === id ? null : id;
      state.navView = 'chat';
      state.inspectorOpen = true;
      try { localStorage.setItem('tix_inspector', '1'); } catch (e) { /* ignore */ }
      state.inspectorTab = 'members';
      render();
    } else if (act === 'clear-agent-filter') {
      state.selectedAgentFilter = null;
      render();
    } else if (act === 'confirm-delete-run') {
      state.deleteTarget = { id: t.dataset.runId, title: t.dataset.runTitle || t.dataset.runId };
      renderOverlays();
    } else if (act === 'close-delete') {
      state.deleteTarget = null;
      renderOverlays();
    } else if (act === 'execute-delete-run' && state.deleteTarget) {
      const targetId = state.deleteTarget.id;
      state.deleteSending = true;
      renderOverlays();
      try {
        await api(`/api/runs/${encodeURIComponent(targetId)}`, { method: 'DELETE' });
        state.runCache.delete(targetId);
        state.deleteSending = false;
        state.deleteTarget = null;
        if (state.streamRunId === targetId) closeStream();
        state.runs = state.runs.filter((r) => r.id !== targetId);
        if (state.currentRun && state.currentRun.id === targetId) {
          state.currentRun = null;
          state.selectedRunId = null;
          state.wsFiles = [];
          state.selectedFilePath = null;
          state.selectedFileContent = null;
        }
        renderOverlays();
        showToast('已删除会话');
        const nextId = state.selectedRunId || (state.runs[0] && state.runs[0].id) || null;
        if (nextId) await selectRun(nextId, { silent: true });
        else render();
      } catch (err) {
        state.deleteSending = false;
        renderOverlays();
        showToast(err.message);
      }
    } else if (act === 'select-run') {
      state.navView = 'chat';
      state.selectedFilePath = null;
      state.selectedFileContent = null;
      await selectRun(t.dataset.runId);
    } else if (act === 'pick-search-run') {
      state.searchOpen = false;
      state.navView = 'chat';
      state.selectedFilePath = null;
      state.selectedFileContent = null;
      renderOverlays();
      await selectRun(t.dataset.runId);
    } else if (act === 'select-ws-file' && state.currentRun) {
      await loadWsFile(state.currentRun.id, t.dataset.path);
    } else if (act === 'jump-file' && state.currentRun) {
      state.inspectorOpen = true;
      state.inspectorTab = 'files';
      await loadWsFile(state.currentRun.id, t.dataset.path);
    } else if (act === 'toggle-perm-menu') {
      state.permMenuOpen = !state.permMenuOpen;
      render();
    } else if (act === 'set-home-pace') {
      state.homePace = t.dataset.pace || 'standard';
      render();
    } else if (act === 'toggle-home-plan') {
      state.homePlanMode = !state.homePlanMode;
      render();
    } else if (act === 'set-chat-pace') {
      state.chatPace = t.dataset.pace || 'standard';
      render();
    } else if (act === 'toggle-chat-plan') {
      state.chatPlanMode = !state.chatPlanMode;
      render();
    } else if (act === 'approve-plan' && state.currentRun) {
      const rid = state.currentRun.id;
      state.planActionSending = true;
      render();
      try {
        await api(`/api/runs/${encodeURIComponent(rid)}/plan/approve`, {
          method: 'POST',
          body: JSON.stringify({ note: state.planReviseDraft.trim() }),
        });
        state.planReviseDraft = '';
        state.planActionSending = false;
        showToast('已批准执行计划，开始正式执行');
        await refreshAll(rid);
      } catch (err) {
        state.planActionSending = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'revise-plan' && state.currentRun) {
      const rid = state.currentRun.id;
      const fb = state.planReviseDraft.trim();
      if (!fb) {
        showToast('请先输入修改计划的意见');
        return;
      }
      state.planActionSending = true;
      render();
      try {
        await api(`/api/runs/${encodeURIComponent(rid)}/plan/revise`, {
          method: 'POST',
          body: JSON.stringify({ feedback: fb }),
        });
        state.planReviseDraft = '';
        state.planActionSending = false;
        showToast('已提交修改意见，正在重新规划');
        await refreshAll(rid);
      } catch (err) {
        state.planActionSending = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'set-perm-mode' && state.currentRun) {
      const mode = t.dataset.mode;
      state.permMenuOpen = false;
      try {
        const updated = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/permission`, {
          method: 'PATCH',
          body: JSON.stringify({ permission_mode: mode }),
        });
        state.currentRun = updated;
        const label = (PERMISSION_MODES.find((m) => m.id === mode) || {}).label || mode;
        showToast(`已切换权限为：${label}`);
        render();
      } catch (err) {
        showToast(err.message);
        render();
      }
    } else if (act === 'select-directive-perm') {
      state.directiveDraft.permission_mode = t.dataset.mode || 'workspace_write';
      renderOverlays();
    } else if (act === 'open-directive') {
      state.directiveOpen = true;
      state.directiveError = null;
      renderOverlays();
    } else if (act === 'close-directive') {
      state.directiveOpen = false;
      renderOverlays();
    } else if (act === 'open-search') {
      state.searchOpen = true;
      state.searchQuery = '';
      renderOverlays();
      setTimeout(() => document.getElementById('search-input')?.focus(), 20);
    } else if (act === 'close-search') {
      state.searchOpen = false;
      renderOverlays();
    } else if (act === 'open-rework') {
      state.reworkOpen = true;
      renderOverlays();
    } else if (act === 'close-rework') {
      state.reworkOpen = false;
      renderOverlays();
    } else if (act === 'freeze-run' && state.currentRun) {
      const targetId = state.currentRun.id;
      try {
        if (isActive(state.currentRun)) {
          state.stoppingRunId = targetId;
          render();
          await api(`/api/runs/${encodeURIComponent(targetId)}/cancel`, { method: 'POST' });
          showToast('已停止当前执行');
        } else {
          await api(`/api/runs/${encodeURIComponent(targetId)}/resume`, { method: 'POST', body: '{}' });
          showToast('已恢复任务执行');
        }
        await refreshAll(targetId);
      } catch (err) {
        showToast(err.message);
      } finally {
        if (state.stoppingRunId === targetId) {
          state.stoppingRunId = null;
          render();
        }
      }
    } else if (act === 'approve-export') {
      showToast('正在打包并下载交付物');
    } else if (act === 'open-artifact') {
      state.artifact = { open: true, loading: true, record: null, error: null, mode: 'source' };
      renderOverlays();
      try {
        const rec = await api(`/api/artifacts/${encodeURIComponent(t.dataset.artifactId)}`);
        const isMd = String(rec.name || '').toLowerCase().endsWith('.md');
        state.artifact = { open: true, loading: false, record: rec, error: null, mode: isMd ? 'rendered' : 'source' };
      } catch (err) {
        state.artifact = { open: true, loading: false, record: null, error: err.message, mode: 'source' };
      }
      renderOverlays();
    } else if (act === 'close-artifact') {
      state.artifact.open = false;
      renderOverlays();
    } else if (act === 'artifact-mode') {
      state.artifact.mode = t.dataset.mode || 'source';
      renderOverlays();
    } else if (act === 'copy-artifact' && state.artifact.record) {
      navigator.clipboard?.writeText(state.artifact.record.content || '');
      showToast('已复制产物内容');
    } else if (act === 'copy-file' && state.selectedFileContent) {
      navigator.clipboard?.writeText(state.selectedFileContent);
      showToast('已复制源码');
    } else if (act === 'open-ws-picker') {
      await openWorkspacePicker(t.dataset.target || 'chat');
    } else if (act === 'close-ws-picker') {
      state.wsPicker.open = false;
      renderOverlays();
    } else if (act === 'ws-browse-dir') {
      await browseWorkspaceDir(t.dataset.path || '');
    } else if (act === 'ws-picker-sandbox') {
      if (state.wsPicker.target === 'home') {
        state.homeWorkspace = '';
        state.wsPicker.open = false;
        renderOverlays();
        render();
      } else if (state.currentRun) {
        state.wsPicker.sending = true;
        renderOverlays();
        try {
          const updated = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/workspace`, {
            method: 'PATCH',
            body: JSON.stringify({ workspace_path: null }),
          });
          state.currentRun = updated;
          state.wsPicker.open = false;
          state.wsPicker.sending = false;
          showToast('已恢复隔离沙盒工作区');
          await selectRun(updated.id, { silent: true });
          renderOverlays();
        } catch (err) {
          state.wsPicker.sending = false;
          state.wsPicker.error = err.message;
          renderOverlays();
        }
      }
    } else if (act === 'ws-picker-confirm') {
      const chosen = (state.wsPicker.pathInput || '').trim();
      if (state.wsPicker.target === 'home') {
        state.homeWorkspace = chosen;
        state.homeShowWs = true;
        state.wsPicker.open = false;
        renderOverlays();
        render();
      } else if (state.wsPicker.target === 'project') {
        if (chosen) {
          state.activeProjectPath = chosen;
          if (!state.projects.some((p) => p.path === chosen)) {
            state.projects = [...state.projects, { path: chosen, name: workspaceFolderName(chosen), is_default: false }];
          }
        }
        state.wsPicker.open = false;
        renderOverlays();
        await loadWorkspaceSection(state.navView);
      } else if (state.currentRun) {
        state.wsPicker.sending = true;
        state.wsPicker.error = null;
        renderOverlays();
        try {
          const updated = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/workspace`, {
            method: 'PATCH',
            body: JSON.stringify({ workspace_path: chosen || null }),
          });
          state.currentRun = updated;
          state.wsPicker.open = false;
          state.wsPicker.sending = false;
          showToast(chosen ? `工作区已绑定至：${chosen}` : '已恢复隔离沙盒工作区');
          await selectRun(updated.id, { silent: true });
          renderOverlays();
        } catch (err) {
          state.wsPicker.sending = false;
          state.wsPicker.error = err.message;
          renderOverlays();
        }
      }
    } else if (act === 'toggle-diff') {
      const cpId = t.dataset.cpId;
      state.expandedDiffs = { ...state.expandedDiffs, [cpId]: !state.expandedDiffs[cpId] };
      render();
    } else if (act === 'rollback-cp' && state.currentRun) {
      const cpId = t.dataset.cpId;
      try {
        const res = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/checkpoints/${encodeURIComponent(cpId)}/rollback`, {
          method: 'POST',
        });
        showToast(`已回滚至 ${cpId}（恢复 ${res.restored_files?.length || 0} 个，删除 ${res.deleted_files?.length || 0} 个）`);
        await selectRun(state.currentRun.id, { silent: true });
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'resolve-approval' && state.currentRun) {
      const aid = t.dataset.aid;
      const decision = t.dataset.decision;
      try {
        // 选择器中的 approval_id 先过滤非法字符，避免属性选择器注入
        const safeAid = String(aid || '').replace(/[^a-zA-Z0-9_-]/g, '');
        const box = safeAid ? document.querySelector(`[data-comment-for="${safeAid}"]`) : null;
        const comment = box ? String(box.value || '').slice(0, 500) : '';
        await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/approvals/${encodeURIComponent(aid)}`, {
          method: 'POST',
          body: JSON.stringify({ decision, comment }),
        });
        state.pendingApprovals = state.pendingApprovals.filter((a) => a.approval_id !== aid);
        showToast(decision === 'deny' ? '已拒绝该操作' : '已批准继续执行');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'delete-memory') {
      const mid = t.dataset.mid;
      try {
        await api(`/api/memories/${encodeURIComponent(mid)}`, { method: 'DELETE' });
        state.extModal.memories = state.extModal.memories.filter((m) => m.id !== mid);
        showToast('已删除记忆');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'mem-filter') {
      state.memFilter = t.dataset.filter || 'all';
      render();
    } else if (act === 'mcp-cancel-edit') {
      state.mcpForm = {
        ...state.mcpForm,
        editing: false,
        name: '',
        url: '',
        auth_token: '',
        headersJson: '',
        command: '',
        args: '',
        envJson: '',
        testResult: null,
      };
      render();
    } else if (act === 'mcp-edit') {
      const s = (state.extModal.mcpServers || []).find((x) => x.name === t.dataset.name && x.scope === t.dataset.scope);
      if (s) {
        state.mcpForm = {
          editing: true,
          name: s.name,
          scope: s.scope,
          transport: s.transport,
          url: s.url || '',
          auth_type: s.auth_type || 'none',
          auth_header_name: s.auth_header_name || 'X-API-Key',
          auth_token: '',
          headersJson: '',
          command: s.command || '',
          args: (s.args || []).join(' '),
          envJson: '',
          saving: false,
          testing: false,
          testResult: null,
        };
        render();
      }
    } else if (act === 'mcp-test-form') {
      const f = state.mcpForm;
      let parsedHeaders = null;
      let parsedEnv = null;
      try {
        if (f.auth_type === 'custom' && f.headersJson.trim()) parsedHeaders = JSON.parse(f.headersJson);
        if (f.transport === 'stdio' && f.envJson.trim()) parsedEnv = JSON.parse(f.envJson);
      } catch (err) {
        state.mcpForm.testResult = { ok: false, latency_ms: 0, tool_count: 0, tools: [], error: `JSON 格式错误: ${err.message}` };
        render();
        return;
      }
      state.mcpForm.testing = true;
      state.mcpForm.testResult = null;
      render();
      try {
        const res = await api('/api/mcp/test', {
          method: 'POST',
          body: JSON.stringify({
            name: f.name.trim() || 'mcp-probe',
            scope: f.scope,
            workspace_path: f.scope === 'project' ? resolveActiveProjectPath(state) : null,
            transport: f.transport,
            url: f.url.trim() || null,
            auth_type: f.auth_type,
            auth_header_name: f.auth_header_name.trim() || 'X-API-Key',
            auth_token: f.auth_token || null,
            headers: parsedHeaders,
            command: f.command.trim() || null,
            args: f.args.trim() || null,
            env: parsedEnv,
          }),
        });
        state.mcpForm.testing = false;
        state.mcpForm.testResult = res;
        render();
      } catch (err) {
        state.mcpForm.testing = false;
        state.mcpForm.testResult = { ok: false, latency_ms: 0, tool_count: 0, tools: [], error: err.message };
        render();
      }
    } else if (act === 'mcp-test-saved') {
      const name = t.dataset.name;
      const scope = t.dataset.scope || 'global';
      const scopePath = t.dataset.path || '';
      const key = `${scope}:${name}`;
      showToast(`正在测试 MCP「${name}」…`);
      try {
        const res = await api('/api/mcp/test', {
          method: 'POST',
          body: JSON.stringify({ name, scope, workspace_path: scope === 'project' ? scopePath : null }),
        });
        state.mcpSavedTests = { ...state.mcpSavedTests, [key]: res };
        showToast(res.ok ? `MCP「${name}」连通 (${res.tool_count} 工具)` : `MCP「${name}」连接失败`);
        render();
      } catch (err) {
        state.mcpSavedTests = { ...state.mcpSavedTests, [key]: { ok: false, connected: false, error: err.message, tools: [], tool_count: 0 } };
        render();
      }
    } else if (act === 'mcp-probe-all') {
      state.extModal.loading = true;
      render();
      const projPath = resolveActiveProjectPath(state);
      const rows = await api(`/api/mcp/servers?probe=true${projPath ? `&workspace_path=${encodeURIComponent(projPath)}` : ''}`).catch(() => state.extModal.mcpServers);
      state.extModal.mcpServers = rows;
      state.extModal.loading = false;
      showToast('已完成全部 MCP 服务探测');
      render();
    } else if (act === 'mcp-delete') {
      const name = t.dataset.name;
      const scope = t.dataset.scope || 'global';
      const scopePath = t.dataset.path || '';
      try {
        await api(`/api/mcp/servers/${encodeURIComponent(name)}?scope=${encodeURIComponent(scope)}${scope === 'project' ? `&workspace_path=${encodeURIComponent(scopePath)}` : ''}`, { method: 'DELETE' });
        state.extModal.mcpServers = state.extModal.mcpServers.filter((s) => !(s.name === name && s.scope === scope));
        showToast(`已删除 MCP 服务「${name}」`);
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'toggle-git-diff') {
      state.gitDiffOpen = !state.gitDiffOpen;
      render();
    } else if (act === 'pick-attachment') {
      state.pendingAttachTarget = t.dataset.target || 'chat';
      document.getElementById('att-file-input')?.click();
    } else if (act === 'remove-attachment') {
      const aid = t.dataset.aid;
      if (t.dataset.target === 'home') {
        state.homeAttachments = state.homeAttachments.filter((a) => a.id !== aid);
      } else {
        state.followupAttachments = state.followupAttachments.filter((a) => a.id !== aid);
        if (state.currentRun) state.followupAttachmentsByRun[state.currentRun.id] = state.followupAttachments;
      }
      render();
    } else if (act === 'open-xray') {
      await openContextXray(Number(t.dataset.step) || null);
    } else if (act === 'close-xray') {
      state.xray.open = false;
      renderOverlays();
    } else if (act === 'xray-step') {
      const s = Number(t.dataset.step);
      if (s >= 1) await openContextXray(s);
    } else if (act === 'xray-tab') {
      state.xray.tab = t.dataset.tab || 'messages';
      renderOverlays();
    } else if (act === 'xray-toggle-msg') {
      const idx = t.dataset.idx;
      state.xray.expanded = { ...state.xray.expanded, [idx]: !state.xray.expanded[idx] };
      renderOverlays();
    } else if (act === 'copy-xray' && state.xray.data) {
      navigator.clipboard?.writeText(JSON.stringify(state.xray.data, null, 2));
      showToast('已复制上下文快照');
    } else if (act === 'copy-msg' && state.currentRun) {
      const idx = Number(t.dataset.msgIdx);
      const conv = state.currentRun.conversation || [];
      const item = conv[idx];
      if (item?.content) {
        navigator.clipboard?.writeText(item.content);
        showToast('已复制回复内容');
      }
    }
  });

  document.addEventListener('change', async (e) => {
    const cid = e.target && e.target.id;
    if (cid === 'project-bar-select') {
      state.activeProjectPath = e.target.value;
      await loadWorkspaceSection(state.navView);
      return;
    }
    if (cid === 'mcp-scope') { state.mcpForm.scope = e.target.value; return; }
    if (cid === 'mcp-transport') { state.mcpForm.transport = e.target.value; render(); return; }
    if (cid === 'mcp-auth-type') { state.mcpForm.auth_type = e.target.value; render(); return; }
    if (cid === 'att-file-input') {
      const files = Array.from(e.target.files || []);
      e.target.value = '';
      const target = (state.navView === 'home' || state.pendingAttachTarget === 'home') ? 'home' : 'chat';
      const uploadRunId = state.currentRun ? state.currentRun.id : null;
      for (const f of files.slice(0, 4)) {
        try {
          const b64 = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ''));
            reader.onerror = () => reject(new Error('文件读取失败'));
            reader.readAsDataURL(f);
          });
          const uploaded = await api('/api/attachments', {
            method: 'POST',
            body: JSON.stringify({ filename: f.name, content_base64: b64, mime_type: f.type || '' }),
          });
          if (target === 'home') state.homeAttachments = [...state.homeAttachments, uploaded];
          else if (uploadRunId && state.currentRun && state.currentRun.id === uploadRunId) {
            state.followupAttachments = [...state.followupAttachments, uploaded];
            state.followupAttachmentsByRun[uploadRunId] = state.followupAttachments;
          } else if (uploadRunId) {
            // 上传返回时用户已切到别的会话：附件只回填到原来的会话。
            state.followupAttachmentsByRun[uploadRunId] = [...(state.followupAttachmentsByRun[uploadRunId] || []), uploaded];
          }
        } catch (err) {
          showToast(err.message);
        }
      }
      state.pendingAttachTarget = 'chat';
      render();
    }
  });

  document.addEventListener('paste', async (e) => {
    const tid = e.target && e.target.id;
    if (tid !== 'home-input' && tid !== 'followup-input') return;
    const items = Array.from(e.clipboardData?.items || []);
    const imgItem = items.find((it) => it.type && it.type.startsWith('image/'));
    if (!imgItem) return;
    e.preventDefault();
    const file = imgItem.getAsFile();
    if (!file) return;
    const pasteRunId = state.currentRun ? state.currentRun.id : null;
    try {
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = () => reject(new Error('图片读取失败'));
        reader.readAsDataURL(file);
      });
      const uploaded = await api('/api/attachments', {
        method: 'POST',
        body: JSON.stringify({
          filename: file.name || `paste-${Date.now()}.png`,
          content_base64: b64,
          mime_type: file.type || 'image/png',
        }),
      });
      if (tid === 'home-input') state.homeAttachments = [...state.homeAttachments, uploaded];
      else if (pasteRunId && state.currentRun && state.currentRun.id === pasteRunId) {
        state.followupAttachments = [...state.followupAttachments, uploaded];
        state.followupAttachmentsByRun[pasteRunId] = state.followupAttachments;
      } else if (pasteRunId) {
        state.followupAttachmentsByRun[pasteRunId] = [...(state.followupAttachmentsByRun[pasteRunId] || []), uploaded];
      }
      showToast('已粘贴图片附件');
      render();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      state.searchOpen = !state.searchOpen;
      state.searchQuery = '';
      renderOverlays();
      if (state.searchOpen) setTimeout(() => document.getElementById('search-input')?.focus(), 20);
      return;
    }
    if (e.key === 'Escape') {
      if (state.searchOpen) { state.searchOpen = false; renderOverlays(); }
      if (state.directiveOpen) { state.directiveOpen = false; renderOverlays(); }
      if (state.deleteTarget) { state.deleteTarget = null; renderOverlays(); }
      if (state.renameTarget) { state.renameTarget = null; renderOverlays(); }
      if (state.reworkOpen) { state.reworkOpen = false; renderOverlays(); }
      if (state.artifact.open) { state.artifact.open = false; renderOverlays(); }
      if (state.xray.open) { state.xray.open = false; renderOverlays(); }
      if (state.wsPicker.open) { state.wsPicker.open = false; renderOverlays(); }
      if (state.permMenuOpen) { state.permMenuOpen = false; render(); }
      return;
    }
    if (e.target && (e.target.id === 'followup-input' || e.target.id === 'home-input') && e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      const form = document.getElementById(e.target.id === 'home-input' ? 'home-form' : 'followup-form');
      if (form) form.requestSubmit();
    }
  });

  document.addEventListener('input', (e) => {
    const id = e.target.id;
    if (id === 'followup-input') state.followupDraft = e.target.value;
    else if (id === 'home-input') state.homeDraft = e.target.value;
    else if (id === 'plan-revise-input') state.planReviseDraft = e.target.value;
    else if (id === 'home-ws') state.homeWorkspace = e.target.value;
    else if (id === 'ws-picker-input') state.wsPicker.pathInput = e.target.value;
    else if (id === 'mem-content-inp') state.extModal.memDraft = e.target.value;
    else if (id === 'mem-cat-inp') state.extModal.memCat = e.target.value;
    else if (id === 'mem-scope-sel') state.extModal.memScope = e.target.value;
    else if (id === 'rules-content-inp') state.rulesDraft = e.target.value;
    else if (id === 'mcp-name') state.mcpForm.name = e.target.value;
    else if (id === 'mcp-url') state.mcpForm.url = e.target.value;
    else if (id === 'mcp-auth-header') state.mcpForm.auth_header_name = e.target.value;
    else if (id === 'mcp-auth-token') state.mcpForm.auth_token = e.target.value;
    else if (id === 'mcp-headers-json') state.mcpForm.headersJson = e.target.value;
    else if (id === 'mcp-cmd') state.mcpForm.command = e.target.value;
    else if (id === 'mcp-args') state.mcpForm.args = e.target.value;
    else if (id === 'mcp-env-json') state.mcpForm.envJson = e.target.value;
    else if (id === 'ren-input') state.renameDraft = e.target.value;
    else if (id === 'xray-only-changed') {
      state.xray.onlyChanged = Boolean(e.target.checked);
      renderOverlays();
    } else if (id === 'xray-search') {
      state.xray.query = e.target.value;
      renderOverlays();
      const inp = document.getElementById('xray-search');
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }
    else if (id === 'dir-name') state.directiveDraft.title = e.target.value;
    else if (id === 'dir-desc') state.directiveDraft.description = e.target.value;
    else if (id === 'dir-ws') state.directiveDraft.workspace_path = e.target.value;
    else if (id === 'rw-note') state.reworkNote = e.target.value;
    else if (id === 'search-input') {
      state.searchQuery = e.target.value;
      renderOverlays();
      const inp = document.getElementById('search-input');
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }
  });

  document.addEventListener('submit', async (e) => {
    if (e.target.id === 'auth-form') {
      e.preventDefault();
      const token = document.getElementById('auth-token-input')?.value || '';
      try {
        await api('/api/auth/login', { method: 'POST', body: JSON.stringify({ token }) });
        state.authRequired = false;
        boot();
      } catch (err) {
        state.authError = err.message;
        render();
      }
    } else if (e.target.id === 'home-form') {
      e.preventDefault();
      const goal = state.homeDraft.trim();
      if (!goal) {
        showToast('请先输入你想完成的任务目标');
        return;
      }
      state.homeSending = true;
      render();
      try {
        const created = await api('/api/runs', {
          method: 'POST',
          body: JSON.stringify({
            goal,
            workspace_path: state.homeWorkspace.trim() || null,
            permission_mode: state.homePermission || 'workspace_write',
            pace_mode: state.homePace || 'standard',
            plan_mode: Boolean(state.homePlanMode),
            attachment_ids: state.homeAttachments.map((a) => a.id),
          }),
        });
        state.homeSending = false;
        state.homeDraft = '';
        state.homeAttachments = [];
        state.navView = 'chat';
        showToast(`已创建会话：${created.title}`);
        await refreshAll(created.id);
      } catch (err) {
        state.homeSending = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'rename-form' && state.renameTarget) {
      e.preventDefault();
      const title = state.renameDraft.trim();
      if (!title) return;
      state.renameSending = true;
      renderOverlays();
      try {
        const updated = await api(`/api/runs/${encodeURIComponent(state.renameTarget.id)}`, {
          method: 'PATCH',
          body: JSON.stringify({ title }),
        });
        state.renameSending = false;
        state.renameTarget = null;
        if (state.currentRun && state.currentRun.id === updated.id) state.currentRun.title = updated.title;
        state.runs = state.runs.map((r) => (r.id === updated.id ? { ...r, title: updated.title } : r));
        renderOverlays();
        render();
        showToast('已重命名会话');
      } catch (err) {
        state.renameSending = false;
        renderOverlays();
        showToast(err.message);
      }
    } else if (e.target.id === 'directive-form') {
      e.preventDefault();
      const title = state.directiveDraft.title.trim();
      const description = state.directiveDraft.description.trim();
      if (title.length < 2 || description.length < 10) {
        state.directiveError = '标题至少 2 字，任务目标至少 10 字。';
        renderOverlays();
        return;
      }
      state.directiveSending = true;
      renderOverlays();
      try {
        const created = await api('/api/runs', {
          method: 'POST',
          body: JSON.stringify({
            brief: { title, description },
            workspace_path: state.directiveDraft.workspace_path.trim() || null,
            permission_mode: state.directiveDraft.permission_mode || 'workspace_write',
          }),
        });
        state.directiveSending = false;
        state.directiveOpen = false;
        state.navView = 'chat';
        state.directiveDraft = { title: '', description: '', workspace_path: '', permission_mode: 'workspace_write' };
        renderOverlays();
        showToast(`已启动任务：${created.title}`);
        await refreshAll(created.id);
      } catch (err) {
        state.directiveSending = false;
        state.directiveError = err.message;
        renderOverlays();
      }
    } else if (e.target.id === 'followup-form' && state.currentRun) {
      e.preventDefault();
      const msg = state.followupDraft.trim();
      if (!msg) return;
      const runId = state.currentRun.id;
      const pendingAttachments = state.followupAttachments;
      const opt = { role: 'user', kind: 'followup', content: msg, pending: true, ts: new Date().toISOString() };
      state.optimisticMessages[runId] = [...(state.optimisticMessages[runId] || []), opt];
      const attIds = pendingAttachments.map((a) => a.id);
      state.followupDraft = '';
      state.followupAttachments = [];
      state.followupDrafts[runId] = '';
      state.followupAttachmentsByRun[runId] = [];
      state.followupSending = true;
      state.navView = 'chat';
      state.scrollChatToBottom = true;
      render();
      try {
        const runningNow = isActive(state.currentRun);
        if (runningNow) {
          await api(`/api/runs/${encodeURIComponent(runId)}/steer`, {
            method: 'POST',
            body: JSON.stringify({ message: msg }),
          });
        } else {
          await api(`/api/runs/${encodeURIComponent(runId)}/followup`, {
            method: 'POST',
            body: JSON.stringify({
              message: msg,
              pace_mode: state.chatPace || 'standard',
              plan_mode: Boolean(state.chatPlanMode),
              attachment_ids: attIds,
            }),
          });
        }
        if (state.selectedRunId === runId) {
          state.followupSending = false;
          showToast(runningNow ? '已发送实时纠偏，下一轮立即生效' : '已发送给 Multi-JAgent');
          await refreshAll(runId);
        } else {
          // 用户在请求期间切走了：只更新侧栏，不要把他拉回旧会话。
          api('/api/runs?limit=60').then((runs) => {
            if (Array.isArray(runs)) { state.runs = runs; render(); }
          }).catch(() => {});
        }
      } catch (err) {
        state.optimisticMessages[runId] = (state.optimisticMessages[runId] || []).filter((x) => x !== opt);
        state.followupDrafts[runId] = msg;
        state.followupAttachmentsByRun[runId] = pendingAttachments;
        if (state.selectedRunId === runId) {
          state.followupDraft = msg;
          state.followupAttachments = pendingAttachments;
          state.followupSending = false;
          render();
        }
        showToast(err.message);
      }
    } else if (e.target.id === 'runtime-settings-form') {
      e.preventDefault();
      state.extModal.settingsSaving = true;
      render();
      const notifyChecked = Boolean(document.getElementById('set-notify')?.checked);
      state.desktopNotify = notifyChecked;
      try { localStorage.setItem('tix_desktop_notify', notifyChecked ? '1' : '0'); } catch (err) { /* ignore */ }
      if (notifyChecked && typeof Notification !== 'undefined' && Notification.permission === 'default') {
        Notification.requestPermission().catch(() => {});
      }
      try {
        const updatedProv = await api('/api/settings/runtime', {
          method: 'PATCH',
          body: JSON.stringify({
            planner_model: document.getElementById('set-planner')?.value || '',
            fast_model: document.getElementById('set-fast')?.value || '',
            max_cost_usd: Number(document.getElementById('set-cost')?.value || 0),
            sandbox_mode: document.getElementById('set-sandbox')?.value || 'process',
            require_approval: Boolean(document.getElementById('set-approval')?.checked),
            allow_shell: Boolean(document.getElementById('set-shell')?.checked),
          }),
        });
        if (state.meta) state.meta.provider = updatedProv;
        state.extModal.settingsSaving = false;
        showToast('运行设置已实时生效');
        render();
      } catch (err) {
        state.extModal.settingsSaving = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'project-rules-form') {
      e.preventDefault();
      state.rulesSaving = true;
      render();
      try {
        const saved = await api('/api/projects/rules', {
          method: 'PUT',
          body: JSON.stringify({
            workspace_path: resolveActiveProjectPath(state),
            filename: 'AGENTS.md',
            content: state.rulesDraft || '',
          }),
        });
        state.extModal.rules = saved;
        state.rulesDraft = saved.primary_content || '';
        state.rulesSaving = false;
        showToast('已保存项目规则 AGENTS.md');
        render();
      } catch (err) {
        state.rulesSaving = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'mcp-save-form') {
      e.preventDefault();
      const f = state.mcpForm;
      if (!f.name.trim()) {
        showToast('请填写 MCP 服务名称');
        return;
      }
      let parsedHeaders = null;
      let parsedEnv = null;
      try {
        if (f.auth_type === 'custom' && f.headersJson.trim()) parsedHeaders = JSON.parse(f.headersJson);
        if (f.transport === 'stdio' && f.envJson.trim()) parsedEnv = JSON.parse(f.envJson);
      } catch (err) {
        showToast(`JSON 格式错误: ${err.message}`);
        return;
      }
      state.mcpForm.saving = true;
      render();
      try {
        await api('/api/mcp/servers', {
          method: 'POST',
          body: JSON.stringify({
            name: f.name.trim(),
            scope: f.scope,
            workspace_path: f.scope === 'project' ? resolveActiveProjectPath(state) : null,
            transport: f.transport,
            url: f.url.trim() || null,
            auth_type: f.auth_type,
            auth_header_name: f.auth_header_name.trim() || 'X-API-Key',
            auth_token: f.auth_token || null,
            headers: parsedHeaders,
            command: f.command.trim() || null,
            args: f.args.trim() || null,
            env: parsedEnv,
          }),
        });
        state.mcpForm = {
          ...state.mcpForm,
          editing: false,
          saving: false,
          name: '',
          url: '',
          auth_token: '',
          headersJson: '',
          command: '',
          args: '',
          envJson: '',
          testResult: null,
        };
        showToast('已保存 MCP 服务配置');
        await loadWorkspaceSection('mcp');
      } catch (err) {
        state.mcpForm.saving = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'mem-add-form') {
      e.preventDefault();
      const content = (state.extModal.memDraft || '').trim();
      if (!content) return;
      try {
        const rec = await api('/api/memories', {
          method: 'POST',
          body: JSON.stringify({
            scope: state.extModal.memScope || 'global',
            category: state.extModal.memCat || 'preference',
            content,
          }),
        });
        state.extModal.memories = [rec, ...state.extModal.memories];
        state.extModal.memDraft = '';
        showToast('已保存持久化记忆');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (e.target.id === 'rework-form' && state.currentRun) {
      e.preventDefault();
      const note = state.reworkNote.trim();
      if (!note) return;
      state.reworkSending = true;
      renderOverlays();
      try {
        await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/followup`, {
          method: 'POST',
          body: JSON.stringify({ message: `【打回重做要求】${note}` }),
        });
        state.reworkSending = false;
        state.reworkOpen = false;
        state.reworkNote = '';
        renderOverlays();
        showToast('已打回 SubAgent 团队重做');
        await refreshAll(state.currentRun.id);
      } catch (err) {
        state.reworkSending = false;
        showToast(err.message);
        renderOverlays();
      }
    }
  });

  window.addEventListener('hashchange', () => {
    const m = (window.location.hash || '').match(/^#\/runs\/([^/]+)/);
    if (m) selectRun(decodeURIComponent(m[1]), { silent: true });
  });

  // 页面卸载/进入 bfcache 时停止 SSE 重连（防"幽灵流"）；回到页面后按需重新接管。
  window.addEventListener('pagehide', () => {
    pageUnloaded = true;
    clearStreamReconnect();
  });
  window.addEventListener('pageshow', () => {
    pageUnloaded = false;
    const rid = state.selectedRunId;
    if (!rid) return;
    // BUG-UI-SYNC-01：不再用 streamRunIsTerminal(cur) 直接 return —— 本地以为已终态时，
    // 后端可能已被 API/CLI 续跑（followup / resume）或重启后继续执行，必须走同步再决定
    // 是否重订阅 SSE。
    syncSelectedRun({ reason: 'pageshow' });
  });

  // 回到标签页 / 窗口获得焦点：立即对齐一次后端状态
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') syncSelectedRun({ reason: 'visibility' });
  });
  window.addEventListener('focus', () => {
    syncSelectedRun({ reason: 'focus' });
  });

  // 低频后台轮询：仅在页面可见且存在选中会话时执行；document.hidden 时跳过避免空转。
  // 轮询只发一条 GET /api/runs/{id} 做轻量比对，有变化才做重活。
  function startSyncPolling() {
    if (state.syncTimer) return;
    state.syncTimer = setInterval(() => {
      if (pageUnloaded || document.hidden) return;
      if (!state.selectedRunId) return;
      syncSelectedRun({ reason: 'poll', light: true });
    }, SYNC_POLL_MS);
  }

  startSyncPolling();
  boot();
})();

/* Multi-JAgent Delivery Control — dependency-free dashboard SPA. */
(() => {
  'use strict';

  const RUN_STATUS = {
    queued: { label: '排队中', tone: 'slate' },
    running: { label: '运行中', tone: 'cyan' },
    completed: { label: '已完成', tone: 'lime' },
    failed: { label: '失败', tone: 'coral' },
    interrupted: { label: '已中断', tone: 'amber' },
    cancelled: { label: '已取消', tone: 'amber' },
  };

  const STAGE_STATUS = {
    pending: { label: '待执行', tone: 'muted' },
    running: { label: '执行中', tone: 'cyan' },
    completed: { label: '已通过', tone: 'green' },
    failed: { label: '未通过', tone: 'coral' },
    interrupted: { label: '已中断', tone: 'amber' },
    cancelled: { label: '已取消', tone: 'amber' },
    blocked: { label: '阻塞', tone: 'coral' },
  };

  const TOOL_LABELS = {
    read_artifact: '读取产物',
    write_artifact: '写入产物',
    read_file: '读取文件',
    write_file: '写入文件',
    list_files: '列出文件',
    run_tests: '执行测试',
    deploy_local: '本地部署',
    finish_stage: '提交交接',
  };

  const EVENT_LABELS = {
    run_created: '创建',
    run_started: '启动',
    run_resumed: '恢复',
    run_resume_queued: '恢复排队',
    run_cancel_requested: '取消请求',
    run_cancelled: '已取消',
    context_compacted: '上下文压缩',
    stage_started: '阶段开始',
    tool_call: '工具',
    stage_completed: '门禁通过',
    stage_failed: '门禁未通过',
    rework_requested: '返工',
    run_failed: '失败',
    run_completed: '完成',
  };

  const ICONS = {
    overview: '<rect x="3" y="3" width="7" height="7" rx="1.6"/><rect x="14" y="3" width="7" height="7" rx="1.6"/><rect x="3" y="14" width="7" height="7" rx="1.6"/><rect x="14" y="14" width="7" height="7" rx="1.6"/>',
    runs: '<path d="M4 6h16M4 12h16M4 18h10"/><circle cx="19" cy="18" r="2.2"/>',
    agents: '<circle cx="9" cy="8" r="3.2"/><path d="M2.8 19c.6-3.1 2.9-4.8 6.2-4.8s5.6 1.7 6.2 4.8"/><path d="M16 5.5a3.1 3.1 0 0 1 0 6M18 14.2c1.9.5 3.1 2 3.5 4.8"/>',
    system: '<path d="M4 7h8M16 7h4M4 17h3M11 17h9"/><circle cx="14" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    'arrow-right': '<path d="M5 12h14M13 6l6 6-6 6"/>',
    'arrow-left': '<path d="M19 12H5M11 6l-6 6 6 6"/>',
    'arrow-up-right': '<path d="M7 17 17 7M8 7h9v9"/>',
    'chevron-right': '<path d="m9 5 7 7-7 7"/>',
    refresh: '<path d="M20 7v5h-5"/><path d="M19.2 12a7.5 7.5 0 1 0-1.6 6.1"/>',
    check: '<path d="m5 12.5 4.3 4.3L19 7"/>',
    'check-circle': '<circle cx="12" cy="12" r="8.5"/><path d="m8 12.2 2.8 2.8L16.2 9.6"/>',
    x: '<path d="m6 6 12 12M18 6 6 18"/>',
    'alert-triangle': '<path d="M12 4 3.5 19h17L12 4Z"/><path d="M12 9.5v4.2M12 16.6v.2"/>',
    'alert-circle': '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.8v4.8M12 16.1v.2"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    file: '<path d="M6 3h8l4 4v14H6V3Z"/><path d="M14 3v5h4M9 13h6M9 17h4"/>',
    braces: '<path d="M8 4c-2 0-2 2-2 3s0 3-2 4c2 1 2 3 2 4s0 4 2 4M16 4c2 0 2 2 2 3s0 3 2 4c-2 1-2 3-2 4s0 4-2 4"/>',
    code: '<path d="m8 7-4 5 4 5M16 7l4 5-4 5M13.5 5l-3 14"/>',
    layout: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 9h18M9 9v11"/>',
    database: '<ellipse cx="12" cy="5.5" rx="7.5" ry="3"/><path d="M4.5 5.5v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6M4.5 11.5v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6"/>',
    shield: '<path d="M12 3 5 6v5.5c0 4.2 2.7 7.2 7 9.5 4.3-2.3 7-5.3 7-9.5V6l-7-3Z"/><path d="m9 12 2.1 2.1L15.2 10"/>',
    copy: '<rect x="8" y="8" width="11" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h2"/>',
    download: '<path d="M12 4v11M7.5 11.5 12 16l4.5-4.5M5 20h14"/>',
    external: '<path d="M14 5h5v5M19 5l-8 8M18 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h4"/>',
    sparkles: '<path d="m12 3 1.6 4.6L18 9.2l-4.4 1.6L12 15.4l-1.6-4.6L6 9.2l4.4-1.6L12 3Z"/><path d="m19 15 .7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7.7-2Z"/>',
    play: '<path d="M7 4.5 19 12 7 19.5v-15Z"/>',
    terminal: '<path d="m5 7 5 5-5 5M12 17h7"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    cpu: '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M9.5 3v4M14.5 3v4M9.5 17v4M14.5 17v4M3 9.5h4M3 14.5h4M17 9.5h4M17 14.5h4"/>',
    layers: '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/>',
    workflow: '<rect x="3" y="4" width="6" height="5" rx="1.2"/><rect x="15" y="15" width="6" height="5" rx="1.2"/><rect x="15" y="4" width="6" height="5" rx="1.2"/><path d="M9 6.5h6M6 9v7a2 2 0 0 0 2 2h7"/>',
    message: '<path d="M4 5h16v11H9l-5 4V5Z"/><path d="M8 9h8M8 12h5"/>',
    bolt: '<path d="m13 2-8 11h6l-1 9 8-11h-6l1-9Z"/>',
    circle: '<circle cx="12" cy="12" r="8.5"/>',
  };

  const state = {
    meta: null,
    metaError: null,
    authRequired: false,
    authError: null,
    runs: [],
    runsLoaded: false,
    runsError: null,
    route: { view: 'overview', runId: null },
    currentRun: null,
    runLoading: false,
    runError: null,
    deployment: null,
    deploymentLoading: false,
    selectedStageId: null,
    selectedStageManual: false,
    runFilter: 'all',
    runQuery: '',
    createOpen: false,
    creating: false,
    createError: null,
    createErrors: {},
    createDraft: { title: '', description: '', target_users: '', constraints: '' },
    artifact: { open: false, loading: false, record: null, error: null, mode: 'source' },
    showToolEvents: false,
    polling: false,
    eventSource: null,
    streamRunId: null,
    eventRefreshTimer: null,
    toastTimer: null,
    lastFocus: null,
  };

  function icon(name, size = 18) {
    const paths = ICONS[name] || ICONS.circle;
    return `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${paths}</svg>`;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => {
      const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
      return map[character];
    });
  }

  function safeColor(value, fallback = '#2f6f5e') {
    return /^#[0-9a-fA-F]{3,8}$/.test(String(value || '')) ? value : fallback;
  }

  async function api(path, options = {}) {
    let response;
    try {
      response = await fetch(path, {
        ...options,
        headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      });
    } catch (error) {
      throw new Error('无法连接到控制台服务，请确认后端进程仍在运行');
    }
    let payload = null;
    try {
      payload = await response.json();
    } catch (error) {
      payload = null;
    }
    if (!response.ok) {
      let message = response.status >= 500 ? '服务暂时不可用，请稍后重试' : '请求未能完成';
      if (payload && typeof payload.detail === 'string') message = payload.detail;
      else if (payload && Array.isArray(payload.detail)) message = '提交的内容未通过校验，请检查填写内容';
      const failure = new Error(message);
      failure.status = response.status;
      throw failure;
    }
    return payload;
  }

  // ------------------------------------------------------------------ formatting
  function parseDate(iso) {
    const value = new Date(iso || '');
    return Number.isNaN(value.getTime()) ? null : value;
  }

  function relativeTime(iso) {
    const date = parseDate(iso);
    if (!date) return '—';
    const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
    if (seconds < 60) return '刚刚';
    if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
    if (seconds < 86400 * 7) return `${Math.floor(seconds / 86400)} 天前`;
    return new Intl.DateTimeFormat('zh-CN', { month: 'short', day: 'numeric' }).format(date);
  }

  function fullTime(iso) {
    const date = parseDate(iso);
    if (!date) return '—';
    return new Intl.DateTimeFormat('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(date);
  }

  function shortDate(iso) {
    const date = parseDate(iso);
    if (!date) return '—';
    return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
  }

  function timeTag(iso, mode = 'relative') {
    return `<time datetime="${escapeHtml(iso)}" title="${escapeHtml(fullTime(iso))}">${escapeHtml(mode === 'full' ? fullTime(iso) : relativeTime(iso))}</time>`;
  }

  function formatDuration(startIso, endIso) {
    const start = parseDate(startIso);
    const end = parseDate(endIso);
    if (!start || !end) return '—';
    const seconds = Math.max(0, (end.getTime() - start.getTime()) / 1000);
    if (seconds < 60) return `${seconds.toFixed(1)} 秒`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)} 分 ${Math.round(seconds % 60)} 秒`;
    return `${Math.floor(seconds / 3600)} 小时 ${Math.floor((seconds % 3600) / 60)} 分`;
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / 1024 / 1024).toFixed(2)} MB`;
  }

  function formatNumber(value) {
    return new Intl.NumberFormat('zh-CN').format(Number(value) || 0);
  }

  function formatCompact(value) {
    const number = Number(value) || 0;
    if (number >= 1_000_000) return `${(number / 1_000_000).toFixed(1)}M`;
    if (number >= 10_000) return `${(number / 1000).toFixed(1)}K`;
    return formatNumber(number);
  }

  function todayLabel() {
    return new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date());
  }

  function isActive(run) {
    return Boolean(run && (run.status === 'running' || run.status === 'queued'));
  }

  function stageMeta(stageId) {
    return (state.meta?.stages || []).find((stage) => stage.id === stageId) || { id: stageId, name: stageId, agent_name: '', monogram: '--', accent: '#2f6f5e', tools: [], mission: '', deliverables: [] };
  }

  function providerInfo() {
    const provider = state.meta?.provider;
    if (!provider) return { label: '读取中', tone: 'muted', name: 'Provider', detail: '—' };
    if (provider.provider === 'demo') {
      return { label: '离线回放', tone: 'lime', name: 'Demo Provider', detail: provider.model };
    }
    return {
      label: provider.api_key_configured ? 'LLM 已配置' : 'LLM 待配置',
      tone: provider.api_key_configured ? 'cyan' : 'amber',
      name: 'OpenAI Compatible',
      detail: provider.model,
    };
  }

  function statusPill(status) {
    const meta = RUN_STATUS[status] || { label: status, tone: 'muted' };
    return `<span class="status-pill tone-${meta.tone}"><span class="status-dot"></span>${escapeHtml(meta.label)}</span>`;
  }

  function stageStatusPill(status) {
    const meta = STAGE_STATUS[status] || { label: status, tone: 'muted' };
    return `<span class="stage-status tone-${meta.tone}"><span class="status-dot"></span>${escapeHtml(meta.label)}</span>`;
  }

  // ---------------------------------------------------------------------- routing
  function parseRoute() {
    const raw = window.location.hash.replace(/^#\/?/, '').split('?')[0];
    const parts = raw.split('/').filter(Boolean).map((part) => {
      try {
        return decodeURIComponent(part);
      } catch (error) {
        return part;
      }
    });
    if (parts[0] === 'runs' && parts[1]) return { view: 'run', runId: parts[1] };
    if (['runs', 'agents', 'system'].includes(parts[0])) return { view: parts[0], runId: null };
    return { view: 'overview', runId: null };
  }

  function navigate(hash) {
    if (window.location.hash === hash) {
      onRouteChange();
    } else {
      window.location.hash = hash;
    }
  }

  function onRouteChange() {
    const next = parseRoute();
    closeRunEventStream();
    state.route = next;
    window.scrollTo(0, 0);
    state.currentRun = null;
    state.runError = null;
    state.selectedStageId = null;
    state.selectedStageManual = false;
    state.deployment = null;
    state.createOpen = false;
    state.artifact = { open: false, loading: false, record: null, error: null, mode: 'source' };
    state.showToolEvents = false;
    syncScrollLock();
    renderChrome();
    renderOverlays();
    loadRouteData();
  }

  async function loadRouteData() {
    if (state.route.view === 'run') {
      const runId = state.route.runId;
      if (state.currentRun?.id !== runId) {
        state.currentRun = null;
        state.runLoading = true;
        state.selectedStageId = null;
        state.selectedStageManual = false;
        renderMain();
      }
      await loadRun(runId);
    } else if (state.route.view === 'runs') {
      renderMain();
      if (!state.runsLoaded) await refreshRuns();
      renderMain();
    } else {
      renderMain();
    }
  }

  // ------------------------------------------------------------------ data loading
  async function refreshMeta({ silent = false } = {}) {
    try {
      const meta = await api('/api/meta');
      state.meta = meta;
      state.metaError = null;
      state.authRequired = false;
      state.authError = null;
    } catch (error) {
      if (error.status === 401) state.authRequired = true;
      if (!silent) state.metaError = error.message;
      if (silent) state.metaError = error.message;
    }
    renderChrome();
  }

  async function refreshRuns({ silent = false } = {}) {
    try {
      const runs = await api('/api/runs?limit=100');
      state.runs = Array.isArray(runs) ? runs : [];
      state.runsLoaded = true;
      state.runsError = null;
    } catch (error) {
      if (error.status === 401) state.authRequired = true;
      state.runsError = error.message;
      if (!silent) state.runsLoaded = true;
    }
    if (state.route.view === 'runs') {
      const slot = document.getElementById('runs-results');
      if (slot) updateRunsResultsArea();
    }
  }

  function autoSelectStage(run) {
    if (!run) return null;
    const stages = run.stages || [];
    const running = stages.find((stage) => ['running', 'interrupted', 'cancelled'].includes(stage.status));
    if (running) return running.stage_id;
    const failed = stages.find((stage) => stage.status === 'failed' || stage.status === 'blocked');
    if (failed) return failed.stage_id;
    const current = stages.find((stage) => stage.stage_id === run.current_stage && stage.status !== 'pending');
    if (current) return current.stage_id;
    const completed = [...stages].reverse().find((stage) => stage.status === 'completed');
    if (completed) return completed.stage_id;
    return stages[0]?.stage_id || null;
  }

  async function loadRun(runId) {
    state.runLoading = true;
    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}`);
      if (state.route.view !== 'run' || state.route.runId !== runId) return;
      state.currentRun = run;
      state.runError = null;
      state.deployment = null;
      syncRunEventStream(runId, run);
      if (!state.selectedStageManual || !run.stages?.some((stage) => stage.stage_id === state.selectedStageId)) {
        state.selectedStageId = autoSelectStage(run);
      }
      state.runLoading = false;
      renderMain();
      renderChrome();
      if (run.status === 'completed') await loadDeploymentForRun(run);
      if (state.route.view === 'run' && state.route.runId === runId) renderMain();
    } catch (error) {
      if (state.route.view !== 'run' || state.route.runId !== runId) return;
      state.runLoading = false;
      state.runError = error.message;
      state.currentRun = null;
      renderMain();
    }
  }

  async function loadDeploymentForRun(run) {
    const artifact = (run.artifacts || []).find((item) => item.stage_id === 'devops' && item.name === 'deployment.json');
    state.deploymentLoading = true;
    if (!artifact) {
      state.deployment = null;
      state.deploymentLoading = false;
      return;
    }
    try {
      const record = await api(`/api/artifacts/${artifact.id}`);
      let parsed = null;
      try {
        parsed = JSON.parse(record.content);
      } catch (error) {
        parsed = null;
      }
      if (state.currentRun?.id === run.id) state.deployment = parsed;
    } catch (error) {
      if (state.currentRun?.id === run.id) state.deployment = { status: 'unavailable', error: error.message };
    } finally {
      state.deploymentLoading = false;
    }
  }

  function closeRunEventStream(clearRefresh = true) {
    if (state.eventSource) {
      try {
        state.eventSource.close();
      } catch (error) {
        // already closed
      }
      state.eventSource = null;
    }
    state.streamRunId = null;
    if (clearRefresh && state.eventRefreshTimer) {
      window.clearTimeout(state.eventRefreshTimer);
      state.eventRefreshTimer = null;
    }
  }

  function scheduleStreamRefresh(runId) {
    if (state.eventRefreshTimer) return;
    state.eventRefreshTimer = window.setTimeout(async () => {
      state.eventRefreshTimer = null;
      if (state.route.view !== 'run' || state.route.runId !== runId || state.createOpen) return;
      await loadRun(runId);
      await refreshRuns({ silent: true });
      if (state.route.view === 'run' && state.route.runId === runId) renderChrome();
    }, 180);
  }

  function syncRunEventStream(runId, run) {
    if (state.route.view !== 'run' || !isActive(run) || typeof EventSource === 'undefined') {
      closeRunEventStream();
      return;
    }
    if (state.eventSource && state.streamRunId === runId) return;
    closeRunEventStream();
    try {
      const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events/stream?after=0`);
      state.eventSource = source;
      state.streamRunId = runId;
      source.onmessage = () => scheduleStreamRefresh(runId);
      source.addEventListener('stream_end', () => {
        closeRunEventStream(false);
        scheduleStreamRefresh(runId);
      });
      source.onerror = () => {
        // EventSource reconnects automatically; polling remains the fallback.
      };
    } catch (error) {
      state.eventSource = null;
      state.streamRunId = null;
    }
  }

  function isUserTyping() {
    const active = document.activeElement;
    return Boolean(active && ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName));
  }

  async function pollTick() {
    if (state.polling || document.hidden || state.createOpen || state.creating || isUserTyping()) return;
    const currentActive = Boolean(state.currentRun && isActive(state.currentRun));
    const anyActive = state.runs.some(isActive) || currentActive;
    if (!anyActive) return;
    state.polling = true;
    try {
      if (state.route.view === 'run' && state.route.runId) {
        const wasActive = currentActive;
        await loadRun(state.route.runId);
        await refreshRuns({ silent: true });
        if (wasActive && state.currentRun && !isActive(state.currentRun)) await refreshMeta({ silent: true });
        if (state.route.view === 'run') renderChrome();
      } else {
        const hadActive = state.runs.some(isActive);
        await refreshRuns({ silent: true });
        if (hadActive && !state.runs.some(isActive)) await refreshMeta({ silent: true });
        if (!state.createOpen && !state.artifact.open) {
          if (state.route.view === 'runs' && isUserTyping()) return;
          renderChrome();
          renderMain();
        }
      }
    } catch (error) {
      // Polling is best-effort; the next user action surfaces errors.
    } finally {
      state.polling = false;
    }
  }

  // ------------------------------------------------------------------------ shell
  function renderShell() {
    const root = document.getElementById('app');
    if (!root) return;
    root.innerHTML = `
      <aside class="sidebar" aria-label="主导航">
        <a class="brand" href="#/overview" aria-label="Multi-JAgent 总览">
          <span class="brand-mark">${icon('workflow', 25)}</span>
          <span class="brand-text"><strong>Multi<span>·J</span></strong><small>AGENT DELIVERY CONTROL</small></span>
        </a>
        <div class="side-workspace">
          <span class="side-workspace-index">HQ / 01</span>
          <div><strong>交付指挥台</strong><span>本地自治 · 审计留痕</span></div>
        </div>
        <nav class="side-nav" aria-label="控制台导航">
          <p class="side-label">CONTROL ROOM</p>
          <a class="nav-item" data-nav="overview" href="#/overview">${icon('overview', 19)}<span>总览</span><span class="nav-index">01</span></a>
          <a class="nav-item" data-nav="runs" href="#/runs">${icon('runs', 19)}<span>交付运行</span><span class="nav-index">02</span></a>
          <a class="nav-item" data-nav="agents" href="#/agents">${icon('agents', 19)}<span>角色矩阵</span><span class="nav-index">03</span></a>
          <a class="nav-item" data-nav="system" href="#/system">${icon('system', 19)}<span>系统配置</span><span class="nav-index">04</span></a>
        </nav>
        <div class="side-spacer"></div>
        <div class="side-provider" id="side-provider"></div>
        <div class="side-foot">
          <span>Multi-JAgent <b id="side-version">v2.0</b></span>
          <a href="/api/docs" target="_blank" rel="noopener">API Docs ${icon('arrow-up-right', 12)}</a>
        </div>
      </aside>
      <div class="main-frame">
        <header class="topbar">
          <div class="topbar-context"><span class="topbar-kicker">CONSOLE</span><span class="crumb-sep">/</span><span id="topbar-crumb">总览</span></div>
          <div class="topbar-actions">
            <span class="conn-status" id="conn-status"><i></i>系统在线</span>
            <a class="topbar-link" href="/api/docs" target="_blank" rel="noopener">${icon('code', 15)} API</a>
            <button class="btn btn-primary btn-top" type="button" data-action="new-run">${icon('plus', 17)}<span>发起新交付</span></button>
          </div>
        </header>
        <main id="main-content" class="main-content" tabindex="-1"></main>
        <footer class="app-footer">
          <span>Multi-JAgent · 把交付变成一条可验证的流水线</span>
          <span class="footer-mono">SEVEN SPECIALISTS · ONE AUDIT TRAIL</span>
        </footer>
      </div>`;
  }

  function renderChrome() {
    const viewKey = state.route.view === 'run' ? 'runs' : state.route.view;
    document.querySelectorAll('[data-nav]').forEach((element) => {
      const active = element.dataset.nav === viewKey;
      element.classList.toggle('active', active);
      if (active) element.setAttribute('aria-current', 'page');
      else element.removeAttribute('aria-current');
    });
    const provider = providerInfo();
    const sideProvider = document.getElementById('side-provider');
    if (sideProvider) {
      sideProvider.innerHTML = `
        <div class="side-provider-head"><span>运行引擎</span><span class="side-provider-tag tone-${provider.tone}"><i></i>${escapeHtml(provider.label)}</span></div>
        <strong>${escapeHtml(provider.name)}</strong>
        <p>${escapeHtml(provider.detail)}</p>
        <a href="#/system">引擎与连接配置 ${icon('arrow-right', 13)}</a>`;
    }
    const crumb = document.getElementById('topbar-crumb');
    const version = document.getElementById('side-version');
    if (version) version.textContent = `v${state.meta?.version || '2.0'}`;
    if (crumb) {
      crumb.textContent = state.route.view === 'run' ? (state.currentRun?.title || '运行详情') : state.route.view === 'runs' ? '交付运行' : state.route.view === 'agents' ? '角色矩阵' : state.route.view === 'system' ? '系统配置' : '总览';
    }
    const conn = document.getElementById('conn-status');
    if (conn) {
      const offline = Boolean(state.metaError || state.runsError);
      conn.classList.toggle('offline', offline);
      conn.innerHTML = `<i></i>${offline ? '连接异常' : '系统在线'}`;
    }
    const titles = { overview: '总览', runs: '交付运行', run: '运行详情', agents: '角色矩阵', system: '系统配置' };
    const base = state.route.view === 'run' && state.currentRun ? `${state.currentRun.title} · ${state.currentRun.id}` : titles[state.route.view] || '总览';
    document.title = `${base} · Multi-JAgent`;
  }

  function renderMain() {
    const main = document.getElementById('main-content');
    if (!main) return;
    if (state.authRequired) {
      main.innerHTML = renderAuthGate();
      return;
    }
    if (!state.meta) {
      main.innerHTML = state.metaError ? renderFatalError(state.metaError) : renderLoadingPage();
      return;
    }
    if (state.route.view === 'overview') main.innerHTML = renderOverviewPage();
    else if (state.route.view === 'runs') main.innerHTML = renderRunsPage();
    else if (state.route.view === 'run') main.innerHTML = renderRunPage();
    else if (state.route.view === 'agents') main.innerHTML = renderAgentsPage();
    else main.innerHTML = renderSystemPage();
  }

  function renderLoadingPage() {
    return `
      <div class="page-loading">
        <span class="skeleton skeleton-line short"></span>
        <span class="skeleton skeleton-heading"></span>
        <span class="skeleton skeleton-line"></span>
        <div class="skeleton-grid">${[0, 1, 2, 3].map(() => `<div class="skeleton-card"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-value"></span><span class="skeleton skeleton-line"></span></div>`).join('')}</div>
      </div>`;
  }

  function renderFatalError(message) {
    return `
      <section class="state-panel error-panel" role="alert">
        <span class="state-icon">${icon('alert-triangle', 26)}</span>
        <h2>控制台暂时无法读取数据</h2>
        <p>${escapeHtml(message || '未知错误')}</p>
        <button class="btn btn-primary" type="button" data-action="retry-all">${icon('refresh', 16)} 重新连接</button>
      </section>`;
  }

  function renderAuthGate() {
    return `
      <section class="auth-gate">
        <div class="auth-card">
          <span class="auth-mark">${icon('lock', 26)}</span>
          <p class="eyebrow">ACCESS CONTROL</p>
          <h1>这个控制台受访问令牌保护<span class="heading-dot">.</span></h1>
          <p class="auth-copy">请输入 <code>MULTIJ_ACCESS_TOKEN</code> 以查看交付运行、证据产物与部署实例。登录会在当前浏览器写入一个 HttpOnly、SameSite=Strict 的会话 Cookie，不会进入运行记录或审计日志。</p>
          <form id="auth-form" class="auth-form" novalidate>
            <label for="auth-token">访问令牌</label>
            <input id="auth-token" name="token" type="password" autocomplete="current-password" placeholder="输入控制台访问令牌" maxlength="1024" aria-describedby="auth-error" />
            <p class="field-error" id="auth-error" role="alert">${escapeHtml(state.authError || '')}</p>
            <button class="btn btn-primary btn-block" type="submit" id="auth-submit">${icon('arrow-right', 16)} 进入交付指挥台</button>
          </form>
          <p class="auth-foot">${icon('shield', 13)} 令牌由服务端环境变量配置，本页面不会回显或保存到数据库。</p>
        </div>
      </section>`;
  }

  // ---------------------------------------------------------------------- overview
  function deriveStageStatuses(run) {
    if (run.stages?.length) return run.stages.map((stage) => stage.status);
    const statuses = [];
    for (let index = 0; index < 7; index += 1) {
      if (index < (run.completed_stages || 0)) statuses.push('completed');
      else if (run.status === 'completed') statuses.push('completed');
      else if (index === (run.completed_stages || 0) && run.status === 'failed') statuses.push('failed');
      else if (index === (run.completed_stages || 0) && run.status === 'interrupted') statuses.push('interrupted');
      else if (index === (run.completed_stages || 0) && run.status === 'cancelled') statuses.push('cancelled');
      else if (index === (run.completed_stages || 0) && run.status === 'running') statuses.push('running');
      else statuses.push('pending');
    }
    return statuses;
  }

  function pipelineSegments(run, titled = true) {
    const statuses = deriveStageStatuses(run);
    return `<span class="pipeline-segments" aria-label="流水线进度">${statuses.map((status, index) => {
      const meta = stageMeta((state.meta?.stages || [])[index]?.id || '');
      const title = titled ? ` title="${escapeHtml(meta.name)}：${escapeHtml(STAGE_STATUS[status]?.label || status)}"` : '';
      return `<span class="pipe-seg pipe-${escapeHtml(status)}"${title}></span>`;
    }).join('')}</span>`;
  }

  function renderHero(stats) {
    const latest = state.runs[0];
    const hasRuns = state.runs.length > 0;
    return `
      <section class="hero">
        <div class="hero-grid" aria-hidden="true"></div>
        <div class="hero-copy">
          <p class="eyebrow hero-eyebrow"><span></span>${escapeHtml(todayLabel())} · DELIVERY CONTROL</p>
          <h1>把想法，<em>交付成真</em><span class="hero-dot">.</span></h1>
          <p class="hero-lead">七个专家角色在同一条可审计的流水线上协作——从需求到本地部署，每一步都有证据，每一次失败都能被定位和修复。</p>
          <div class="hero-actions">
            <button class="btn btn-lime" type="button" data-action="new-run">${icon('play', 16)} ${state.meta.provider.provider === 'demo' ? '运行示例交付' : '发起一次新交付'}</button>
            ${hasRuns ? `<a class="hero-link" href="#/runs/${escapeHtml(latest.id)}">查看最近交付 ${icon('arrow-right', 15)}</a>` : `<a class="hero-link" href="#/agents">认识七个角色 ${icon('arrow-right', 15)}</a>`}
          </div>
        </div>
        <div class="hero-orbit" aria-label="标准交付路径">
          <div class="orbit-head"><span>STANDARD DELIVERY PATH</span><span>07 STAGES</span></div>
          <div class="orbit-track">
            ${(state.meta.stages || []).map((stage, index) => `
              <div class="orbit-step ${index === 6 ? 'orbit-final' : ''}">
                <span class="orbit-node">${escapeHtml(stage.monogram)}</span>
                <span class="orbit-label">${escapeHtml(stage.id === 'requirements' ? '需求' : stage.id === 'product' ? '产品' : stage.id === 'ui_design' ? 'UI' : stage.id === 'frontend' ? '前端' : stage.id === 'backend' ? '后端' : stage.id === 'qa' ? '测试' : '运维')}</span>
              </div>`).join('<span class="orbit-link" aria-hidden="true"></span>')}
          </div>
          <div class="orbit-foot">
            <span><b>${stats.runs}</b> 次运行</span>
            <span><b>${stats.completed}</b> 次完整交付</span>
            <span><b>${escapeHtml(state.meta.provider.provider === 'demo' ? 'DEMO' : 'LLM')}</b> 引擎</span>
          </div>
        </div>
      </section>`;
  }

  function renderMetricCards(stats) {
    const totalTokens = (stats.input_tokens || 0) + (stats.output_tokens || 0);
    const cards = [
      { label: '运行总数', value: formatNumber(stats.runs), icon: 'layers', tone: 'paper', foot: `${stats.completed} 次完成 · ${stats.failed} 次失败`, code: 'RUNS' },
      { label: '成功交付率', value: stats.runs ? `${stats.success_rate}%` : '—', icon: 'check-circle', tone: 'cyan', foot: stats.runs ? '已完成运行 / 全部运行' : '等待第一次交付', code: 'RATE' },
      { label: '证据产物', value: formatNumber(stats.artifacts), icon: 'file', tone: 'amber', foot: '文档、测试报告与部署记录', code: 'EVIDENCE' },
      { label: 'Token 消耗', value: totalTokens ? formatCompact(totalTokens) : '0', icon: 'cpu', tone: 'lime', foot: totalTokens ? `输入 ${formatCompact(stats.input_tokens)} · 输出 ${formatCompact(stats.output_tokens)}` : state.meta.provider.provider === 'demo' ? '离线回放，不消耗 Token' : '供应商尚未返回用量', code: 'TOKENS' },
    ];
    return `<div class="metric-grid">${cards.map((card) => `
      <article class="metric-card tone-${card.tone}">
        <div class="metric-top"><span class="metric-label">${card.label}</span><span class="metric-icon">${icon(card.icon, 18)}</span></div>
        <strong class="metric-value">${escapeHtml(card.value)}</strong>
        <div class="metric-foot"><span>${escapeHtml(card.foot)}</span><span class="metric-code">${card.code}</span></div>
      </article>`).join('')}</div>`;
  }

  function renderRecentRuns() {
    if (!state.runsLoaded) {
      return `<div class="run-list">${[0, 1, 2].map(() => `<div class="run-skeleton"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-line"></span><span class="skeleton skeleton-line short"></span></div>`).join('')}</div>`;
    }
    if (state.runsError && !state.runs.length) {
      return `<div class="inline-state error-inline"><span class="state-icon">${icon('alert-triangle', 22)}</span><div><strong>运行列表加载失败</strong><p>${escapeHtml(state.runsError)}</p></div><button class="btn btn-secondary btn-small" type="button" data-action="retry-runs">${icon('refresh', 14)} 重试</button></div>`;
    }
    if (!state.runs.length) {
      return `
        <div class="empty-state">
          <span class="state-icon">${icon('sparkles', 24)}</span>
          <h3>还没有交付记录</h3>
          <p>用内置 DeskFlow 示例跑通一次完整流水线。它会执行真实的角色交接、pytest 与本地部署。</p>
          <button class="btn btn-primary" type="button" data-action="new-run">${icon('play', 15)} 运行示例交付</button>
          <code class="empty-command">python -m multijagent run --demo</code>
        </div>`;
    }
    return `<div class="run-list">${state.runs.slice(0, 5).map((run) => `
      <a class="run-card" href="#/runs/${escapeHtml(run.id)}">
        <div class="run-card-main">
          <div class="run-card-top"><span class="run-id">${escapeHtml(run.id)}</span>${statusPill(run.status)}</div>
          <h3>${escapeHtml(run.title)}</h3>
          <div class="run-card-meta"><span>${icon('layers', 13)} ${run.completed_stages || 0}/7 阶段</span><span>${icon('file', 13)} ${run.artifact_count || 0} 产物</span><span>${icon('cpu', 13)} ${escapeHtml(run.provider === 'demo' ? 'Demo Replay' : run.model)}</span></div>
        </div>
        <div class="run-card-side">
          ${pipelineSegments(run)}
          <span class="run-card-time">${timeTag(run.updated_at)}</span>
          <span class="round-arrow">${icon('arrow-up-right', 16)}</span>
        </div>
      </a>`).join('')}</div>`;
  }

  function renderQuickStart() {
    const demo = state.meta.provider.provider === 'demo';
    if (demo) {
      const brief = state.meta.demo_brief;
      return `
        <section class="panel quick-panel">
          <header class="panel-head">
            <div><p class="eyebrow">START A DELIVERY</p><h2>从一条需求开始</h2></div>
            <span class="demo-stamp">DEMO READY</span>
          </header>
          <div class="preset-card">
            <div class="preset-kicker"><span class="preset-dot"></span>内置示例 · ${escapeHtml(brief.preset || 'deskflow')}</div>
            <h3>${escapeHtml(brief.title)}</h3>
            <p>${escapeHtml(brief.description)}</p>
            <div class="preset-tags"><span>7 个角色</span><span>真实 pytest</span><span>本地部署</span><span>约 15 秒</span></div>
          </div>
          <button class="btn btn-primary btn-block" type="button" data-action="new-run">${icon('play', 16)} 运行示例交付</button>
          <p class="panel-hint">当前使用离线回放引擎，无需 API Key。要交付任意需求，请在 <code>.env</code> 中切换到 OpenAI 兼容 Provider 后重启控制台。</p>
        </section>`;
    }
    return `
      <section class="panel quick-panel">
        <header class="panel-head">
          <div><p class="eyebrow">START A DELIVERY</p><h2>从一条需求开始</h2></div>
          <span class="demo-stamp live">LLM READY</span>
        </header>
        <div class="preset-card live-preset">
          <div class="preset-kicker"><span class="preset-dot"></span>真实模型 · ${escapeHtml(state.meta.provider.model)}</div>
          <h3>描述你要交付的产品</h3>
          <p>系统会依次经过需求、产品、UI、前端、后端、测试与运维七个阶段；每个阶段由独立门禁验证，测试失败会自动退回对应角色返工。</p>
          <div class="preset-tags"><span>任意业务需求</span><span>工具调用</span><span>自动返工</span><span>本地部署</span></div>
        </div>
        <button class="btn btn-primary btn-block" type="button" data-action="new-run">${icon('plus', 16)} 填写需求并启动</button>
        <p class="panel-hint">真实模型会产生 Token 用量，消耗取决于供应商定价与任务复杂度。密钥仅保存在服务端环境变量中。</p>
      </section>`;
  }

  function renderCrewPanel() {
    const stages = state.meta.stages || [];
    return `
      <section class="panel crew-panel">
        <header class="panel-head">
          <div><p class="eyebrow">THE CREW</p><h2>七个角色，一条链</h2></div>
          <a class="text-link" href="#/agents">角色矩阵 ${icon('arrow-right', 14)}</a>
        </header>
        <div class="crew-grid">
          ${stages.map((stage) => `
            <a class="crew-item" href="#/agents" title="${escapeHtml(stage.mission)}">
              <span class="crew-mono" style="--accent:${safeColor(stage.accent)}">${escapeHtml(stage.monogram)}</span>
              <span><strong>${escapeHtml(stage.name)}</strong><small>${escapeHtml(stage.agent_name)}</small></span>
            </a>`).join('')}
        </div>
        <div class="crew-note"><span class="pulse-dot"></span>职责隔离 · 工具最小权限 · 上下游以产物交接</div>
      </section>`;
  }

  function renderOverviewPage() {
    const stats = state.meta.stats;
    const latest = state.runs[0];
    return `
      ${renderHero(stats)}
      ${renderMetricCards(stats)}
      <div class="overview-grid">
        <div class="overview-left">
          <section class="panel recent-panel">
            <header class="panel-head">
              <div><p class="eyebrow">RECENT DELIVERIES</p><h2>最近交付</h2></div>
              <a class="text-link" href="#/runs">全部运行 (${stats.runs}) ${icon('arrow-right', 14)}</a>
            </header>
            ${renderRecentRuns()}
          </section>
          ${latest ? renderLatestStrip(latest) : ''}
          ${renderAssurancePanel()}
        </div>
        <aside class="overview-right">
          ${renderQuickStart()}
          ${renderCrewPanel()}
        </aside>
      </div>`;
  }

  function renderLatestStrip(run) {
    return `
      <section class="latest-strip">
        <div class="latest-strip-icon">${icon('terminal', 20)}</div>
        <div><span class="eyebrow">LATEST HANDOFF</span><p><strong>${escapeHtml(run.title)}</strong> · ${escapeHtml(run.id)} 当前${escapeHtml(RUN_STATUS[run.status]?.label || run.status)}，共落盘 ${run.artifact_count || 0} 个证据产物。</p></div>
        <a class="text-link" href="#/runs/${escapeHtml(run.id)}">打开运行 ${icon('arrow-right', 14)}</a>
      </section>`;
  }

  function renderAssurancePanel() {
    const items = [
      { icon: 'shield', title: '独立门禁', text: '通过与否由产物、语法、JUnit 与部署记录决定，不采信模型自述。' },
      { icon: 'refresh', title: '有界返工', text: '测试失败按责任阶段退回并作废下游，预算耗尽就如实失败。' },
      { icon: 'terminal', title: '真实执行', text: 'pytest 在隔离数据库子进程中运行，运维实例真实启动并接受健康冒烟。' },
      { icon: 'database', title: '全程留痕', text: '产物版本、阶段尝试、工具调用与事件写入 SQLite；可取消、恢复并导出交付包。' },
    ];
    return `
      <section class="panel assurance-panel">
        <header class="panel-head">
          <div><p class="eyebrow">WHY IT CAN BE TRUSTED</p><h2>交付护栏</h2></div>
          <span class="assurance-note">${icon('shield', 14)} 确定性验证，而非口头承诺</span>
        </header>
        <div class="assurance-grid">
          ${items.map((item) => `<div class="assurance-item"><span class="assurance-icon">${icon(item.icon, 17)}</span><div><strong>${item.title}</strong><p>${item.text}</p></div></div>`).join('')}
        </div>
      </section>`;
  }

  // -------------------------------------------------------------------------- runs
  const RUN_FILTERS = [
    { key: 'all', label: '全部' },
    { key: 'active', label: '进行中' },
    { key: 'completed', label: '已完成' },
    { key: 'failed', label: '失败 / 中断 / 取消' },
  ];

  const STARTER_BRIEFS = [
    {
      id: 'okr',
      label: '团队 OKR 看板',
      brief: {
        title: '团队 OKR 跟踪看板',
        description: '为 20–50 人的产品团队做一个轻量的 OKR 跟踪看板：按季度维护目标与关键结果，给关键结果录入进度和信心指数，按负责人筛选，在总览里看到整体健康度。界面清爽、重点突出，数据保存在本机。',
        target_users: ['团队负责人', '团队成员'],
        constraints: ['数据本地持久化', '无需外部账号或第三方服务', '桌面端优先并适配手机'],
      },
    },
    {
      id: 'visits',
      label: '客户拜访跟进',
      brief: {
        title: '客户拜访记录与跟进台',
        description: '为销售团队做一个客户拜访记录与跟进工具：录入客户、拜访纪要和下一步行动，支持按负责人和跟进状态筛选，在首页看到本周待跟进事项与逾期提醒，所有数据本地保存。',
        target_users: ['销售代表', '销售经理'],
        constraints: ['数据本地保存', '不接入 CRM 或外部消息服务', '核心操作在三次点击内完成'],
      },
    },
    {
      id: 'events',
      label: '内部活动报名',
      brief: {
        title: '内部活动报名与签到',
        description: '为行政团队做一个内部活动报名系统：发布活动（时间、地点、名额、简介），员工填写姓名和部门报名，支持取消报名；组织者可以查看报名名单、剩余名额并标记已签到。数据本地持久化，界面温暖专业。',
        target_users: ['行政组织者', '企业员工'],
        constraints: ['不需要真实邮件或短信通知', '数据本地保存', '支持手机浏览器'],
      },
    },
  ];

  function runFilterGroup(status) {
    if (status === 'queued' || status === 'running') return 'active';
    if (status === 'completed') return 'completed';
    return 'failed';
  }

  function filteredRuns() {
    const query = state.runQuery.trim().toLowerCase();
    return state.runs.filter((run) => {
      if (state.runFilter !== 'all' && runFilterGroup(run.status) !== state.runFilter) return false;
      if (!query) return true;
      return `${run.title} ${run.id} ${run.provider} ${run.model}`.toLowerCase().includes(query);
    });
  }

  function renderRunsResults() {
    if (!state.runsLoaded) {
      return `<div class="table-skeleton">${[0, 1, 2, 3].map(() => '<div class="table-skeleton-row"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-line"></span><span class="skeleton skeleton-line short"></span></div>').join('')}</div>`;
    }
    if (state.runsError && !state.runs.length) {
      return `<div class="inline-state error-inline"><span class="state-icon">${icon('alert-triangle', 22)}</span><div><strong>运行列表加载失败</strong><p>${escapeHtml(state.runsError)}</p></div><button class="btn btn-secondary btn-small" type="button" data-action="retry-runs">${icon('refresh', 14)} 重试</button></div>`;
    }
    const runs = filteredRuns();
    if (!runs.length) {
      if (!state.runs.length) {
        return `<div class="empty-state"><span class="state-icon">${icon('layers', 25)}</span><h3>还没有交付运行</h3><p>启动一次示例交付，观察七个角色如何把一条需求变成可访问的应用。</p><button class="btn btn-primary" type="button" data-action="new-run">${icon('play', 15)} 运行示例交付</button></div>`;
      }
      return `<div class="empty-state compact"><span class="state-icon">${icon('search', 24)}</span><h3>没有匹配的运行</h3><p>换一个关键词，或者清除状态与搜索筛选。</p><button class="btn btn-secondary" type="button" data-action="clear-run-filters">清除筛选</button></div>`;
    }
    return `
      <div class="runs-table-wrap">
        <table class="runs-table">
          <caption class="sr-only">Multi-JAgent 交付运行列表</caption>
          <thead><tr><th scope="col">运行 / 需求</th><th scope="col">状态</th><th scope="col">流水线</th><th scope="col">证据</th><th scope="col">引擎</th><th scope="col">更新时间</th><th scope="col"><span class="sr-only">打开</span></th></tr></thead>
          <tbody>
            ${runs.map((run) => `
              <tr class="run-row" data-action="open-run" data-run-id="${escapeHtml(run.id)}" tabindex="0">
                <td class="run-cell-main"><a class="run-title-link" href="#/runs/${escapeHtml(run.id)}">${escapeHtml(run.title)}</a><span class="run-subline"><span class="run-id">${escapeHtml(run.id)}</span><span>${escapeHtml(run.provider === 'demo' ? 'Demo Replay' : 'LLM')}</span></span></td>
                <td>${statusPill(run.status)}</td>
                <td><div class="table-pipeline">${pipelineSegments(run)}<span>${run.completed_stages || 0}/7</span></div></td>
                <td><span class="evidence-count">${icon('file', 14)} ${run.artifact_count || 0}</span></td>
                <td><span class="engine-cell">${escapeHtml(run.provider === 'demo' ? 'scripted' : run.model)}</span></td>
                <td><span class="muted-cell">${timeTag(run.updated_at)}</span></td>
                <td><span class="round-arrow">${icon('arrow-up-right', 15)}</span></td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>`;
  }

  function runsCountText() {
    if (!state.runsLoaded) return '正在读取运行账本…';
    const found = filteredRuns().length;
    return `显示 ${found} / ${state.runs.length} 次运行${state.runFilter !== 'all' || state.runQuery.trim() ? ' · 已应用筛选' : ''}`;
  }

  function updateRunsResultsArea() {
    const slot = document.getElementById('runs-results');
    if (slot) slot.innerHTML = renderRunsResults();
    const count = document.getElementById('runs-count-text');
    if (count) count.textContent = runsCountText();
    const clear = document.getElementById('runs-clear-btn');
    if (clear) clear.hidden = !(state.runFilter !== 'all' || state.runQuery.trim());
  }

  function renderRunsPage() {
    const chips = RUN_FILTERS.map((item) => {
      const count = item.key === 'all' ? state.runs.length : state.runs.filter((run) => runFilterGroup(run.status) === item.key).length;
      return `<button class="filter-chip ${state.runFilter === item.key ? 'active' : ''}" type="button" data-action="filter-runs" data-filter="${item.key}" aria-pressed="${state.runFilter === item.key}">${item.label}<span>${count}</span></button>`;
    }).join('');
    return `
      <section class="page-heading">
        <div><p class="eyebrow"><span></span>RUN LEDGER</p><h1>交付运行<span class="heading-dot">.</span></h1><p class="lead">每一次运行都有阶段、证据与最终去向。失败不会被隐藏，只会被定位。</p></div>
        <button class="btn btn-primary" type="button" data-action="new-run">${icon('plus', 16)} 发起新交付</button>
      </section>
      <div class="runs-toolbar">
        <div class="filter-chips" role="group" aria-label="按状态筛选运行">${chips}</div>
        <div class="runs-tools">
          <label class="search-box" for="runs-search">${icon('search', 16)}<span class="sr-only">搜索运行</span><input id="runs-search" type="search" placeholder="搜索标题、运行编号或模型" maxlength="120" autocomplete="off" value="${escapeHtml(state.runQuery)}" /></label>
          <button class="btn btn-quiet btn-small" type="button" id="runs-clear-btn" data-action="clear-run-filters" ${state.runFilter !== 'all' || state.runQuery.trim() ? '' : 'hidden'}>${icon('x', 14)} 清除筛选</button>
        </div>
      </div>
      <section class="panel runs-panel">
        <div class="runs-panel-head"><span id="runs-count-text">${escapeHtml(runsCountText())}</span><span class="runs-panel-note">${icon('shield', 14)} 阶段状态来自独立门禁，而非模型自述</span></div>
        <div id="runs-results">${renderRunsResults()}</div>
      </section>`;
  }

  // --------------------------------------------------------------------------- run
  function renderRunPage() {
    const run = state.currentRun;
    if (state.runError && !run) {
      return `<section class="state-panel error-panel" role="alert"><span class="state-icon">${icon('alert-triangle', 26)}</span><h2>无法读取这次运行</h2><p>${escapeHtml(state.runError)}</p><div class="state-actions"><button class="btn btn-primary" type="button" data-action="retry-run" data-run-id="${escapeHtml(state.route.runId || '')}">${icon('refresh', 15)} 重试</button><a class="btn btn-secondary" href="#/runs">返回运行列表</a></div></section>`;
    }
    if (!run) return renderLoadingPage();
    const stage = run.stages.find((item) => item.stage_id === state.selectedStageId) || run.stages[0];
    return `
      <a class="back-link" href="#/runs">${icon('arrow-left', 15)} 返回运行列表</a>
      ${renderRunHeading(run)}
      ${renderStepper(run, stage)}
      <div class="run-columns">
        <div class="run-main-col">${renderStageDetail(run, stage)}</div>
        <aside class="run-side-col">
          ${renderDeploymentPanel(run)}
          ${renderFactsPanel(run)}
          ${renderEventsPanel(run)}
        </aside>
      </div>`;
  }

  function renderRunHeading(run) {
    const deploymentUrl = state.deployment?.status === 'healthy' ? deploymentHref(state.deployment.url) : '';
    const actions = [];
    if (run.status === 'completed' && deploymentUrl) {
      actions.push(`<a class="btn btn-primary" href="${escapeHtml(deploymentUrl)}" target="_blank" rel="noopener">打开已部署应用 ${icon('external', 15)}</a>`);
    }
    if (run.status === 'failed' || run.status === 'interrupted') {
      actions.push(`<button class="btn btn-primary" type="button" data-action="resume-run" data-run-id="${escapeHtml(run.id)}">${icon('refresh', 16)} 恢复运行</button>`);
    }
    if (run.status === 'cancelled') {
      actions.push(`<button class="btn btn-primary" type="button" data-action="resume-run" data-run-id="${escapeHtml(run.id)}">${icon('refresh', 16)} 继续运行</button>`);
    }
    if (!isActive(run)) {
      actions.push(`<button class="btn btn-secondary" type="button" data-action="rerun-run" data-run-id="${escapeHtml(run.id)}">${icon('refresh', 15)} 再次运行</button>`);
      actions.push(`<a class="btn btn-ghost btn-small" href="/api/runs/${encodeURIComponent(run.id)}/export" download>${icon('download', 15)} 导出交付包</a>`);
    }
    if (isActive(run)) {
      if (run.cancel_requested) {
        actions.push(`<span class="live-badge cancelling"><span class="spinner"></span>正在安全取消…</span>`);
      } else {
        actions.push(`<button class="btn btn-secondary btn-small" type="button" data-action="cancel-run" data-run-id="${escapeHtml(run.id)}">${icon('x', 14)} 取消运行</button>`);
        actions.push(`<span class="live-badge"><span class="pulse-dot"></span>${escapeHtml(run.status === 'queued' ? '排队中，即将开始' : '正在执行')} · 自动刷新</span>`);
      }
    }
    return `
      <section class="run-heading">
        <div class="run-heading-copy">
          <div class="run-heading-kicker"><span class="mono-chip">${escapeHtml(run.id)}</span>${statusPill(run.status)}<span class="muted-text">更新于 ${timeTag(run.updated_at)}</span></div>
          <h1>${escapeHtml(run.title)}</h1>
          <div class="run-heading-meta"><span>${icon('cpu', 14)} ${escapeHtml(run.provider === 'demo' ? 'Demo Replay' : 'OpenAI Compatible')} · ${escapeHtml(run.model)}</span><span>${icon('clock', 14)} 启动于 ${escapeHtml(fullTime(run.started_at || run.created_at))}</span><span>${icon('file', 14)} ${run.artifacts?.length || 0} 个证据产物</span></div>
        </div>
        <div class="run-actions">${actions.join('')}</div>
      </section>`;
  }

  function renderStepper(run, selectedStage) {
    const completed = run.stages.filter((stage) => stage.status === 'completed').length;
    const percent = Math.round((completed / run.stages.length) * 100);
    return `
      <section class="panel stepper-panel">
        <header class="stepper-head">
          <div><p class="eyebrow">DELIVERY PATH</p><h2>七阶段交付路径</h2></div>
          <div class="stepper-progress"><span><strong>${completed}</strong> / 7 阶段通过</span><span class="stepper-track"><i style="width:${percent}%"></i></span></div>
        </header>
        <div class="stage-stepper" role="tablist" aria-label="交付阶段">
          ${run.stages.map((stage) => {
            const meta = stageMeta(stage.stage_id);
            const selected = selectedStage && stage.stage_id === selectedStage.stage_id;
            return `
              <button class="stage-node ${selected ? 'selected' : ''}" type="button" role="tab" aria-selected="${selected}" data-action="select-stage" data-stage-id="${escapeHtml(stage.stage_id)}">
                <span class="stage-node-top"><span class="stage-order">${String(meta.order || stage.position + 1).padStart(2, '0')}</span><span class="stage-state-icon state-${escapeHtml(stage.status)}">${stage.status === 'completed' ? icon('check', 14) : stage.status === 'failed' || stage.status === 'blocked' ? icon('x', 14) : stage.status === 'running' ? '<span class="spinner"></span>' : meta.monogram}</span></span>
                <strong>${escapeHtml(meta.name)}</strong>
                <span class="stage-node-foot"><span class="stage-status tone-${(STAGE_STATUS[stage.status] || {}).tone || 'muted'}"><i></i>${escapeHtml((STAGE_STATUS[stage.status] || {}).label || stage.status)}</span>${stage.attempt > 1 ? `<span class="attempt-badge">×${stage.attempt}</span>` : ''}</span>
              </button>`;
          }).join('')}
        </div>
      </section>`;
  }

  function renderStageDetail(run, stage) {
    const meta = stageMeta(stage.stage_id);
    const checks = stage.checks || [];
    const artifacts = stage.artifacts || [];
    const passedChecks = checks.filter((check) => check.passed).length;
    const deliverables = meta.deliverables || [];
    return `
      <section class="panel stage-detail" style="--accent:${safeColor(meta.accent)}">
        <header class="stage-detail-head">
          <span class="stage-mono">${escapeHtml(meta.monogram)}</span>
          <div class="stage-detail-title">
            <p class="eyebrow">STAGE ${String(meta.order || stage.position + 1).padStart(2, '0')} / 07 · ${escapeHtml(meta.agent_name || '')}</p>
            <h2>${escapeHtml(meta.name)}</h2>
          </div>
          <div class="stage-detail-state">${stageStatusPill(stage.status)}<span class="attempt-text">第 ${stage.attempt || 0} 次尝试</span></div>
        </header>
        <p class="stage-mission">${escapeHtml(meta.mission || '')}</p>
        ${stage.status === 'pending' ? `
          <div class="stage-waiting"><span class="state-icon">${icon('clock', 20)}</span><div><strong>这一阶段尚未开始</strong><p>上游门禁通过后，编排器会自动把证据交给下一位角色。预计交付：${deliverables.map((item) => `<code>${escapeHtml(item)}</code>`).join(' ')}</p></div></div>` : ''}
        ${stage.summary ? `<div class="narrative-block"><span class="narrative-label">阶段摘要 <em>SUMMARY</em></span><p>${escapeHtml(stage.summary)}</p></div>` : ''}
        ${stage.handoff ? `<blockquote class="handoff-quote"><span class="quote-mark">“</span><div><span class="narrative-label">交给下游 <em>HANDOFF</em></span><p>${escapeHtml(stage.handoff)}</p></div></blockquote>` : ''}
        ${checks.length ? `
          <section class="stage-section">
            <div class="section-heading"><h3>门禁证据</h3><span class="section-count">${passedChecks}/${checks.length} 项通过</span></div>
            <ul class="check-list">
              ${checks.map((check) => `<li class="check-row ${check.passed ? 'passed' : 'failed'}"><span class="check-icon">${check.passed ? icon('check', 13) : icon('x', 12)}</span><div><strong>${escapeHtml(check.label || check.name)}</strong><span>${escapeHtml(check.detail || '')}</span></div></li>`).join('')}
            </ul>
          </section>` : ''}
        <section class="stage-section">
          <div class="section-heading"><h3>证据产物</h3><span class="section-count">${artifacts.length} 个</span></div>
          ${artifacts.length ? `<div class="artifact-grid">${artifacts.map(renderArtifactButton).join('')}</div>` : `<div class="inline-empty"><span class="state-icon">${icon('file', 20)}</span><p>${stage.status === 'pending' ? '阶段开始后，产物会在这里出现。' : '这个阶段还没有落盘的产物。'}</p></div>`}
        </section>
        <footer class="stage-detail-foot">
          <span class="foot-label">工具权限</span>
          <div class="chip-row">${(meta.tools || []).map((tool) => `<span class="tool-chip" title="${escapeHtml(tool)}">${escapeHtml(TOOL_LABELS[tool] || tool)}</span>`).join('')}</div>
        </footer>
      </section>`;
  }

  function artifactKind(name) {
    const extension = String(name || '').split('.').pop().toLowerCase();
    if (extension === 'md') return { label: 'MD', icon: 'file', kind: 'md' };
    if (extension === 'json') return { label: 'JSON', icon: 'braces', kind: 'json' };
    if (extension === 'html') return { label: 'HTML', icon: 'layout', kind: 'html' };
    if (extension === 'css' || extension === 'js') return { label: extension.toUpperCase(), icon: 'code', kind: 'code' };
    return { label: extension.toUpperCase().slice(0, 4) || 'TXT', icon: 'file', kind: 'text' };
  }

  function renderArtifactButton(artifact) {
    const kind = artifactKind(artifact.name);
    return `
      <button class="artifact-card" type="button" data-action="open-artifact" data-artifact-id="${artifact.id}">
        <span class="artifact-type kind-${kind.kind}">${icon(kind.icon, 17)}<small>${kind.label}</small></span>
        <span class="artifact-copy"><strong>${escapeHtml(artifact.title || artifact.name)}</strong><small>${escapeHtml(artifact.name)} · ${formatBytes(artifact.size)}</small></span>
        <span class="artifact-version">v${artifact.version}</span>
        <span class="artifact-arrow">${icon('arrow-up-right', 14)}</span>
      </button>`;
  }

  function deploymentHref(url) {
    try {
      const target = new URL(url);
      const local = ['127.0.0.1', 'localhost', '0.0.0.0'].includes(target.hostname);
      if (local && window.location.hostname && !['127.0.0.1', 'localhost'].includes(window.location.hostname)) {
        target.hostname = window.location.hostname;
      }
      return target.toString();
    } catch (error) {
      return url || '';
    }
  }

  function renderDeploymentPanel(run) {
    const deployment = state.deployment;
    let body = '';
    if (run.status !== 'completed') {
      const failedCopy = run.status === 'failed'
        ? '上游失败后，编排器不会伪造部署记录。恢复并完成后才会生成实例。'
        : run.status === 'cancelled'
          ? '运行已被用户取消；如之前有托管的实例，平台已停止它。继续运行并完成运维阶段后会重新部署。'
          : '当测试门禁通过后，运维角色会启动真实 uvicorn 并完成健康冒烟。';
      const deployTitle = run.status === 'failed' ? '部署尚未发生' : run.status === 'cancelled' ? '已取消，未部署' : isActive(run) ? '等待运维阶段' : '尚未部署';
      body = `<div class="deploy-waiting"><span class="deploy-signal"></span><div><strong>${deployTitle}</strong><p>${failedCopy}</p></div></div>`;
    } else if (state.deploymentLoading) {
      body = `<div class="deploy-loading"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-line"></span><span class="skeleton skeleton-line short"></span></div>`;
    } else if (deployment && deployment.status === 'healthy') {
      const href = deploymentHref(deployment.url);
      const checks = deployment.checks || [];
      body = `
        <div class="deploy-live"><span class="deploy-signal live"></span><div><strong>本地实例在线</strong><p>由运维角色真实启动，健康检查与冒烟均已通过。</p></div></div>
        <a class="deploy-url" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(deployment.url)} ${icon('external', 14)}</a>
        <div class="deploy-facts"><div><span>PORT</span><strong>${escapeHtml(deployment.port)}</strong></div><div><span>PID</span><strong>${escapeHtml(deployment.pid)}</strong></div><div><span>SMOKE</span><strong>${checks.filter((check) => check.passed).length}/${checks.length}</strong></div></div>
        <div class="deploy-checks">${checks.map((check) => `<span class="deploy-check ${check.passed ? 'ok' : 'fail'}">${icon(check.passed ? 'check' : 'x', 12)} ${escapeHtml(check.name)}${check.latency_ms != null ? `<small>${escapeHtml(check.latency_ms)}ms</small>` : ''}</span>`).join('')}</div>`;
    } else if (deployment && deployment.status === 'stopped') {
      body = `<div class="deploy-waiting"><span class="deploy-signal stopped"></span><div><strong>实例已停止</strong><p>${escapeHtml(deployment.url || '')} 不再接受请求；运行记录与产物保持完整。</p></div></div>`;
    } else if (deployment && deployment.status === 'unavailable') {
      body = `<div class="deploy-waiting"><span class="deploy-signal stopped"></span><div><strong>部署记录读取失败</strong><p>${escapeHtml(deployment.error || '')}</p></div></div>`;
    } else {
      body = `<div class="deploy-waiting"><span class="deploy-signal stopped"></span><div><strong>未找到健康的部署记录</strong><p>请检查运维阶段的 deployment.json 产物。</p></div></div>`;
    }
    return `
      <section class="panel deployment-panel">
        <header class="panel-head"><div><p class="eyebrow">DEPLOYMENT</p><h2>已部署实例</h2></div>${deployment?.status === 'healthy' ? '<span class="live-pill"><i></i>LIVE</span>' : ''}</header>
        ${body}
      </section>`;
  }

  function renderFactsPanel(run) {
    const tokens = (run.input_tokens || 0) + (run.output_tokens || 0);
    const rows = [
      ['需求标题', run.brief?.title || run.title],
      ['引擎', run.provider === 'demo' ? 'Demo Replay · 离线回放' : 'OpenAI Compatible'],
      ['模型', run.model],
      ['创建时间', fullTime(run.created_at)],
      ['完成时间', run.finished_at ? fullTime(run.finished_at) : '进行中'],
      ['总耗时', formatDuration(run.started_at || run.created_at, run.finished_at)],
      ['Token 用量', tokens ? `${formatNumber(run.input_tokens)} in / ${formatNumber(run.output_tokens)} out` : run.provider === 'demo' ? '离线回放，不计 Token' : '未返回用量'],
    ];
    return `
      <section class="panel facts-panel">
        <header class="panel-head"><div><p class="eyebrow">RUN FACTS</p><h2>运行档案</h2></div><span class="fact-id">${escapeHtml(run.id)}</span></header>
        <dl class="facts-list">${rows.map(([label, value]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd></div>`).join('')}</dl>
        ${run.error ? `<div class="run-error-box"><span class="error-tag">${icon('alert-triangle', 14)} 失败原因</span><p>${escapeHtml(run.error)}</p></div>` : ''}
        <div class="workspace-line"><span class="foot-label">工作区</span><div class="workspace-path"><code title="${escapeHtml(run.workspace_path || '')}">${escapeHtml(run.workspace_path || '—')}</code><button class="icon-button" type="button" data-action="copy-workspace" aria-label="复制工作区路径" title="复制工作区路径">${icon('copy', 14)}</button></div></div>
      </section>`;
  }

  function renderEventsPanel(run) {
    let events = [...(run.events || [])];
    const toolCount = events.filter((event) => event.type === 'tool_call').length;
    if (!state.showToolEvents) events = events.filter((event) => event.type !== 'tool_call');
    events.reverse();
    const shown = events.slice(0, 80);
    return `
      <section class="panel events-panel">
        <header class="panel-head">
          <div><p class="eyebrow">AUDIT TRAIL</p><h2>事件账本</h2></div>
          <button class="text-button" type="button" data-action="toggle-tool-events">${state.showToolEvents ? '隐藏工具调用' : `显示工具调用 (${toolCount})`}</button>
        </header>
        ${shown.length ? `<ol class="event-list">${shown.map((event) => {
          const stage = event.stage_id ? stageMeta(event.stage_id) : null;
          const label = EVENT_LABELS[event.type] || event.type;
          return `<li class="event-item event-${escapeHtml(event.type)}"><span class="event-dot"></span><div class="event-copy"><p>${escapeHtml(event.message)}</p><div class="event-meta"><time datetime="${escapeHtml(event.ts)}" title="${escapeHtml(fullTime(event.ts))}">${escapeHtml(relativeTime(event.ts))}</time>${stage ? `<span class="event-stage">${escapeHtml(stage.name)}</span>` : ''}<span class="event-type">${escapeHtml(label)}</span></div></div></li>`;
        }).join('')}</ol>` : `<div class="inline-empty"><span class="state-icon">${icon('clock', 20)}</span><p>还没有事件记录。</p></div>`}
        <p class="events-foot">显示 ${shown.length} 条${state.showToolEvents ? '（含工具调用）' : '关键事件'} · 原始记录永久保存在 SQLite 中</p>
      </section>`;
  }

  // ----------------------------------------------------------------------- agents
  function renderAgentsPage() {
    const stages = state.meta.stages || [];
    return `
      <section class="page-heading">
        <div><p class="eyebrow"><span></span>CREW MANIFEST</p><h1>七个角色，一条链<span class="heading-dot">.</span></h1><p class="lead">每个角色都有清晰的使命、最小权限的工具集和可校验的交付契约。上游的产物，就是下游的输入。</p></div>
        <a class="btn btn-secondary" href="#/system">${icon('workflow', 16)} 查看系统架构</a>
      </section>
      <div class="agent-principle-row">
        <div class="principle-card"><span>01</span><div><strong>分工而非闲聊</strong><p>角色之间通过持久化的产物与结构化交接协作，不依赖不可追踪的对话记忆。</p></div></div>
        <div class="principle-card"><span>02</span><div><strong>最小权限工具</strong><p>需求与设计只写文档；前端只能写静态资源；QA 只能写测试；运维负责部署。</p></div></div>
        <div class="principle-card"><span>03</span><div><strong>独立门禁验收</strong><p>每个阶段的通过与否由确定性代码检查证据，不采信模型的自述。</p></div></div>
      </div>
      <div class="agent-grid">
        ${stages.map((stage) => `
          <article class="agent-card" style="--accent:${safeColor(stage.accent)}">
            <header class="agent-card-head">
              <span class="agent-mono">${escapeHtml(stage.monogram)}</span>
              <div class="agent-title"><span class="agent-role">ROLE ${String(stage.order).padStart(2, '0')} / 07</span><h2>${escapeHtml(stage.name)}</h2><p>${escapeHtml(stage.agent_name)} <span>· ${escapeHtml(stage.english_name)}</span></p></div>
              <span class="agent-tool-count">${stage.tools.length} tools</span>
            </header>
            <p class="agent-mission">${escapeHtml(stage.mission)}</p>
            <div class="agent-block"><span class="agent-block-label">工具权限</span><div class="chip-row">${stage.tools.map((tool) => `<span class="tool-chip" title="${escapeHtml(tool)}">${escapeHtml(TOOL_LABELS[tool] || tool)}</span>`).join('')}</div></div>
            <div class="agent-block"><span class="agent-block-label">交付契约</span><div class="deliverable-list">${stage.deliverables.map((item) => `<span class="deliverable-item">${icon(artifactKind(item).icon, 14)} <code>${escapeHtml(item)}</code></span>`).join('')}</div></div>
          </article>`).join('')}
      </div>
      <section class="guardrails">
        <div class="guardrail"><span class="guardrail-icon">${icon('shield', 20)}</span><div><h3>独立门禁</h3><p>检查产物、源码语法、真实 JUnit 结果、健康部署记录；缺证据就失败。</p></div></div>
        <div class="guardrail"><span class="guardrail-icon">${icon('refresh', 20)}</span><div><h3>有界返工</h3><p>测试失败按责任角色退回并作废下游，最多 ${escapeHtml(state.meta.provider.max_rework_cycles)} 轮；耗尽则明确失败。</p></div></div>
        <div class="guardrail"><span class="guardrail-icon">${icon('database', 20)}</span><div><h3>可恢复状态</h3><p>运行、阶段、产物版本与事件全部落盘；进程中断后可从中断处恢复。</p></div></div>
        <div class="guardrail"><span class="guardrail-icon">${icon('lock', 20)}</span><div><h3>沙箱与密钥</h3><p>文件写入限制在工作区与角色目录；API Key 只读自环境变量，不写入运行记录。</p></div></div>
      </section>`;
  }

  // ----------------------------------------------------------------------- system
  function renderSystemPage() {
    const settings = state.meta.provider;
    const isDemo = settings.provider === 'demo';
    return `
      <section class="page-heading">
        <div><p class="eyebrow"><span></span>SYSTEM & GUARDRAILS</p><h1>系统配置与运行边界<span class="heading-dot">.</span></h1><p class="lead">引擎、存储、部署目标与安全边界都在这里如实呈现。密钥不会出现在页面、数据库或审计日志中。</p></div>
        <a class="btn btn-secondary" href="/api/docs" target="_blank" rel="noopener">${icon('code', 16)} 打开 API 文档</a>
      </section>
      <div class="system-grid">
        <div class="system-main">
          <section class="panel provider-panel">
            <header class="panel-head"><div><p class="eyebrow">INFERENCE ENGINE</p><h2>运行引擎</h2></div><span class="tag ${isDemo ? 'tag-lime' : 'tag-cyan'}">${isDemo ? 'DEMO REPLAY' : 'OPENAI COMPATIBLE'}</span></header>
            <div class="provider-hero">
              <span class="provider-mark">${icon(isDemo ? 'layers' : 'cpu', 26)}</span>
              <div><strong>${isDemo ? '离线场景回放' : '连接真实工具调用模型'}</strong><p>${isDemo ? 'DemoProvider 按预置脚本产生工具调用；它仍然经过真实的 Agent 循环、工具沙箱、门禁、pytest 子进程与本地部署。' : '每个角色独立调用模型并产生工具调用；阶段结束时模型必须通过 finish_stage 提交结构化交接。'}</p></div>
            </div>
            <dl class="system-facts">
              <div><dt>Provider</dt><dd><code>${escapeHtml(settings.provider)}</code></dd></div>
              <div><dt>模型</dt><dd><code>${escapeHtml(settings.model)}</code></dd></div>
              ${isDemo ? '' : `<div><dt>Base URL</dt><dd><code>${escapeHtml(settings.base_url || '—')}</code></dd></div>`}
              <div><dt>API Key</dt><dd>${isDemo ? '不需要' : settings.api_key_configured ? '<span class="ok-text">已配置（不展示）</span>' : '<span class="warn-text">未配置</span>'}</dd></div>
              <div><dt>Temperature</dt><dd><code>${escapeHtml(settings.temperature)}</code></dd></div>
              <div><dt>Max output tokens</dt><dd><code>${escapeHtml(settings.max_output_tokens)}</code></dd></div>
              <div><dt>历史压缩预算</dt><dd><code>${escapeHtml(formatNumber(settings.history_char_budget))} 字符</code></dd></div>
              <div><dt>运行 Token 预算</dt><dd><code>${escapeHtml(formatNumber(settings.max_total_tokens))}</code></dd></div>
              <div><dt>最大工具轮次</dt><dd><code>${escapeHtml(settings.max_turns)}</code></dd></div>
              <div><dt>返工预算</dt><dd><code>${escapeHtml(settings.max_rework_cycles)} 轮</code></dd></div>
              <div><dt>部署目标</dt><dd><code>${escapeHtml(settings.deploy_host)}:${escapeHtml(settings.deploy_port)}</code></dd></div>
              <div><dt>访问保护</dt><dd>${settings.auth_required ? '<span class="ok-text">已启用令牌保护</span>' : '未启用（仅建议回环监听）'}</dd></div>
            </dl>
            ${isDemo ? '' : `<div class="env-note"><span class="agent-block-label">当前模型配置来自环境变量（LLM_* 优先）</span><pre class="env-block">MULTIJ_PROVIDER=openai
LLM_BASE_URL=${escapeHtml(settings.base_url || 'https://api.deepseek.com')}
LLM_MODEL_NAME=${escapeHtml(settings.model)}
LLM_API_KEY=••••••••••••••••</pre></div>`}
            <div class="switch-guide">
              <div class="switch-guide-head"><span class="agent-block-label">${isDemo ? '切换到真实 LLM' : '切换或轮换凭据'}</span><span class="hint-chip">重启后生效</span></div>
              <ol>
                <li>复制 <code>.env.example</code> 为 <code>.env</code>，设置 <code>MULTIJ_PROVIDER=openai</code> 与兼容的 <code>LLM_BASE_URL</code>、<code>LLM_MODEL_NAME</code>、<code>LLM_API_KEY</code>（也支持 <code>MULTIJ_*</code> 旧别名）。</li>
                <li>停止当前控制台（Ctrl+C），再执行 <code>multijagent dashboard</code>。已完成的运行与产物不会丢失。</li>
                <li>回到总览点击「发起新交付」，填写任意需求。演示场景只有 Demo Provider 可以运行。</li>
              </ol>
              ${settings.auth_required ? `<button class="btn btn-ghost btn-small" type="button" data-action="logout" style="margin-top:10px">${icon('lock', 14)} 退出访问令牌会话</button>` : ''}
            </div>
          </section>
          <section class="panel architecture-panel">
            <header class="panel-head"><div><p class="eyebrow">HOW IT WORKS</p><h2>一次交付如何流动</h2></div><span class="fact-id">ORCHESTRATION</span></header>
            <div class="arch-flow">
              <div class="arch-node arch-entry"><span class="arch-icon">${icon('terminal', 19)}</span><strong>CLI / 控制台</strong><small>提交需求、查看证据</small></div>
              <span class="arch-arrow">${icon('arrow-right', 18)}</span>
              <div class="arch-node"><span class="arch-icon">${icon('workflow', 19)}</span><strong>Orchestrator</strong><small>状态机 · 门禁 · 返工</small></div>
              <span class="arch-arrow">${icon('arrow-right', 18)}</span>
              <div class="arch-node"><span class="arch-icon">${icon('agents', 19)}</span><strong>七位角色</strong><small>受限工具集 · 结构化交接</small></div>
              <span class="arch-arrow">${icon('arrow-right', 18)}</span>
              <div class="arch-node arch-final"><span class="arch-icon">${icon('shield', 19)}</span><strong>证据与部署</strong><small>SQLite · pytest · uvicorn</small></div>
            </div>
            <div class="arch-notes">
              <div><span class="note-index">A</span><p><strong>产物即接口。</strong> 每个阶段把文档与源码写入运行目录，记录 SHA-256、大小与版本；下游按契约读取。</p></div>
              <div><span class="note-index">B</span><p><strong>门禁独立于模型。</strong> 交付物不齐、JSON 不合法、测试失败或健康检查未通过，阶段都不会被标记为完成。</p></div>
              <div><span class="note-index">C</span><p><strong>失败可恢复。</strong> 失败或中断的运行可以从最早的未完成阶段恢复；已完成的证据不会被丢弃。</p></div>
            </div>
          </section>
        </div>
        <aside class="system-side">
          <section class="panel system-card">
            <header class="panel-head"><div><p class="eyebrow">RUNTIME</p><h2>本地运行时</h2></div><span class="tag tag-soft">LOCAL FIRST</span></header>
            <dl class="system-facts single">
              <div><dt>工作根目录</dt><dd><code class="wrap-code">${escapeHtml(settings.root)}</code></dd></div>
              <div><dt>数据存储</dt><dd>SQLite · <code>data/multijagent.db</code></dd></div>
              <div><dt>产物与工作区</dt><dd><code>runs/&lt;run_id&gt;/artifacts</code> 与 <code>workspace</code></dd></div>
              <div><dt>控制台地址</dt><dd><code>${escapeHtml(state.meta.dashboard_url || 'http://127.0.0.1:8787')}</code></dd></div>
            </dl>
          </section>
          <section class="panel system-card">
            <header class="panel-head"><div><p class="eyebrow">DELIVERY CONTRACT</p><h2>平台契约</h2></div></header>
            <ul class="contract-list">
              <li><code>app.main:app</code><span>ASGI 入口 · 同源托管静态前端</span></li>
              <li><code>GET /api/health</code><span>返回 <code>status: "ok"</code></span></li>
              <li><code>app/static/*</code><span>index.html · styles.css · app.js</span></li>
              <li><code>DESKFLOW_DB</code><span>SQLite 文件位置</span></li>
              <li><code>python -m pytest tests -q</code><span>QA 真实执行入口</span></li>
            </ul>
          </section>
          <section class="panel system-card boundary-card">
            <header class="panel-head"><div><p class="eyebrow">BOUNDARIES</p><h2>已知边界</h2></div></header>
            <ul class="boundary-list">
              <li>${icon('alert-triangle', 15)}<span>本地部署是单实例、无进程守护的演示形态；重启机器后已部署实例不会自动恢复。</span></li>
              <li>${icon('lock', 15)}<span>控制台默认只监听回环地址，没有登录鉴权；不要直接暴露到公网。</span></li>
              <li>${icon('shield', 15)}<span>真实 LLM 的输出仍可能出错；门禁只保证证据要求，不代表业务绝对正确。</span></li>
            </ul>
          </section>
        </aside>
      </div>`;
  }

  // -------------------------------------------------------------------- overlays
  function renderOverlays() {
    const root = document.getElementById('modal-root');
    if (!root) return;
    root.innerHTML = `${state.createOpen ? renderCreateModal() : ''}${state.artifact.open ? renderArtifactDrawer() : ''}`;
  }

  function syncScrollLock() {
    document.body.classList.toggle('overlay-open', state.createOpen || state.artifact.open);
  }

  function renderCreateModal() {
    const demo = state.meta?.provider.provider === 'demo';
    const draft = state.createDraft;
    const errors = state.createErrors;
    let formBody = '';
    if (demo) {
      const brief = state.meta.demo_brief;
      formBody = `
        <div class="demo-note"><span class="demo-note-icon">${icon('sparkles', 18)}</span><div><strong>离线回放引擎只支持内置示例</strong><p>流水线会真实执行七个角色、真实 pytest 与真实本地部署，但需求内容固定为下面的 DeskFlow 场景。要交付自己的需求，请在 <code>.env</code> 切换到 OpenAI 兼容 Provider 后重启控制台。</p></div></div>
        <div class="preset-card modal-preset">
          <div class="preset-kicker"><span class="preset-dot"></span>内置示例 · ${escapeHtml(brief.preset || 'deskflow')}</div>
          <h3>${escapeHtml(brief.title)}</h3>
          <p>${escapeHtml(brief.description)}</p>
          <div class="preset-tags"><span>7 个角色</span><span>真实 pytest</span><span>本地部署</span></div>
          <div class="brief-block"><span>目标用户</span><div class="chip-row">${(brief.target_users || []).map((item) => `<span class="soft-chip">${escapeHtml(item)}</span>`).join('')}</div></div>
          <div class="brief-block"><span>约束</span><ul class="brief-constraints">${(brief.constraints || []).map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</ul></div>
        </div>`;
    } else {
      formBody = `
        <div class="starter-block">
          <span class="agent-block-label">从模板开始（可继续编辑）</span>
          <div class="starter-row">
            ${STARTER_BRIEFS.map((item) => `<button class="starter-chip" type="button" data-action="apply-starter" data-starter-id="${escapeHtml(item.id)}">${icon('sparkles', 13)} ${escapeHtml(item.label)}</button>`).join('')}
          </div>
        </div>
        <div class="field">
          <label for="create-title">需求标题 <span class="required">*</span></label>
          <input id="create-title" name="title" type="text" maxlength="120" autocomplete="off" placeholder="例如：团队 OKR 跟踪看板" value="${escapeHtml(draft.title)}" aria-invalid="${errors.title ? 'true' : 'false'}" />
          <p class="field-error" id="create-error-title">${escapeHtml(errors.title || '')}</p>
        </div>
        <div class="field">
          <label for="create-description">需求描述 <span class="required">*</span></label>
          <textarea id="create-description" name="description" rows="5" maxlength="6000" placeholder="描述业务背景、目标用户、核心场景与期望结果。越具体，产出越贴近预期。" aria-invalid="${errors.description ? 'true' : 'false'}">${escapeHtml(draft.description)}</textarea>
          <p class="field-error" id="create-error-description">${escapeHtml(errors.description || '')}</p>
        </div>
        <div class="field-row">
          <div class="field">
            <label for="create-target-users">目标用户 <small>可选，用逗号分隔</small></label>
            <input id="create-target-users" name="target_users" type="text" maxlength="500" autocomplete="off" placeholder="例如：销售经理, 客户成功团队" value="${escapeHtml(draft.target_users)}" />
            <p class="field-error" id="create-error-target_users">${escapeHtml(errors.target_users || '')}</p>
          </div>
          <div class="field">
            <label for="create-constraints">约束 <small>可选，每行一条</small></label>
            <textarea id="create-constraints" name="constraints" rows="3" maxlength="1500" placeholder="例如：数据本地存储&#10;不接入外部单点登录">${escapeHtml(draft.constraints)}</textarea>
            <p class="field-error" id="create-error-constraints">${escapeHtml(errors.constraints || '')}</p>
          </div>
        </div>
        <p class="model-note">${icon('cpu', 15)} 将使用 <code>${escapeHtml(state.meta.provider.model)}</code> 依次执行 7 个角色；真实模型可能产生 Token 费用。</p>`;
    }
    return `
      <div class="overlay-layer overlay-modal-layer">
        <div class="modal-backdrop overlay-backdrop" data-action="close-create"></div>
        <section class="modal create-modal" role="dialog" aria-modal="true" aria-labelledby="create-modal-title">
          <header class="modal-head">
            <div><p class="eyebrow">NEW DELIVERY</p><h2 id="create-modal-title">发起一次新交付</h2></div>
            <button class="icon-button" type="button" data-action="close-create" aria-label="关闭新建交付" ${state.creating ? 'disabled' : ''}>${icon('x', 19)}</button>
          </header>
          <p class="modal-intro">${demo ? '一次运行会依次经过需求、产品、UI、前端、后端、测试与运维七个阶段。' : '把业务诉求交给七位专家角色。每个阶段都必须通过独立门禁，才会交给下一位。'}</p>
          <form id="create-run-form" class="create-form" novalidate>
            ${formBody}
            <p class="form-error" id="create-error" role="alert">${escapeHtml(state.createError || '')}</p>
            <div class="modal-actions">
              <button class="btn btn-ghost" type="button" data-action="close-create" ${state.creating ? 'disabled' : ''}>取消</button>
              <button class="btn btn-primary" type="submit" id="create-submit" ${state.creating ? 'disabled' : ''}>${state.creating ? '<span class="spinner light"></span> 正在启动…' : `${icon('play', 15)} ${demo ? '运行示例交付' : '启动交付'}`}</button>
            </div>
          </form>
        </section>
      </div>`;
  }

  function renderArtifactDrawer() {
    const artifact = state.artifact;
    let content = '';
    if (artifact.loading) {
      content = `<div class="artifact-loading"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-heading small"></span><span class="skeleton skeleton-block"></span><span class="skeleton skeleton-block"></span></div>`;
    } else if (artifact.error) {
      content = `<div class="state-panel error-panel compact"><span class="state-icon">${icon('alert-triangle', 24)}</span><h2>产物读取失败</h2><p>${escapeHtml(artifact.error)}</p><button class="btn btn-secondary" type="button" data-action="close-artifact">关闭</button></div>`;
    } else if (artifact.record) {
      content = renderArtifactContent(artifact.record, artifact.mode);
    }
    const record = artifact.record;
    const kind = record ? artifactKind(record.name) : null;
    const canPreview = record && (kind.kind === 'html' || kind.kind === 'md');
    const isPreview = artifact.mode === 'preview' || artifact.mode === 'rendered';
    return `
      <div class="overlay-layer overlay-artifact-layer">
        <div class="modal-backdrop overlay-backdrop" data-action="close-artifact"></div>
        <aside class="artifact-drawer" role="dialog" aria-modal="true" aria-labelledby="artifact-drawer-title" tabindex="-1">
          <header class="artifact-head">
            <div><p class="eyebrow">EVIDENCE ARTIFACT</p><h2 id="artifact-drawer-title">${record ? escapeHtml(record.title || record.name) : '读取产物'}</h2></div>
            <button class="icon-button" type="button" data-action="close-artifact" aria-label="关闭产物预览">${icon('x', 19)}</button>
          </header>
          ${record ? `<div class="artifact-toolbar">
            <div class="artifact-meta"><span class="artifact-type small kind-${kind.kind}">${icon(kind.icon, 14)}</span><code>${escapeHtml(record.name)}</code><span>v${record.version}</span><span>${formatBytes(record.size)}</span><span>${escapeHtml(record.stage_id)}</span></div>
            <div class="artifact-actions">
              ${canPreview ? `<button class="btn btn-quiet btn-small" type="button" data-action="artifact-mode">${isPreview ? `${icon('code', 14)} 查看源码` : `${icon('layout', 14)} 渲染预览`}</button>` : ''}
              <button class="btn btn-quiet btn-small" type="button" data-action="copy-artifact">${icon('copy', 14)} 复制</button>
              <button class="btn btn-quiet btn-small" type="button" data-action="download-artifact">${icon('download', 14)} 下载</button>
            </div>
          </div>` : ''}
          <div class="artifact-content">${content}</div>
          ${record ? `<footer class="artifact-foot"><span>${icon('shield', 13)} SHA-256 ${escapeHtml(String(record.sha256 || '').slice(0, 12))}…</span><span>生成于 ${escapeHtml(fullTime(record.created_at))}</span></footer>` : ''}
        </aside>
      </div>`;
  }

  function renderArtifactContent(record, mode) {
    const kind = artifactKind(record.name);
    const source = record.content || '';
    if (kind.kind === 'md' && mode === 'rendered') {
      return `<article class="markdown-body">${renderMarkdown(source)}</article>`;
    }
    if (kind.kind === 'html' && mode === 'preview') {
      return `<iframe class="html-preview" sandbox="" title="HTML 产物预览（脚本已禁用）" srcdoc="${escapeHtml(source)}"></iframe>`;
    }
    let text = source;
    if (kind.kind === 'json') {
      try {
        text = JSON.stringify(JSON.parse(source), null, 2);
      } catch (error) {
        text = source;
      }
    }
    return `<pre class="code-view"><code>${escapeHtml(text)}</code></pre>`;
  }

  // ---------------------------------------------------------- markdown renderer
  function renderMarkdown(source) {
    const blocks = [];
    let text = String(source ?? '').replace(/\r\n?/g, '\n');
    text = text.replace(/```([^\n`]*)\n([\s\S]*?)```/g, (match, language, code) => {
      blocks.push({ language: String(language || '').trim(), code: String(code).replace(/\n$/, '') });
      return `\n\nMJBLOCKPLACEHOLDER${blocks.length - 1}END\n\n`;
    });
    function inline(value) {
      return escapeHtml(value)
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,，。；;]|$)/g, '$1<em>$2</em>')
        .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    }
    const lines = text.split('\n');
    const out = [];
    let paragraph = [];
    let listType = null;
    function closeList() {
      if (listType) {
        out.push(`</${listType}>`);
        listType = null;
      }
    }
    function flushParagraph() {
      if (paragraph.length) {
        out.push(`<p>${inline(paragraph.join(' '))}</p>`);
        paragraph = [];
      }
      closeList();
    }
    function isTableSeparator(line) {
      return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
    }
    function splitRow(line) {
      let row = line.trim();
      if (row.startsWith('|')) row = row.slice(1);
      if (row.endsWith('|')) row = row.slice(0, -1);
      return row.split('|').map((cell) => cell.trim());
    }
    let index = 0;
    while (index < lines.length) {
      const line = lines[index];
      const trimmed = line.trim();
      if (!trimmed) {
        flushParagraph();
        index += 1;
        continue;
      }
      const placeholder = trimmed.match(/^MJBLOCKPLACEHOLDER(\d+)END$/);
      if (placeholder) {
        flushParagraph();
        const block = blocks[Number(placeholder[1])];
        if (block) out.push(`<div class="md-code"><span class="md-code-lang">${escapeHtml(block.language || 'code')}</span><pre><code>${escapeHtml(block.code)}</code></pre></div>`);
        index += 1;
        continue;
      }
      const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (heading) {
        flushParagraph();
        const level = heading[1].length;
        out.push(`<h${level}>${inline(heading[2])}</h${level}>`);
        index += 1;
        continue;
      }
      if (/^([-*_])\1{2,}$/.test(trimmed.replace(/\s/g, ''))) {
        flushParagraph();
        out.push('<hr>');
        index += 1;
        continue;
      }
      if (line.includes('|') && index + 1 < lines.length && isTableSeparator(lines[index + 1])) {
        flushParagraph();
        const headers = splitRow(line);
        index += 2;
        const rows = [];
        while (index < lines.length && lines[index].includes('|') && lines[index].trim()) {
          rows.push(splitRow(lines[index]));
          index += 1;
        }
        out.push(`<div class="md-table-wrap"><table><thead><tr>${headers.map((cell) => `<th>${inline(cell)}</th>`).join('')}</tr></thead><tbody>${rows.map((row) => `<tr>${headers.map((cell, cellIndex) => `<td>${inline(row[cellIndex] || '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
        continue;
      }
      if (trimmed.startsWith('>')) {
        flushParagraph();
        const quote = [];
        while (index < lines.length && lines[index].trim().startsWith('>')) {
          quote.push(lines[index].trim().replace(/^>\s?/, ''));
          index += 1;
        }
        out.push(`<blockquote>${quote.map((item) => inline(item)).join('<br>')}</blockquote>`);
        continue;
      }
      const unordered = line.match(/^\s*[-*+]\s+(.+)$/);
      const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
      if (unordered || ordered) {
        if (paragraph.length) flushParagraph();
        const targetType = unordered ? 'ul' : 'ol';
        if (listType !== targetType) {
          closeList();
          listType = targetType;
          out.push(`<${listType}>`);
        }
        out.push(`<li>${inline((unordered || ordered)[1])}</li>`);
        index += 1;
        continue;
      }
      if (listType) closeList();
      paragraph.push(trimmed);
      index += 1;
    }
    flushParagraph();
    return out.join('\n');
  }

  // ---------------------------------------------------------------------- actions
  function showToast(message, tone = 'success') {
    const region = document.getElementById('toast-region');
    if (!region) return;
    region.innerHTML = `<div class="toast toast-${tone}">${icon(tone === 'error' ? 'alert-circle' : 'check-circle', 17)}<span></span></div>`;
    const span = region.querySelector('.toast span');
    if (span) span.textContent = message;
    const toast = region.querySelector('.toast');
    requestAnimationFrame(() => toast?.classList.add('show'));
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      toast?.classList.remove('show');
      window.setTimeout(() => {
        if (region.firstElementChild === toast) region.innerHTML = '';
      }, 220);
    }, 3200);
  }

  function newDraftFromBrief(brief) {
    if (!brief) {
      return { title: '', description: '', target_users: '', constraints: '' };
    }
    return {
      title: brief.title || '',
      description: brief.description || '',
      target_users: (brief.target_users || []).join('，'),
      constraints: (brief.constraints || []).join('\n'),
    };
  }

  function openCreateModal(prefillBrief = null) {
    state.lastFocus = document.activeElement;
    state.createOpen = true;
    state.creating = false;
    state.createError = null;
    state.createErrors = {};
    if (state.meta?.provider.provider === 'demo') {
      state.createDraft = newDraftFromBrief(state.meta.demo_brief);
    } else {
      state.createDraft = newDraftFromBrief(prefillBrief);
    }
    renderOverlays();
    syncScrollLock();
    requestAnimationFrame(() => {
      const focusTarget = document.getElementById('create-title') || document.getElementById('create-submit');
      focusTarget?.focus();
    });
  }

  function closeCreateModal() {
    if (state.creating) return;
    state.createOpen = false;
    state.createError = null;
    state.createErrors = {};
    renderOverlays();
    syncScrollLock();
    if (state.lastFocus && typeof state.lastFocus.focus === 'function' && state.lastFocus.isConnected) state.lastFocus.focus();
  }

  function splitTargetUsers(value) {
    return String(value || '').split(/[，,;；\n]/).map((item) => item.trim()).filter(Boolean);
  }

  function splitConstraints(value) {
    return String(value || '').split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
  }

  function validateCreateDraft() {
    if (state.meta?.provider.provider === 'demo') return {};
    const draft = state.createDraft;
    const errors = {};
    const title = String(draft.title || '').trim();
    const description = String(draft.description || '').trim();
    if (title.length < 2) errors.title = '标题至少需要 2 个字符';
    else if (title.length > 120) errors.title = '标题不能超过 120 个字符';
    if (description.length < 10) errors.description = '请至少用 10 个字符描述需求';
    else if (description.length > 6000) errors.description = '需求描述不能超过 6000 个字符';
    const targetUsers = splitTargetUsers(draft.target_users);
    if (targetUsers.length > 12) errors.target_users = '目标用户最多 12 项';
    else if (targetUsers.some((item) => item.length > 300)) errors.target_users = '每个目标用户不超过 300 个字符';
    const constraints = splitConstraints(draft.constraints);
    if (constraints.length > 20) errors.constraints = '约束最多 20 条';
    else if (constraints.some((item) => item.length > 300)) errors.constraints = '每条约束不超过 300 个字符';
    return errors;
  }

  async function submitCreate() {
    if (state.creating) return;
    const demo = state.meta?.provider.provider === 'demo';
    const errors = validateCreateDraft();
    state.createErrors = errors;
    if (Object.keys(errors).length) {
      state.createError = '还有字段需要修正，请检查标红的输入。';
      renderOverlays();
      const first = Object.keys(errors)[0];
      const focusMap = { title: 'create-title', description: 'create-description', target_users: 'create-target-users', constraints: 'create-constraints' };
      requestAnimationFrame(() => document.getElementById(focusMap[first] || 'create-title')?.focus());
      return;
    }
    let brief;
    if (demo) {
      brief = state.meta.demo_brief;
    } else {
      brief = {
        title: String(state.createDraft.title || '').trim(),
        description: String(state.createDraft.description || '').trim(),
        target_users: splitTargetUsers(state.createDraft.target_users),
        constraints: splitConstraints(state.createDraft.constraints),
        preset: null,
      };
    }
    state.creating = true;
    state.createError = null;
    renderOverlays();
    try {
      const run = await api('/api/runs', { method: 'POST', body: JSON.stringify({ brief }) });
      state.creating = false;
      state.createOpen = false;
      state.createErrors = {};
      state.createError = null;
      syncScrollLock();
      renderOverlays();
      showToast(`交付已启动：${run.title}`);
      await refreshRuns({ silent: true });
      await refreshMeta({ silent: true });
      state.currentRun = run;
      state.selectedStageId = autoSelectStage(run) || 'requirements';
      state.selectedStageManual = false;
      if (window.location.hash === `#/runs/${run.id}`) await loadRouteData();
      else window.location.hash = `#/runs/${run.id}`;
    } catch (error) {
      state.creating = false;
      state.createError = error.message;
      renderOverlays();
      showToast(`启动失败：${error.message}`, 'error');
    }
  }

  async function submitAuth() {
    const input = document.getElementById('auth-token');
    const errorElement = document.getElementById('auth-error');
    const button = document.getElementById('auth-submit');
    const token = String(input?.value || '').trim();
    if (!token) {
      state.authError = '请输入访问令牌';
      if (errorElement) errorElement.textContent = state.authError;
      input?.focus();
      return;
    }
    if (button) {
      button.disabled = true;
      button.innerHTML = '<span class="spinner"></span> 正在验证…';
    }
    try {
      await api('/api/auth/login', { method: 'POST', body: JSON.stringify({ token }) });
      window.location.reload();
    } catch (error) {
      state.authError = error.message;
      if (errorElement) errorElement.textContent = error.message;
      if (button) {
        button.disabled = false;
        button.innerHTML = `${icon('arrow-right', 16)} 进入交付指挥台`;
      }
      input?.focus();
      input?.select();
    }
  }

  async function resumeRun(runId) {
    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}/resume`, { method: 'POST' });
      state.currentRun = run;
      state.selectedStageManual = false;
      state.selectedStageId = autoSelectStage(run);
      await refreshRuns({ silent: true });
      renderApp();
      showToast('已排队恢复，从最早的未完成阶段继续');
    } catch (error) {
      showToast(`恢复失败：${error.message}`, 'error');
    }
  }

  async function cancelRun(runId) {
    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' });
      if (state.currentRun?.id === runId) state.currentRun = run;
      await refreshRuns({ silent: true });
      renderApp();
      showToast(run.status === 'cancelled' ? '运行已取消' : '取消请求已发送，将在当前步骤结束后安全停止');
    } catch (error) {
      showToast(`取消失败：${error.message}`, 'error');
    }
  }

  async function openArtifact(artifactId) {
    state.lastFocus = document.activeElement;
    state.artifact = { open: true, loading: true, record: null, error: null, mode: 'source' };
    renderOverlays();
    syncScrollLock();
    requestAnimationFrame(() => document.querySelector('.artifact-drawer [data-action="close-artifact"]')?.focus());
    try {
      const record = await api(`/api/artifacts/${artifactId}`);
      const kind = artifactKind(record.name);
      const mode = kind.kind === 'html' ? 'preview' : kind.kind === 'md' ? 'rendered' : 'source';
      state.artifact = { open: true, loading: false, record, error: null, mode };
      renderOverlays();
    } catch (error) {
      state.artifact = { open: true, loading: false, record: null, error: error.message, mode: 'source' };
      renderOverlays();
    }
  }

  function closeArtifact() {
    state.artifact = { open: false, loading: false, record: null, error: null, mode: 'source' };
    renderOverlays();
    syncScrollLock();
    if (state.lastFocus && typeof state.lastFocus.focus === 'function' && state.lastFocus.isConnected) state.lastFocus.focus();
  }

  async function copyText(text, successMessage = '已复制到剪贴板') {
    let ok = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (error) {
      ok = false;
    }
    if (!ok) {
      try {
        const helper = document.createElement('textarea');
        helper.value = text;
        helper.setAttribute('readonly', '');
        helper.style.position = 'fixed';
        helper.style.opacity = '0';
        document.body.appendChild(helper);
        helper.select();
        ok = document.execCommand('copy');
        helper.remove();
      } catch (error) {
        ok = false;
      }
    }
    showToast(ok ? successMessage : '复制失败，请手动选择内容复制', ok ? 'success' : 'error');
  }

  function downloadArtifact() {
    const record = state.artifact.record;
    if (!record) return;
    const blob = new Blob([record.content || ''], { type: record.media_type || 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = record.name || 'artifact.txt';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    showToast(`开始下载 ${record.name}`);
  }

  function openRun(runId) {
    if (!runId) return;
    navigate(`#/runs/${encodeURIComponent(runId)}`);
  }

  async function retryAll() {
    state.metaError = null;
    state.runsError = null;
    renderMain();
    await refreshMeta();
    await refreshRuns();
    if (state.route.view === 'run') await loadRun(state.route.runId);
    renderApp();
  }

  function renderApp() {
    renderChrome();
    renderMain();
    renderOverlays();
  }

  // ---------------------------------------------------------------------- events
  async function handleClick(event) {
    const target = event.target.closest('[data-action]');
    if (!target) return;
    const action = target.dataset.action;
    if (action === 'new-run') {
      event.preventDefault();
      openCreateModal();
    } else if (action === 'close-create') {
      event.preventDefault();
      closeCreateModal();
    } else if (action === 'close-artifact') {
      event.preventDefault();
      closeArtifact();
    } else if (action === 'open-artifact') {
      openArtifact(Number(target.dataset.artifactId));
    } else if (action === 'artifact-mode') {
      if (state.artifact.record) {
        const kind = artifactKind(state.artifact.record.name);
        const previewMode = kind.kind === 'html' ? 'preview' : 'rendered';
        const inPreview = state.artifact.mode === 'preview' || state.artifact.mode === 'rendered';
        state.artifact.mode = inPreview ? 'source' : previewMode;
        renderOverlays();
      }
    } else if (action === 'copy-artifact') {
      if (state.artifact.record) copyText(state.artifact.record.content || '', '产物内容已复制');
    } else if (action === 'download-artifact') {
      downloadArtifact();
    } else if (action === 'select-stage') {
      state.selectedStageId = target.dataset.stageId || null;
      state.selectedStageManual = true;
      renderMain();
    } else if (action === 'resume-run') {
      resumeRun(target.dataset.runId || state.currentRun?.id);
    } else if (action === 'cancel-run') {
      cancelRun(target.dataset.runId || state.currentRun?.id);
    } else if (action === 'logout') {
      try {
        await api('/api/auth/logout', { method: 'POST' });
      } catch (error) {
        // ignore and reload; server-side cookie will be rechecked
      }
      window.location.hash = '#/overview';
      window.location.reload();
    } else if (action === 'apply-starter') {
      const starter = STARTER_BRIEFS.find((item) => item.id === target.dataset.starterId);
      if (starter) {
        state.createDraft = newDraftFromBrief(starter.brief);
        state.createErrors = {};
        state.createError = null;
        renderOverlays();
        window.requestAnimationFrame(() => document.getElementById('create-title')?.focus());
      }
    } else if (action === 'rerun-run') {
      if (state.currentRun) openCreateModal(state.currentRun.brief);
    } else if (action === 'retry-run') {
      loadRun(target.dataset.runId || state.route.runId);
    } else if (action === 'retry-runs') {
      await refreshRuns();
      renderMain();
    } else if (action === 'retry-all') {
      retryAll();
    } else if (action === 'toggle-tool-events') {
      state.showToolEvents = !state.showToolEvents;
      renderMain();
    } else if (action === 'filter-runs') {
      state.runFilter = target.dataset.filter || 'all';
      renderMain();
    } else if (action === 'clear-run-filters') {
      state.runFilter = 'all';
      state.runQuery = '';
      renderMain();
    }
    if (action === 'open-run') {
      openRun(target.dataset.runId);
    } else if (action === 'copy-workspace') {
      if (state.currentRun) copyText(state.currentRun.workspace_path || '', '工作区路径已复制');
    }
  }

  function handleInput(event) {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.id === 'runs-search') {
      state.runQuery = target.value;
      updateRunsResultsArea();
    } else if (target.id === 'create-title') {
      state.createDraft.title = target.value;
    } else if (target.id === 'create-description') {
      state.createDraft.description = target.value;
    } else if (target.id === 'create-target-users') {
      state.createDraft.target_users = target.value;
    } else if (target.id === 'create-constraints') {
      state.createDraft.constraints = target.value;
    }
  }

  function handleSubmit(event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.id === 'create-run-form') {
      event.preventDefault();
      submitCreate();
    } else if (form.id === 'auth-form') {
      event.preventDefault();
      submitAuth();
    }
  }

  function handleKeydown(event) {
    if (event.key === 'Escape') {
      if (state.createOpen) {
        event.preventDefault();
        closeCreateModal();
      } else if (state.artifact.open) {
        event.preventDefault();
        closeArtifact();
      }
      return;
    }
    if ((event.key === 'Enter' || event.key === ' ') && event.target instanceof HTMLElement) {
      const row = event.target.closest('[data-action="open-run"][data-run-id]');
      if (row && event.target === row) {
        event.preventDefault();
        openRun(row.dataset.runId);
      }
    }
  }

  function bindEvents() {
    document.addEventListener('click', handleClick);
    document.addEventListener('input', handleInput);
    document.addEventListener('submit', handleSubmit);
    document.addEventListener('keydown', handleKeydown);
    window.addEventListener('hashchange', onRouteChange);
  }

  async function boot() {
    state.route = parseRoute();
    bindEvents();
    renderShell();
    renderChrome();
    renderMain();
    await Promise.all([refreshMeta(), refreshRuns()]);
    renderApp();
    if (state.route.view === 'run') await loadRun(state.route.runId);
    window.setInterval(pollTick, 1400);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();

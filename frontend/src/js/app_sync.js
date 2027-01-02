/* Multi-JAgent — Data Loaders, Run Selection & Sync Reconciliation */
(() => {
  'use strict';

  const A = window.MJ._app;
  const {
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
  } = A;

  const currentRunView = (...args) => A.currentRunView(...args);
  const syncThemeColor = (...args) => A.syncThemeColor(...args);
  const applyTheme = (...args) => A.applyTheme(...args);
  const toggleTheme = (...args) => A.toggleTheme(...args);
  const api = (...args) => A.api(...args);
  const renderInline = (...args) => A.renderInline(...args);
  const renderMarkdown = (...args) => A.renderMarkdown(...args);
  const renderSidebar = (...args) => A.renderSidebar(...args);
  const renderTopHeader = (...args) => A.renderTopHeader(...args);
  const renderHomeView = (...args) => A.renderHomeView(...args);
  const renderChatView = (...args) => A.renderChatView(...args);
  const renderOverlays = (...args) => A.renderOverlays(...args);
  const render = (...args) => A.render(...args);
  const showToast = (...args) => A.showToast(...args);
  const streamRunIsTerminal = (...args) => A.streamRunIsTerminal(...args);
  const clearStreamReconnect = (...args) => A.clearStreamReconnect(...args);
  const scheduleStreamReconnect = (...args) => A.scheduleStreamReconnect(...args);
  const closeStream = (...args) => A.closeStream(...args);
  const emptyLiveStream = (...args) => A.emptyLiveStream(...args);
  const stashFollowupComposer = (...args) => A.stashFollowupComposer(...args);
  const loadFollowupComposer = (...args) => A.loadFollowupComposer(...args);
  const resetRunScopedUi = (...args) => A.resetRunScopedUi(...args);
  const renderLiveStreamHtml = (...args) => A.renderLiveStreamHtml(...args);
  const renderApprovalBannerHtml = (...args) => A.renderApprovalBannerHtml(...args);
  const notifyDesktop = (...args) => A.notifyDesktop(...args);
  const attachStream = (...args) => A.attachStream(...args);
  const startSyncPolling = (...args) => A.startSyncPolling(...args);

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
    if (!runId || state.flags.syncInFlight || pageUnloaded) return false;
    state.flags.syncInFlight = true; // 防重入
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
      state.flags.syncInFlight = false;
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

  Object.assign(A, { boot, browseWorkspaceDir, cacheRunEntry, ensureInspectorFilesLoaded, loadBillingData, loadEvalsData, loadWorkspaceSection, loadWsFile, openContextXray, openWorkspacePicker, reconcileStream, refreshAll, runSignature, selectRun, syncRunsRow, syncSelectedRun, warnSyncFailure });
})();

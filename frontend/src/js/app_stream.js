/* Multi-JAgent — SSE Streaming, Reconnect & Approval Banner */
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
  const loadBillingData = (...args) => A.loadBillingData(...args);
  const loadEvalsData = (...args) => A.loadEvalsData(...args);
  const loadWorkspaceSection = (...args) => A.loadWorkspaceSection(...args);
  const openContextXray = (...args) => A.openContextXray(...args);
  const browseWorkspaceDir = (...args) => A.browseWorkspaceDir(...args);
  const openWorkspacePicker = (...args) => A.openWorkspacePicker(...args);
  const loadWsFile = (...args) => A.loadWsFile(...args);
  const runSignature = (...args) => A.runSignature(...args);
  const cacheRunEntry = (...args) => A.cacheRunEntry(...args);
  const ensureInspectorFilesLoaded = (...args) => A.ensureInspectorFilesLoaded(...args);
  const selectRun = (...args) => A.selectRun(...args);
  const warnSyncFailure = (...args) => A.warnSyncFailure(...args);
  const syncRunsRow = (...args) => A.syncRunsRow(...args);
  const reconcileStream = (...args) => A.reconcileStream(...args);
  const syncSelectedRun = (...args) => A.syncSelectedRun(...args);
  const refreshAll = (...args) => A.refreshAll(...args);
  const boot = (...args) => A.boot(...args);
  const startSyncPolling = (...args) => A.startSyncPolling(...args);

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
    if (flags.pageUnloaded) return;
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
      if (flags.pageUnloaded) return;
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


  Object.assign(A, { attachStream, clearStreamReconnect, closeStream, emptyLiveStream, loadFollowupComposer, notifyDesktop, renderApprovalBannerHtml, renderLiveStreamHtml, resetRunScopedUi, scheduleStreamReconnect, showToast, stashFollowupComposer, streamRunIsTerminal });
})();

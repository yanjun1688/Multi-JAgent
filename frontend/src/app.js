/* Multi-JAgent — Lifecycle Listeners & Bootstrap */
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

  window.addEventListener('hashchange', () => {
    const m = (window.location.hash || '').match(/^#\/runs\/([^/]+)/);
    if (m) selectRun(decodeURIComponent(m[1]), { silent: true });
  });

  // 页面卸载/进入 bfcache 时停止 SSE 重连（防"幽灵流"）；回到页面后按需重新接管。
  window.addEventListener('pagehide', () => {
    flags.pageUnloaded = true;
    clearStreamReconnect();
  });
  window.addEventListener('pageshow', () => {
    flags.pageUnloaded = false;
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
      if (flags.pageUnloaded || document.hidden) return;
      if (!state.selectedRunId) return;
      syncSelectedRun({ reason: 'poll', light: true });
    }, SYNC_POLL_MS);
  }

  startSyncPolling();
  boot();
})();

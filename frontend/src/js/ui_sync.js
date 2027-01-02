/* Multi-JAgent — Sprint 3 / BUG-UI-SYNC-01：前端状态同步纯函数层
 *
 * 这里只放「不碰 DOM」的判定与视图模型，供三处渲染点（顶部徽章 / 左侧会话列表 /
 * 底部输入框状态栏）与同步逻辑共用，并被 frontend/scripts/check-ui-sync.mjs 直接断言。
 * 加载顺序：constants.js -> ui_sync.js -> inspector.js -> views_workspace.js -> users.js -> app.js
 * （见 src/main.js），全部通过 window.MJ 通信。
 */
(() => {
  'use strict';
  window.MJ = window.MJ || {};

  const STATUS_LABEL = (window.MJ.constants && window.MJ.constants.STATUS_LABEL) || {
    queued: '排队中',
    running: '执行中',
    awaiting_plan: '待批准计划',
    completed: '已完成',
    failed: '失败',
    interrupted: '已中断',
    cancelled: '已熔断',
  };

  // 后端终态：不会再产出新事件（与 app.js 的 STREAM_TERMINAL_STATUSES 保持一致）
  const TERMINAL_STATUSES = ['completed', 'failed', 'interrupted', 'cancelled'];
  // 后端活动态：会产生新事件，需要保持/重建 SSE 订阅
  const ACTIVE_STATUSES = ['running', 'queued'];
  // 低频后台轮询间隔（仅在页面可见且存在选中会话时执行）
  const SYNC_POLL_MS = 8000;

  function isTerminalStatus(status) {
    return TERMINAL_STATUSES.indexOf(String(status || '')) !== -1;
  }

  function isActiveStatus(status) {
    return ACTIVE_STATUSES.indexOf(String(status || '')) !== -1;
  }

  /* 任务账本统计：唯一计数入口，避免各处各算一遍导致 done/total 错乱。 */
  function taskCounts(tasks) {
    const list = Array.isArray(tasks) ? tasks : [];
    let done = 0;
    let blocked = 0;
    for (let i = 0; i < list.length; i += 1) {
      const t = list[i];
      if (!t) continue;
      if (t.status === 'done') done += 1;
      else if (t.status === 'blocked') blocked += 1;
    }
    return { total: list.length, done, blocked };
  }

  /* 单一「run 视图模型」：顶部徽章 / 会话列表选中行 / 底部输入框状态栏共用。
   *
   * tasks 只有在 tasksLoadedForRun === runId（即「这份任务账本属于当前 run」）时才被采信；
   * 否则 doneTasks/totalTasks 为 null、showTaskCount 为 false、taskCountLabel 为占位 '…/…'，
   * 绝不把上一个会话的任务数当成当前会话的进度。
   */
  function runView(run, tasks, tasksLoadedForRun, runId, pendingApprovals = 0) {
    const r = run || null;
    const rid = runId || (r && r.id) || null;
    const status = (r && r.status) || '';
    const counts = taskCounts(tasks);
    const tasksReady = Boolean(rid) && tasksLoadedForRun === rid && Array.isArray(tasks);
    const showTaskCount = tasksReady && counts.total > 0;
    const pending = Math.max(Number(r && r.pending_approvals) || 0, Number(pendingApprovals) || 0);
    const awaitingApproval = pending > 0 && isActiveStatus(status);
    const statusLabel = awaitingApproval ? '待审批' : (STATUS_LABEL[status] || status || '—');
    return {
      id: rid,
      status,
      statusLabel,
      dotClass: awaitingApproval ? 'approval' : status,
      awaitingApproval,
      showTaskCount,
      doneTasks: showTaskCount ? counts.done : null,
      totalTasks: showTaskCount ? counts.total : null,
      blockedTasks: showTaskCount ? counts.blocked : null,
      taskCountLabel: showTaskCount ? `${counts.done}/${counts.total}` : '…/…',
      updatedAt: (r && r.updated_at) || '',
      isActive: isActiveStatus(status),
      isTerminal: isTerminalStatus(status),
    };
  }

  function traceIdOf(run) {
    const meta = (run && run.meta) || {};
    return String(meta.last_trace_id || meta.trace_id || '');
  }

  /* 是否需要「强制再同步」（重拉详情 + 任务账本 + 消息流 + 重建 SSE）。
   *
   * remoteRun 为空（请求失败/被删）时返回 false：宁可不刷新，也不要清空当前视图。
   * 覆盖：本地无详情、status 变化、updated_at 变化、trace_id 变化、事件/子代理条数变化、
   * 任务账本 (total/done/blocked) 变化、本地终态但后端又回到 running/queued（外部追问、
   * resume 或后端重启续跑）、以及终态文案（final_response）变化。
   */
  function needsResync(localRun, remoteRun, localTasks, remoteTasks) {
    if (!remoteRun || !remoteRun.id) return false;
    if (!localRun || !localRun.id) return true;
    if (localRun.id !== remoteRun.id) return true;

    const localStatus = localRun.status || '';
    const remoteStatus = remoteRun.status || '';
    if (localStatus !== remoteStatus) return true;
    // 本地以为是终态、后端已经又跑起来了（最典型的「外部追问 / 后端重启」场景）
    if (isTerminalStatus(localStatus) && isActiveStatus(remoteStatus)) return true;

    if (String(localRun.updated_at || '') !== String(remoteRun.updated_at || '')) return true;
    if (traceIdOf(localRun) !== traceIdOf(remoteRun)) return true;

    if ((localRun.events || []).length !== (remoteRun.events || []).length) return true;
    if ((localRun.subagents || []).length !== (remoteRun.subagents || []).length) return true;
    if (String(localRun.final_response || '') !== String(remoteRun.final_response || '')) return true;

    // 任务账本变化（remoteTasks 未拉取时跳过，只做 run 级比对）
    if (Array.isArray(remoteTasks)) {
      const lc = taskCounts(localTasks);
      const rc = taskCounts(remoteTasks);
      if (lc.total !== rc.total || lc.done !== rc.done || lc.blocked !== rc.blocked) return true;
    }
    return false;
  }

  /* 是否应该（重新）建立 SSE 订阅。
   *
   * 后端活动态 + 本地没有指向该 run 的连接 → true（本地终态也不能作为拒绝理由：
   * followup/resume/后端重启会让后端回到 running/queued）。
   * 后端终态 → false（此时应该 closeStream，见 shouldCloseStream）。
   */
  function shouldResubscribe(localRun, remoteRun, hasEventSource, streamRunId, runId) {
    const remote = remoteRun || localRun || null;
    const targetId = runId || (remote && remote.id) || null;
    if (!targetId) return false;
    const status = (remote && remote.status) || '';
    if (!isActiveStatus(status)) return false;
    if (hasEventSource && streamRunId === targetId) return false;
    return true;
  }

  /* 是否应该关闭 SSE（并连带清掉 pending 的重连定时器，不留"幽灵流"）。 */
  function shouldCloseStream(remoteRun, hasEventSource, streamRunId, runId) {
    if (!remoteRun) return false;
    if (!isTerminalStatus(remoteRun.status)) return false;
    const targetId = runId || remoteRun.id || null;
    if (!targetId) return false;
    return Boolean(hasEventSource) || streamRunId === targetId;
  }

  window.MJ.uiSync = {
    TERMINAL_STATUSES,
    ACTIVE_STATUSES,
    SYNC_POLL_MS,
    isTerminalStatus,
    isActiveStatus,
    taskCounts,
    runView,
    needsResync,
    shouldResubscribe,
    shouldCloseStream,
  };
})();

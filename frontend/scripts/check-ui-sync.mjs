#!/usr/bin/env node
/*
 * BUG-UI-SYNC-01 前端状态同步回归校验（frontend/scripts/check-ui-sync.mjs）。
 *
 * 纯 Node ESM + 原生断言，只用 node: 内置能力；由 `npm run test:sync` 调用。
 * 校验对象是 frontend/src/js/ui_sync.js 暴露到 window.MJ.uiSync 的纯函数：
 *   - runView(run, tasks, tasksLoadedForRun, runId)
 *   - needsResync(localRun, remoteRun, localTasks, remoteTasks)
 *   - shouldResubscribe(localRun, remoteRun, hasEventSource, streamRunId, runId)
 *   - shouldCloseStream(remoteRun, hasEventSource, streamRunId, runId)
 * 这些函数都不进 DOM，所以这里给 globalThis.window 造空对象，按 main.js 的顺序
 * 先 import constants.js 再 import ui_sync.js（两者都是 IIFE，挂到 window.MJ）。
 *
 * 任一断言失败 → 打印中文原因并以退出码 1 结束；全部通过 → 打印 `ui sync ok`。
 */

let failures = 0;

function check(name, condition, detail) {
  if (condition) return true;
  failures += 1;
  console.error(`FAIL ${name}${detail ? `：${detail}` : ''}`);
  return false;
}

function checkEq(name, actual, expected) {
  return check(
    name,
    Object.is(actual, expected),
    `期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
  );
}

globalThis.window = {};
await import('../src/js/constants.js');
await import('../src/js/ui_sync.js');

const uiSync = globalThis.window.MJ && globalThis.window.MJ.uiSync;
if (!uiSync) {
  console.error('未找到 window.MJ.uiSync：ui_sync.js 未正确挂载到 window.MJ');
  process.exit(1);
}
const { runView, needsResync, shouldResubscribe, shouldCloseStream, SYNC_POLL_MS } = uiSync;

/* ------------------------------ 测试数据构造 ------------------------------ */

function mkRun(over = {}) {
  return {
    id: 'run-A',
    title: '会话 A',
    status: 'failed',
    updated_at: '2026-01-01T00:00:00Z',
    final_response: '',
    events: [],
    subagents: [],
    meta: {},
    ...over,
  };
}

const TASKS_4_9 = Array.from({ length: 9 }, (_, i) => ({ status: i < 4 ? 'done' : 'pending' }));
const TASKS_5_9 = Array.from({ length: 9 }, (_, i) => ({ status: i < 5 ? 'done' : 'pending' }));

/* --------------------------- ① runView 视图模型 --------------------------- */

// 任务账本归属校验：tasksLoadedForRun !== runId 时不得采信旧账本
{
  const view = runView(mkRun({ status: 'failed' }), TASKS_4_9, 'run-OTHER', 'run-A');
  checkEq('runView 归属不符时 showTaskCount=false', view.showTaskCount, false);
  checkEq('runView 归属不符时 doneTasks=null', view.doneTasks, null);
  checkEq('runView 归属不符时 totalTasks=null', view.totalTasks, null);
  checkEq('runView 归属不符时为占位 …/…', view.taskCountLabel, '…/…');
  checkEq('runView 状态标签失败', view.statusLabel, '失败');
}
{
  const view = runView(mkRun({ status: 'running' }), TASKS_4_9, 'run-A', 'run-A');
  checkEq('runView 归属一致时 showTaskCount=true', view.showTaskCount, true);
  checkEq('runView doneTasks=4', view.doneTasks, 4);
  checkEq('runView totalTasks=9', view.totalTasks, 9);
  checkEq('runView taskCountLabel=4/9', view.taskCountLabel, '4/9');
  checkEq('runView 状态标签执行中', view.statusLabel, '执行中');
  checkEq('runView isActive=true', view.isActive, true);
  checkEq('runView isTerminal=false', view.isTerminal, false);
}
{
  // 空账本：不显示 0/0 徽章
  const view = runView(mkRun({ status: 'completed' }), [], 'run-A', 'run-A');
  checkEq('runView 空账本 showTaskCount=false', view.showTaskCount, false);
  checkEq('runView 空账本 taskCountLabel=…/…', view.taskCountLabel, '…/…');
  checkEq('runView 完成态 isTerminal=true', view.isTerminal, true);
}
{
  // 待审批：活动态 + pending_approvals>0 → 标签为「待审批」，点样式 approval
  const view = runView(mkRun({ status: 'running', pending_approvals: 2 }), TASKS_4_9, 'run-A', 'run-A');
  checkEq('runView 待审批标签', view.statusLabel, '待审批');
  checkEq('runView 待审批 dotClass', view.dotClass, 'approval');
  checkEq('runView 待审批 awaitingApproval', view.awaitingApproval, true);
  // 终态即使带 pending_approvals 也不算待审批
  const done = runView(mkRun({ status: 'completed', pending_approvals: 2 }), [], 'run-A', 'run-A');
  checkEq('runView 终态不显示待审批', done.awaitingApproval, false);
  checkEq('runView 终态标签已完成', done.statusLabel, '已完成');
}
{
  // 第 5 个参数（state.pendingApprovals 数组长度）同样驱动待审批
  const view = runView(mkRun({ status: 'queued' }), [], 'run-A', 'run-A', 1);
  checkEq('runView 传入 pendingApprovals 生效', view.statusLabel, '待审批');
}

/* ---------------------- ② needsResync 是否需要再同步 ---------------------- */

checkEq('needsResync 远端为空（请求失败）→ false', needsResync(mkRun(), null, [], null), false);
checkEq('needsResync 本地无详情（stub）→ true', needsResync(null, mkRun(), [], null), true);
checkEq('needsResync 完全一致 → false', needsResync(mkRun({ status: 'completed' }), mkRun({ status: 'completed' }), TASKS_4_9, TASKS_4_9), false);
checkEq('needsResync status 变化 → true', needsResync(mkRun({ status: 'running' }), mkRun({ status: 'completed' }), [], null), true);
checkEq('needsResync updated_at 变化 → true', needsResync(mkRun({ updated_at: 't1' }), mkRun({ updated_at: 't2' }), [], null), true);
checkEq('needsResync trace_id 变化 → true', needsResync(mkRun({ meta: { last_trace_id: 'a' } }), mkRun({ meta: { last_trace_id: 'b' } }), [], null), true);
checkEq('needsResync 事件条数变化 → true', needsResync(mkRun({ events: [] }), mkRun({ events: [{ id: 1 }] }), [], null), true);
checkEq(
  'needsResync 本地终态 failed、远端 running（外部追问/重启续跑）→ true',
  needsResync(mkRun({ status: 'failed' }), mkRun({ status: 'running' }), TASKS_4_9, TASKS_4_9),
  true,
);
checkEq(
  'needsResync 本地 running、远端终态 completed → true',
  needsResync(mkRun({ status: 'running' }), mkRun({ status: 'completed' }), [], null),
  true,
);
checkEq('needsResync 任务数 done 变化 → true', needsResync(mkRun(), mkRun(), TASKS_4_9, TASKS_5_9), true);
checkEq(
  'needsResync 任务 total 变化 → true',
  needsResync(mkRun(), mkRun(), TASKS_4_9, TASKS_4_9.slice(0, 8)),
  true,
);
checkEq(
  'needsResync 未拉任务账本时只看 run 级（一致 → false）',
  needsResync(mkRun({ status: 'completed' }), mkRun({ status: 'completed' }), TASKS_4_9, null),
  false,
);
checkEq('needsResync runId 不同 → true', needsResync(mkRun({ id: 'run-A' }), mkRun({ id: 'run-B' }), [], null), true);

/* --------------------- ③ shouldResubscribe SSE 重订阅 --------------------- */

checkEq(
  'shouldResubscribe 本地终态 + 远端 running + 无连接 → true',
  shouldResubscribe(mkRun({ status: 'failed' }), mkRun({ status: 'running' }), false, null, 'run-A'),
  true,
);
checkEq(
  'shouldResubscribe 远端 queued + 无连接 → true',
  shouldResubscribe(mkRun({ status: 'failed' }), mkRun({ status: 'queued' }), false, null, 'run-A'),
  true,
);
checkEq(
  'shouldResubscribe 远端 running + 连接指向别的 run → true',
  shouldResubscribe(mkRun({ status: 'running' }), mkRun({ status: 'running' }), true, 'run-B', 'run-A'),
  true,
);
checkEq(
  'shouldResubscribe 远端 running + hasEventSource 但 streamRunId 为空 → true',
  shouldResubscribe(mkRun({ status: 'running' }), mkRun({ status: 'running' }), true, null, 'run-A'),
  true,
);
checkEq(
  'shouldResubscribe 远端 running + 已订阅同一 run → false',
  shouldResubscribe(mkRun({ status: 'running' }), mkRun({ status: 'running' }), true, 'run-A', 'run-A'),
  false,
);
checkEq(
  'shouldResubscribe 远端 completed → false',
  shouldResubscribe(mkRun({ status: 'failed' }), mkRun({ status: 'completed' }), false, null, 'run-A'),
  false,
);
checkEq(
  'shouldResubscribe 远端缺失 runId → false',
  shouldResubscribe(null, null, false, null, null),
  false,
);
checkEq(
  'shouldResubscribe remoteRun 为空时退化用 localRun（running → true）',
  shouldResubscribe(mkRun({ status: 'running' }), null, false, null, 'run-A'),
  true,
);

/* --------------------- ④ shouldCloseStream 关流判定 --------------------- */

checkEq(
  'shouldCloseStream 远端终态 + 有连接 → true',
  shouldCloseStream(mkRun({ status: 'completed' }), true, 'run-A', 'run-A'),
  true,
);
checkEq(
  'shouldCloseStream 远端终态 + 无连接但仍有 pending 重连（streamRunId 命中）→ true',
  shouldCloseStream(mkRun({ status: 'failed' }), false, 'run-A', 'run-A'),
  true,
);
checkEq(
  'shouldCloseStream 远端终态 + 连接属于别的 run → false',
  shouldCloseStream(mkRun({ status: 'failed' }), false, 'run-B', 'run-A'),
  false,
);
checkEq(
  'shouldCloseStream 远端 running → false（不能断流）',
  shouldCloseStream(mkRun({ status: 'running' }), true, 'run-A', 'run-A'),
  false,
);

/* --------------------------- ⑤ 轮询间隔合理性 --------------------------- */

check(
  'SYNC_POLL_MS 落在 5–15 秒区间',
  Number.isFinite(SYNC_POLL_MS) && SYNC_POLL_MS >= 5000 && SYNC_POLL_MS <= 15000,
  `实际 ${SYNC_POLL_MS}`,
);

if (failures > 0) {
  console.error(`ui sync 校验失败：${failures} 条断言未通过`);
  process.exit(1);
}
console.log('ui sync ok');

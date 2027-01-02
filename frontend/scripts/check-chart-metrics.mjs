#!/usr/bin/env node
/*
 * BUG-CHART-01 前端回归校验（frontend/scripts/check-chart-metrics.mjs）。
 *
 * 纯 Node ESM + 原生断言，只用 node: 内置能力，不引第三方依赖；由 `npm run test:chart` 调用。
 * 校验对象是 frontend/src/js/inspector.js 里的
 *   - computeTrajectoryMetrics(run, state)
 *   - renderContextCacheSvg(run, metrics, state)
 * 两个函数都是纯函数（不进 DOM），所以这里给 globalThis.window 造一个空对象，
 * 先 import constants.js 再 import inspector.js（两个文件都是 IIFE，挂到 window.MJ）。
 *
 * 覆盖用例（对应验收点 ①②③④ + 单点退化）：
 *   a) 主对话 3 次 + 2 个子代理各 2 次 llm_call：series 3 条、折线按代理分段、无跨代理连线
 *   b) cached_tokens > prompt_tokens 脏数据：命中率全部 clamp 到 ≤100，SVG y 坐标不越界
 *   c) ctxPct 不超过 100，maxCtxAxis 轨道内折线不越界
 *   d) spanMarkers 按位置升序（subs 顺序与 llm 序号相反）
 *   e) buckets = {} / 全 0 脏数据：四色 share 归一化到和为 1，Tools 不会占满整根柱子
 *   f) 单点序列退化：不崩、label 正确
 *
 * 任一断言失败 → 打印中文原因并以退出码 1 结束；全部通过 → 打印 `chart metrics ok`。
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

function checkNear(name, actual, expected, eps = 1e-6) {
  const ok = Number.isFinite(actual) && Math.abs(actual - expected) <= eps;
  return check(name, ok, `期望 ≈${expected}（容差 ${eps}），实际 ${actual}`);
}

/* ------------------------------ 测试数据构造 ------------------------------ */

const CTX_WINDOW = 128_000;

function stateOf(over = {}) {
  return {
    chartScope: 'all',
    chartMode: 'split',
    meta: { provider: { context_window_tokens: CTX_WINDOW } },
    ...over,
  };
}

function llmEvent({
  agent,
  ts,
  prompt = 10_000,
  cached = 0,
  completion = 200,
  ctxWindow = CTX_WINDOW,
  isSubagent = false,
  buckets,
  turn = 1,
  step = 1,
  agentLabel,
} = {}) {
  const data = {
    prompt_tokens: prompt,
    completion_tokens: completion,
    cached_tokens: cached,
    context_window_tokens: ctxWindow,
    turn_index: turn,
    step_in_turn: step,
    is_subagent: isSubagent,
    agent_label: agentLabel || agent,
    duration_ms: 120,
  };
  if (buckets !== undefined) data.buckets = buckets;
  return { type: 'llm_call', agent, ts, message: `llm_call ${agent}`, data };
}

function runOf(events, subagents = []) {
  return {
    id: 'run-chart-test',
    model: 'test-model',
    status: 'completed',
    created_at: '2026-01-01T00:00:00Z',
    events,
    subagents,
  };
}

/* ------------------------------ SVG 解析辅助 ------------------------------ */

function parsePolylines(svg) {
  const out = [];
  const re = /<polyline\b([^>]*?)\/>/g;
  let m;
  while ((m = re.exec(svg)) !== null) {
    const attrs = m[1];
    const agent = /data-agent="([^"]*)"/.exec(attrs);
    const stroke = /\bstroke="([^"]*)"/.exec(attrs);
    const ptsAttr = /points="([^"]*)"/.exec(attrs);
    const coords = ptsAttr && ptsAttr[1].trim()
      ? ptsAttr[1].trim().split(/\s+/).map((pair) => {
        const [x, y] = pair.split(',').map(Number);
        return { x, y };
      })
      : [];
    out.push({
      agent: agent ? agent[1] : null,
      stroke: stroke ? stroke[1] : '',
      coords,
      raw: m[0],
    });
  }
  return out;
}

function parseCircles(svg) {
  const out = [];
  const re = /<circle\b([^>]*?)\/>/g;
  let m;
  while ((m = re.exec(svg)) !== null) {
    const attrs = m[1];
    const agent = /data-agent="([^"]*)"/.exec(attrs);
    out.push({
      agent: agent ? agent[1] : null,
      cx: Number((/\bcx="([^"]*)"/.exec(attrs) || [])[1]),
      cy: Number((/\bcy="([^"]*)"/.exec(attrs) || [])[1]),
    });
  }
  return out;
}

// 只取柱状图的分段 rect（带 fill="var(--tix-...)"）；clipPath 里的 rect 没有 fill，不会被算进来。
function parseBarRects(svg) {
  const out = [];
  const re = /<rect\b([^>]*?)\/>/g;
  let m;
  while ((m = re.exec(svg)) !== null) {
    const attrs = m[1];
    const fill = /\bfill="([^"]*)"/.exec(attrs);
    if (!fill || !fill[1].includes('--tix-')) continue;
    out.push({
      y: Number((/\by="([^"]*)"/.exec(attrs) || [])[1]),
      height: Number((/\bheight="([^"]*)"/.exec(attrs) || [])[1]),
      fill: fill[1],
    });
  }
  return out;
}

function countMatches(text, re) {
  const m = text.match(re);
  return m ? m.length : 0;
}

/**
 * 断言 SVG 里所有绘图坐标都在轨道范围内。
 * 折线 / 圆点要求落在 [topY + 0.75, botY - 0.75]（描边不被裁），柱状 rect 允许贴到轴线上。
 */
function assertSvgBounds(label, svg, tracks) {
  const minTop = Math.min(...tracks.map((t) => t[0]));
  const maxBot = Math.max(...tracks.map((t) => t[1]));

  for (const line of parsePolylines(svg)) {
    for (const c of line.coords) {
      check(
        `${label} 折线 y 不越界（agent=${line.agent}）`,
        c.y >= minTop + 0.75 && c.y <= maxBot - 0.75,
        `y=${c.y} 不在 [${minTop + 0.75}, ${maxBot - 0.75}]`,
      );
      check(`${label} 折线 y 有限`, Number.isFinite(c.y), `y=${c.y}`);
    }
  }
  for (const c of parseCircles(svg)) {
    check(
      `${label} 圆点 cy 不越界（agent=${c.agent}）`,
      c.cy >= minTop + 0.75 && c.cy <= maxBot - 0.75,
      `cy=${c.cy} 不在 [${minTop + 0.75}, ${maxBot - 0.75}]`,
    );
  }
  for (const r of parseBarRects(svg)) {
    check(
      `${label} 柱段 y 不越界`,
      r.y >= minTop - 0.05 && r.y <= maxBot + 0.05,
      `y=${r.y} 不在 [${minTop}, ${maxBot}]`,
    );
    check(`${label} 柱段高度非负`, r.height >= 0, `height=${r.height}`);
  }
}

const SPLIT_TRACKS = [[18, 76], [92, 150]];
const FUSED_TRACKS = [[18, 108]];

/* --------------------------------- 主流程 --------------------------------- */

globalThis.window = {};
await import('../src/js/constants.js');
await import('../src/js/inspector_metrics.js');
await import('../src/js/inspector_chart.js');
await import('../src/js/inspector.js');
const { computeTrajectoryMetrics, renderContextCacheSvg } = globalThis.window.MJ.inspector;

/* ===== 用例 a：主对话 3 次 + 2 个子代理各 2 次，按 agent 分段 ===== */
{
  const events = [
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:01Z', prompt: 10_000, cached: 0, turn: 1, step: 1 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:02Z', prompt: 11_000, cached: 9_000, turn: 1, step: 2 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:03Z', prompt: 12_000, cached: 10_000, turn: 2, step: 1 }),
    llmEvent({ agent: 'sa-a', ts: '2026-01-01T00:00:04Z', prompt: 5_000, cached: 0, isSubagent: true, agentLabel: 'Nova' }),
    llmEvent({ agent: 'sa-a', ts: '2026-01-01T00:00:05Z', prompt: 5_500, cached: 3_000, isSubagent: true, agentLabel: 'Nova' }),
    llmEvent({ agent: 'sa-b', ts: '2026-01-01T00:00:06Z', prompt: 4_000, cached: 0, isSubagent: true, agentLabel: 'Atlas' }),
    llmEvent({ agent: 'sa-b', ts: '2026-01-01T00:00:07Z', prompt: 4_400, cached: 2_000, isSubagent: true, agentLabel: 'Atlas' }),
  ];
  const run = runOf(events, [
    { id: 'sa-a', role: 'Nova', agent_type: 'explorer', started_at: '2026-01-01T00:00:04Z' },
    { id: 'sa-b', role: 'Atlas', agent_type: 'architect', started_at: '2026-01-01T00:00:06Z' },
  ]);

  const stateAll = stateOf({ chartScope: 'all', chartMode: 'split' });
  const metricsAll = computeTrajectoryMetrics(run, stateAll);

  checkEq('a) all 模式 points 数量', metricsAll.points.length, 7);
  checkEq('a) all 模式 series 数量', metricsAll.series.length, 3);
  checkEq('a) 主 Agent 系列排最前', metricsAll.series[0].agentId, 'main-agent');
  check('a) 主 Agent 系列 isSubagent === false', metricsAll.series[0].isSubagent === false);
  checkEq('a) 子代理顺序 1', metricsAll.series[1].agentId, 'sa-a');
  checkEq('a) 子代理顺序 2', metricsAll.series[2].agentId, 'sa-b');
  checkEq('a) 系列点数 = [3,2,2]', JSON.stringify(metricsAll.series.map((s) => s.points.length)), '[3,2,2]');
  checkEq(
    'a) all 模式 label 用 #idx',
    JSON.stringify(metricsAll.series[0].points.map((p) => p.label)),
    '["#1","#2","#3"]',
  );
  checkEq(
    'a) 子代理点位沿用全局 #idx',
    JSON.stringify(metricsAll.series[1].points.map((p) => p.label)),
    '["#4","#5"]',
  );

  const svgSplit = renderContextCacheSvg(run, metricsAll, stateAll);
  const lines = parsePolylines(svgSplit);
  const cacheLines = lines.filter((l) => l.stroke === 'var(--tix-info)');
  const ctxLines = lines.filter((l) => l.stroke === 'var(--tix-warning)');

  checkEq('a) split 模式 Cache polyline 数量 = series 数', cacheLines.length, 3);
  checkEq('a) split 模式 Context polyline 数量 = series 数', ctxLines.length, 3);

  const seriesPointCount = new Map(metricsAll.series.map((s) => [s.agentId, s.points.length]));
  for (const line of lines) {
    check(
      'a) 每条 polyline 只带单一 data-agent',
      typeof line.agent === 'string' && seriesPointCount.has(line.agent),
      `data-agent=${line.agent}`,
    );
    // 折线点数必须等于该代理自己的点数 —— 若跨代理连线，点数会多于本代理点数。
    check(
      `a) polyline 不跨代理连线（agent=${line.agent}）`,
      line.coords.length === seriesPointCount.get(line.agent),
      `折线点数 ${line.coords.length} ≠ 该代理点数 ${seriesPointCount.get(line.agent)}`,
    );
    // x 必须严格递增（同一系列内按全量序号排布）。
    for (let i = 1; i < line.coords.length; i += 1) {
      check(
        'a) 折线 x 严格递增',
        line.coords[i].x > line.coords[i - 1].x,
        `x[${i}]=${line.coords[i].x} <= x[${i - 1}]=${line.coords[i - 1].x}`,
      );
    }
  }
  const cacheAgents = new Set(cacheLines.map((l) => l.agent));
  checkEq('a) Cache 折线的 agent 集合 = 3 个系列', cacheAgents.size, 3);
  checkEq('a) split 模式 clipPath 数量 = 轨道数', countMatches(svgSplit, /<clipPath\b/g), 2);
  checkEq(
    'a) split 模式 clip-path 引用数量 = 轨道数',
    countMatches(svgSplit, /clip-path="url\(#/g),
    2,
  );
  check('a) SVG 内含「独立冷启动」说明', svgSplit.includes('独立冷启动'));
  assertSvgBounds('a) split', svgSplit, SPLIT_TRACKS);

  // fused 模式同样按 series 分段
  const stateFused = stateOf({ chartScope: 'all', chartMode: 'fused' });
  const svgFused = renderContextCacheSvg(run, metricsAll, stateFused);
  const fusedLines = parsePolylines(svgFused);
  checkEq('a) fused 模式 Cache polyline 数量 = series 数', fusedLines.filter((l) => l.stroke === 'var(--tix-info)').length, 3);
  checkEq('a) fused 模式 Context polyline 数量 = series 数', fusedLines.filter((l) => l.stroke === 'var(--tix-warning)').length, 3);
  checkEq('a) fused 模式 clipPath 数量 = 1', countMatches(svgFused, /<clipPath\b/g), 1);
  assertSvgBounds('a) fused', svgFused, FUSED_TRACKS);

  // 默认视角（主对话）：只保留主 Agent 一条 series，标签用 T{turn}·S{step}
  const stateMain = stateOf({ chartScope: 'main', chartMode: 'split' });
  const metricsMain = computeTrajectoryMetrics(run, stateMain);
  checkEq('a) main 模式 series 数量 = 1', metricsMain.series.length, 1);
  checkEq('a) main 模式 series 点数', metricsMain.series[0].points.length, 3);
  checkEq(
    'a) main 模式 label 用 T{turn}·S{step}',
    JSON.stringify(metricsMain.series[0].points.map((p) => p.label)),
    '["T1·S1","T1·S2","T2·S1"]',
  );
}

/* ===== 用例 b：cached_tokens > prompt_tokens 的脏数据 ===== */
{
  const events = [
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:01Z', prompt: 1_000, cached: 5_000, turn: 1, step: 1 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:02Z', prompt: 0, cached: 200, turn: 1, step: 1 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:03Z', prompt: 1_000, cached: -300, turn: 2, step: 2 }),
  ];
  const run = runOf(events);
  const state = stateOf({ chartScope: 'all', chartMode: 'split' });
  const metrics = computeTrajectoryMetrics(run, state);

  for (const p of metrics.points) {
    check(`b) hitPct ≤ 100（${p.label}）`, p.hitPct <= 100 && p.hitPct >= 0, `hitPct=${p.hitPct}`);
    check(`b) ctxPct ≤ 100（${p.label}）`, p.ctxPct <= 100 && p.ctxPct >= 0, `ctxPct=${p.ctxPct}`);
    check(`b) hitPct/ctxPct 有限（${p.label}）`, Number.isFinite(p.hitPct) && Number.isFinite(p.ctxPct));
  }
  checkEq('b) 单点 hitPct 封顶 100', metrics.points[0].hitPct, 100);
  checkEq('b) prompt=0 时 hitPct 为 0', metrics.points[1].hitPct, 0);
  checkEq('b) 负 cached 时 hitPct 归零', metrics.points[2].hitPct, 0);
  checkEq('b) cacheHitPct 封顶 100', metrics.cacheHitPct, 100);
  checkEq('b) allCacheHitPct 封顶 100', metrics.allCacheHitPct, 100);
  checkEq('b) warmCacheHitPct 负值归零', metrics.warmCacheHitPct, 0);
  check(
    'b) 聚合命中率均在 [0,100] 且有限',
    [metrics.cacheHitPct, metrics.warmCacheHitPct, metrics.allCacheHitPct, metrics.peakCtxPct]
      .every((v) => Number.isFinite(v) && v >= 0 && v <= 100),
    `cache=${metrics.cacheHitPct} warm=${metrics.warmCacheHitPct} all=${metrics.allCacheHitPct} peak=${metrics.peakCtxPct}`,
  );

  const svg = renderContextCacheSvg(run, metrics, state);
  assertSvgBounds('b) split', svg, SPLIT_TRACKS);
  const svgFused = renderContextCacheSvg(run, metrics, stateOf({ chartMode: 'fused' }));
  assertSvgBounds('b) fused', svgFused, FUSED_TRACKS);
}

/* ===== 用例 c：ctxPct 不超过 100，maxCtxAxis 轨道不越界 ===== */
{
  const events = [
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:01Z', prompt: 500_000, cached: 10_000, turn: 1, step: 1 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:02Z', prompt: 200_000, cached: 150_000, turn: 1, step: 2 }),
  ];
  const run = runOf(events);
  const state = stateOf({ chartScope: 'all', chartMode: 'split' });
  const metrics = computeTrajectoryMetrics(run, state);

  check('c) 所有点 ctxPct ≤ 100', metrics.points.every((p) => p.ctxPct <= 100), JSON.stringify(metrics.points.map((p) => p.ctxPct)));
  checkEq('c) 超窗 prompt 封顶 100%', metrics.points[0].ctxPct, 100);
  checkEq('c) peakCtxPct 封顶 100', metrics.peakCtxPct, 100);

  const expectedAxis = Math.max(20, Math.ceil((100 * 1.25) / 5) * 5);
  checkEq('c) 预期 maxCtxAxis', expectedAxis, 125);
  const svg = renderContextCacheSvg(run, metrics, state);
  check('c) SVG 使用 maxCtxAxis 刻度', svg.includes(`${expectedAxis}%`), '未找到 125% 刻度文本');
  assertSvgBounds('c) split', svg, SPLIT_TRACKS);
  const svgFused = renderContextCacheSvg(run, metrics, stateOf({ chartMode: 'fused' }));
  assertSvgBounds('c) fused', svgFused, FUSED_TRACKS);
}

/* ===== 用例 d：spanMarkers 按位置升序 ===== */
{
  // subs 顺序 [sa-a, sa-b, sa-c]，但它们在 allPoints 中首次出现的序号依次是 #1 / #7 / #6。
  // 旧实现按 subs 顺序输出 → S1 @ #1 · S2 @ #7 · S3 @ #6；修复后应为 S1 @ #1 · S3 @ #6 · S2 @ #7。
  const events = [
    llmEvent({ agent: 'sa-a', ts: '2026-01-01T00:00:01Z', prompt: 3_000, cached: 0, isSubagent: true }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:02Z', prompt: 9_000, cached: 0, turn: 1, step: 1 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:03Z', prompt: 9_000, cached: 7_000, turn: 1, step: 2 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:04Z', prompt: 9_000, cached: 8_000, turn: 2, step: 1 }),
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:05Z', prompt: 9_000, cached: 8_500, turn: 2, step: 2 }),
    llmEvent({ agent: 'sa-c', ts: '2026-01-01T00:00:06Z', prompt: 3_000, cached: 0, isSubagent: true }),
    llmEvent({ agent: 'sa-b', ts: '2026-01-01T00:00:07Z', prompt: 3_000, cached: 0, isSubagent: true }),
  ];
  const run = runOf(events, [
    { id: 'sa-a', role: 'A', agent_type: 'explorer', started_at: '2026-01-01T00:00:01Z' },
    { id: 'sa-b', role: 'B', agent_type: 'architect', started_at: '2026-01-01T00:00:07Z' },
    { id: 'sa-c', role: 'C', agent_type: 'coder', started_at: '2026-01-01T00:00:06Z' },
  ]);
  const metrics = computeTrajectoryMetrics(run, stateOf({ chartScope: 'all', chartMode: 'split' }));

  checkEq('d) spanMarkers 数量', metrics.spanMarkers.length, 3);
  checkEq(
    'd) spanMarkers 位置升序',
    JSON.stringify(metrics.spanMarkers.map((m) => m.atIdx)),
    '[1,6,7]',
  );
  checkEq(
    'd) spanMarkers 顺序 = S1 @ #1 · S3 @ #6 · S2 @ #7',
    JSON.stringify(metrics.spanMarkers.map((m) => `${m.label} @ ${m.at}`)),
    '["S1 @ #1","S3 @ #6","S2 @ #7"]',
  );
}

/* ===== 用例 e：buckets = {} / 全 0 脏数据 ===== */
{
  const events = [
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:01Z', prompt: 20_000, cached: 0, turn: 1, step: 1, buckets: {} }),
    llmEvent({
      agent: 'main-agent',
      ts: '2026-01-01T00:00:02Z',
      prompt: 24_000,
      cached: 20_000,
      turn: 1,
      step: 2,
      buckets: { system: 0, user: 0, history: 0, tools: 0 },
    }),
  ];
  const run = runOf(events);
  const state = stateOf({ chartScope: 'all', chartMode: 'split' });
  const metrics = computeTrajectoryMetrics(run, state);

  for (const p of metrics.points) {
    const sum = p.sysShare + p.usrShare + p.histShare + p.toolShare;
    checkNear(`e) 四色 share 归一化后和为 1（${p.label}）`, sum, 1, 1e-9);
    checkNear(`e) system 回落默认权重 0.3（${p.label}）`, p.sysShare, 0.3, 1e-9);
    checkNear(`e) user 回落默认权重 0.3（${p.label}）`, p.usrShare, 0.3, 1e-9);
    checkNear(`e) history 回落默认权重 0.2（${p.label}）`, p.histShare, 0.2, 1e-9);
    checkNear(`e) tools 回落默认权重 0.2（${p.label}）`, p.toolShare, 0.2, 1e-9);
    check(`e) toolShare < 1（${p.label}）`, p.toolShare < 1, `toolShare=${p.toolShare}`);
  }

  // 非有限数 / 负值 / 字符串脏数据也要归一化到和为 1
  const dirtyRun = runOf([
    llmEvent({
      agent: 'main-agent',
      ts: '2026-01-01T00:00:01Z',
      prompt: 10_000,
      cached: 5_000,
      turn: 1,
      step: 1,
      buckets: { system: -50, user: 'abc', history: Number.POSITIVE_INFINITY, tools: 40 },
    }),
  ]);
  const dirtyMetrics = computeTrajectoryMetrics(dirtyRun, state);
  const dp = dirtyMetrics.points[0];
  checkNear('e) 脏 buckets 归一化后和为 1', dp.sysShare + dp.usrShare + dp.histShare + dp.toolShare, 1, 1e-9);
  check('e) 脏 buckets 无 NaN', [dp.sysShare, dp.usrShare, dp.histShare, dp.toolShare].every(Number.isFinite));
  checkNear('e) 脏 buckets 只剩 tools=1', dp.toolShare, 1, 1e-9);

  // 渲染层：Tools 柱子高度必须严格小于整根柱子高度
  const svg = renderContextCacheSvg(run, metrics, state);
  const rects = parseBarRects(svg).filter((r) => r.fill === 'var(--tix-warning)');
  checkEq('e) 每根柱子都切出 Tools 段', rects.length, 2);
  const allRects = parseBarRects(svg);
  checkEq('e) 柱子共 2 根 × 4 段', allRects.length, 8);
  for (let i = 0; i < 2; i += 1) {
    const group = allRects.slice(i * 4, i * 4 + 4);
    const totalH = group.reduce((s, r) => s + r.height, 0);
    const toolH = group[3].height;
    check(
      `e) Tools 柱高 < 总高（第 ${i + 1} 根）`,
      toolH < totalH && toolH > 0,
      `toolH=${toolH} totalH=${totalH}`,
    );
    checkNear(`e) Tools 占比 ≈ 20%（第 ${i + 1} 根）`, toolH / totalH, 0.2, 0.01);
  }
}

/* ===== 用例 f：单点序列退化 ===== */
{
  const events = [
    llmEvent({ agent: 'main-agent', ts: '2026-01-01T00:00:01Z', prompt: 6_400, cached: 3_200, turn: 1, step: 1 }),
  ];
  const run = runOf(events);

  const stateAll = stateOf({ chartScope: 'all', chartMode: 'split' });
  const metricsAll = computeTrajectoryMetrics(run, stateAll);
  checkEq('f) 单点 points 数量', metricsAll.points.length, 1);
  checkEq('f) 单点 series 数量', metricsAll.series.length, 1);
  checkEq('f) 单点 label = #1', metricsAll.points[0].label, '#1');
  checkEq('f) 单点 hitPct = 50', metricsAll.points[0].hitPct, 50);
  checkEq('f) 单点 cacheHitPct = 50', metricsAll.cacheHitPct, 50);

  const svgAll = renderContextCacheSvg(run, metricsAll, stateAll);
  check('f) 单点不画折线', parsePolylines(svgAll).length === 0);
  checkEq('f) 单点画 2 个圆点（Context + Cache）', parseCircles(svgAll).length, 2);
  check('f) 单点 x 轴标签用 #1', svgAll.includes('>#1<'));
  assertSvgBounds('f) split', svgAll, SPLIT_TRACKS);

  const stateMain = stateOf({ chartScope: 'main', chartMode: 'fused' });
  const metricsMain = computeTrajectoryMetrics(run, stateMain);
  checkEq('f) main 模式单点 label = T1·S1', metricsMain.points[0].label, 'T1·S1');
  const svgMain = renderContextCacheSvg(run, metricsMain, stateMain);
  check('f) fused 单点 x 轴标签用 T1·S1', svgMain.includes('>T1·S1<'));
  check('f) fused 单点同样不画折线', parsePolylines(svgMain).length === 0);
  assertSvgBounds('f) fused', svgMain, FUSED_TRACKS);
}

/* ------------------------------- 结果汇总 ------------------------------- */

if (failures > 0) {
  console.error(`\nchart metrics 校验失败：${failures} 条断言未通过`);
  process.exit(1);
}
console.log('chart metrics ok');

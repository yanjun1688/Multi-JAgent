/* Multi-JAgent — Inspector Trajectory & Context Bucket Metrics */
(() => {
  'use strict';
  window.MJ = window.MJ || {};

  // 百分比统一收敛到 [0, 100]：非数值、NaN、±Infinity 一律视为 0，负值归零、超限封顶。
  function clampPct(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return 0;
    return Math.min(100, Math.max(0, num));
  }

  // 分桶缺省占比：后端未提供 buckets 或提供脏数据时的兜底（与后端 telemetry.py 四桶同量级）。
  const DEFAULT_BUCKET_SHARES = { system: 0.3, user: 0.3, history: 0.2, tools: 0.2 };

  // 归一化四色分桶占比：缺失 / {} / 全 0 / 非有限数 / 负值 → 回落默认权重；
  // 否则先按 sum 归一化，再把每个占比 clamp 到 [0, 1]，最后重新归一化到「和 === 1」。
  function normalizeBuckets(raw) {
    const src = raw && typeof raw === 'object' ? raw : {};
    const pos = (v) => {
      const n = Number(v);
      return Number.isFinite(n) && n > 0 ? n : 0;
    };
    const raw4 = {
      system: pos(src.system),
      user: pos(src.user),
      history: pos(src.history),
      tools: pos(src.tools),
    };
    const total = raw4.system + raw4.user + raw4.history + raw4.tools;
    if (!(total > 0)) return { ...DEFAULT_BUCKET_SHARES };
    const clamped = {
      system: Math.min(1, raw4.system / total),
      user: Math.min(1, raw4.user / total),
      history: Math.min(1, raw4.history / total),
      tools: Math.min(1, raw4.tools / total),
    };
    const sum = clamped.system + clamped.user + clamped.history + clamped.tools;
    if (!(sum > 0)) return { ...DEFAULT_BUCKET_SHARES };
    return {
      system: clamped.system / sum,
      user: clamped.user / sum,
      history: clamped.history / sum,
      tools: clamped.tools / sum,
    };
  }

  // 多代理序列的描边透明度：主 Agent 不透明，其余依次递减，避免多条折线糊在一起。
  function seriesOpacity(index) {
    if (!(index > 0)) return 1;
    return Math.max(0.45, Number((0.95 - index * 0.15).toFixed(2)));
  }

  function computeTrajectoryMetrics(run, state) {
    const events = run?.events || [];
    const subs = run?.subagents || [];
    const llmCalls = events.filter((e) => e.type === 'llm_call');
    const contextWindow = Math.max(1, Number(state?.meta?.provider?.context_window_tokens) || 128_000);
    const summaryUsage = events
      .filter((e) => e.type === 'context_compacted' && e.data?.phase === 'summary' && e.data?.usage)
      .map((e) => e.data.usage);

    let allPoints = [];
    if (llmCalls.length) {
      allPoints = llmCalls.map((ev, idx) => {
        const d = ev.data || {};
        const promptTok = Number(d.prompt_tokens) || 0;
        const compTok = Number(d.completion_tokens) || 0;
        const cachedTok = Number(d.cached_tokens) || 0;
        const ctxWindow = Math.max(1, Number(d.context_window_tokens) || contextWindow);
        const ctxThreshold = Number(d.context_threshold_tokens) || 0;
        const turnIndex = Math.max(1, Number(d.turn_index) || 1);
        const stepInTurn = Math.max(1, Number(d.step_in_turn ?? d.turn) || 1);
        const hitPct = promptTok > 0 ? clampPct((cachedTok / promptTok) * 100) : 0;
        const ctxPct = clampPct((promptTok / ctxWindow) * 100);
        const buckets = normalizeBuckets(d.buckets);
        return {
          idx: idx + 1,
          label: `C${idx + 1}`,
          step: Number(d.step) || null,
          turnIndex,
          stepInTurn,
          agentId: ev.agent || (d.is_subagent ? 'subagent' : 'main-agent'),
          agent: d.agent_label || ev.agent || 'agent',
          promptTok,
          compTok,
          cachedTok,
          hitPct,
          ctxPct,
          ctxWindow,
          ctxThreshold,
          durationMs: Number(d.duration_ms) || 0,
          tps: Number(d.throughput_tps) || 0,
          sysShare: buckets.system,
          usrShare: buckets.user,
          histShare: buckets.history,
          toolShare: buckets.tools,
          isSubagent: Boolean(d.is_subagent),
          ts: ev.ts,
        };
      });
    } else if (subs.length) {
      allPoints = subs.map((sa, idx) => {
        const turns = Math.max(1, Number(sa.turns) || 1);
        const avgInTok = Math.round((Number(sa.input_tokens) || 0) / turns);
        const avgOutTok = Math.round((Number(sa.output_tokens) || 0) / turns);
        const ctxPct = clampPct((avgInTok / contextWindow) * 100);
        return {
          idx: idx + 1,
          label: `S${idx + 1}`,
          agentId: sa.id || `sa-${idx + 1}`,
          agent: sa.role || sa.agent_type || 'subagent',
          promptTok: avgInTok,
          compTok: avgOutTok,
          cachedTok: 0,
          hitPct: 0,
          ctxPct,
          durationMs: 0,
          tps: 0,
          sysShare: 0.25,
          usrShare: 0.2,
          histShare: 0.35,
          toolShare: 0.2,
          isSubagent: true,
          ts: sa.started_at || sa.created_at,
        };
      });
    } else {
      const inTok = Number(run?.input_tokens) || 0;
      const outTok = Number(run?.output_tokens) || 0;
      allPoints = [{
        idx: 1,
        label: 'C1',
        agentId: 'main-agent',
        agent: 'main-agent',
        promptTok: inTok,
        compTok: outTok,
        cachedTok: 0,
        hitPct: 0,
        ctxPct: clampPct((inTok / contextWindow) * 100),
        durationMs: 0,
        tps: 0,
        sysShare: 0.3,
        usrShare: 0.3,
        histShare: 0.2,
        toolShare: 0.2,
        isSubagent: false,
        ts: run?.created_at,
      }];
    }

    const mainPoints = allPoints.filter((p) => !p.isSubagent);
    const isMainScope = state.chartScope === 'main' && mainPoints.length > 0;
    const activePoints = isMainScope ? mainPoints : allPoints;
    const pointLabel = (p) => (isMainScope ? `T${p.turnIndex}·S${p.stepInTurn}` : `#${p.idx}`);
    const points = activePoints.map((p) => ({ ...p, label: pointLabel(p) }));

    const seriesMap = new Map();
    for (const p of points) {
      const key = p.agentId || 'agent';
      let entry = seriesMap.get(key);
      if (!entry) {
        entry = { agentId: key, agent: p.agent || key, isSubagent: Boolean(p.isSubagent), points: [] };
        seriesMap.set(key, entry);
      }
      entry.points.push(p);
    }
    const grouped = [...seriesMap.values()];
    const series = grouped.filter((s) => !s.isSubagent).concat(grouped.filter((s) => s.isSubagent));

    const sumPromptAll = allPoints.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedAll = allPoints.reduce((s, p) => s + p.cachedTok, 0);
    const sumCompAll = allPoints.reduce((s, p) => s + p.compTok, 0);
    const totalDurMs = allPoints.reduce((s, p) => s + p.durationMs, 0);
    const allCacheHitPct = clampPct(sumPromptAll > 0 ? (sumCachedAll / sumPromptAll) * 100 : 0);

    const sumPromptScope = points.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedScope = points.reduce((s, p) => s + p.cachedTok, 0);
    const cacheHitPct = clampPct(sumPromptScope > 0 ? (sumCachedScope / sumPromptScope) * 100 : 0);
    const warmPoints = points.filter((p) => p.stepInTurn > 1);
    const sumPromptWarm = warmPoints.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedWarm = warmPoints.reduce((s, p) => s + p.cachedTok, 0);
    const warmCacheHitPct = clampPct(sumPromptWarm > 0 ? (sumCachedWarm / sumPromptWarm) * 100 : cacheHitPct);
    const peakCtxPct = clampPct(Math.max(0, ...points.map((p) => clampPct(p.ctxPct))));
    const peakPoint = points.reduce((best, p) => (!best || p.ctxPct > best.ctxPct ? p : best), null);
    const avgTps = totalDurMs >= 50 ? (sumCompAll / (totalDurMs / 1000)) : 0;

    let cacheBreaks = 0;
    const lastByAgent = {};
    for (const p of points) {
      const prev = lastByAgent[p.agentId];
      if (prev) {
        const cachedDropped = prev.cachedTok > 0 && p.cachedTok < prev.cachedTok * 0.85;
        if (cachedDropped && (prev.hitPct - p.hitPct) >= 15) {
          cacheBreaks += 1;
        }
      }
      lastByAgent[p.agentId] = p;
    }

    const spanMarkers = [];
    if (llmCalls.length && subs.length) {
      subs.forEach((sa, sIdx) => {
        let targetPoint = null;
        if (isMainScope) {
          const saTs = Date.parse(sa.started_at || sa.created_at || '') || 0;
          let targetIdx = mainPoints.findIndex((mp) => (Date.parse(mp.ts || '') || 0) >= saTs);
          if (targetIdx < 0) targetIdx = mainPoints.length - 1;
          targetPoint = mainPoints[targetIdx];
        } else {
          targetPoint = points.find((p) => p.isSubagent && p.agentId === sa.id) || null;
        }
        if (targetPoint) {
          spanMarkers.push({
            label: `S${sIdx + 1}`,
            role: sa.role || sa.agent_type || 'SubAgent',
            at: pointLabel(targetPoint),
            atIdx: Number(targetPoint.idx) || 0,
          });
        }
      });
      spanMarkers.sort((a, b) => a.atIdx - b.atIdx);
    }

    const summaryCostUsd = summaryUsage.reduce((s, u) => s + (Number(u.cost_usd) || 0), 0);
    const summaryCostCny = summaryUsage.reduce((s, u) => s + (Number(u.cost_cny) || 0), 0);
    const summarySavingsUsd = summaryUsage.reduce((s, u) => s + (Number(u.cached_savings_usd) || 0), 0);
    const totalCostUsd = allPoints.reduce((s, p) => s + (Number(llmCalls[p.idx - 1]?.data?.cost_usd) || 0), 0) + summaryCostUsd;
    const totalCostCny = allPoints.reduce((s, p) => s + (Number(llmCalls[p.idx - 1]?.data?.cost_cny) || 0), 0) + summaryCostCny;
    const totalSavingsUsd = allPoints.reduce((s, p) => s + (Number(llmCalls[p.idx - 1]?.data?.cached_savings_usd) || 0), 0) + summarySavingsUsd;

    return {
      hasRealLlm: llmCalls.length > 0,
      hasMainAndSubs: mainPoints.length > 0 && allPoints.length > mainPoints.length,
      points,
      series,
      cacheHitPct,
      warmCacheHitPct,
      allCacheHitPct,
      peakCtxPct,
      peakCtxLabel: peakPoint ? peakPoint.label : '',
      avgTps,
      totalDurMs,
      cacheBreaks,
      totalCostUsd,
      totalCostCny,
      totalSavingsUsd,
      spanCount: subs.length,
      spanMarkers,
    };
  }

  window.MJ.inspectorMetrics = {
    clampPct,
    DEFAULT_BUCKET_SHARES,
    normalizeBuckets,
    seriesOpacity,
    computeTrajectoryMetrics,
  };
})();

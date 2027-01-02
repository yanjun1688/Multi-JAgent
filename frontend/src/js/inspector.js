/* Multi-JAgent — Right Inspector & Context/Cache Telemetry */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const {
    PERSONAS,
    STATUS_LABEL,
    TASK_STATUS_LABEL,
    POLICY_DECISION_LABEL,
    EVENT_LABELS,
    icon,
    escapeHtml,
    formatNumber,
    formatCompactTokens,
    formatBytes,
    shortTime,
    formatDurationRun,
    isActive,
  } = window.MJ.constants;
  const renderMarkdown = (t) => (window.MJ.renderMarkdown ? window.MJ.renderMarkdown(t) : escapeHtml(t));

  /* --------------------------------------------------------------------------
     BUG-CHART-01 修复辅助：
       1) clampPct         —— 百分比统一收敛到 [0, 100]，防御 NaN / ±Infinity / 负值
       2) normalizeBuckets —— 四色分桶健壮归一化（{} / 全 0 / 脏数据回落默认权重）
       3) seriesOpacity    —— 多代理序列折线的描边透明度
     -------------------------------------------------------------------------- */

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
  // 这样渲染端 sysShare..toolShare 之和恒为 1，Tools 不可能在其它桶非 0 时吞掉整根柱子。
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

  // 每张 SVG 的 clipPath id 序号，避免同页多图 id 冲突。
  let chartClipSeq = 0;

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
        // BUG-CHART-01：buckets 缺失 / {} / 全 0 / 脏数据时回落默认权重，四项 share 之和恒为 1。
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
    const pointLabel = (p) => isMainScope ? `T${p.turnIndex}·S${p.stepInTurn}` : `#${p.idx}`;
    const points = activePoints.map((p) => ({ ...p, label: pointLabel(p) }));

    // BUG-CHART-01：按 agentId 分组为有序 series —— 主 Agent 系列排最前（若存在），
    // 子代理按首次出现顺序。子代理冷启动（cached_tokens=0）属于另一条会话线，
    // 渲染时按 series 各自成线，绝不能被连到主对话缓存曲线上造成「跌到 0%」的假象。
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
    // 稳定分区（不依赖引擎排序稳定性）：主 Agent 在前，其余保持首次出现顺序。
    const series = grouped.filter((s) => !s.isSubagent).concat(grouped.filter((s) => s.isSubagent));

    const sumPromptAll = allPoints.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedAll = allPoints.reduce((s, p) => s + p.cachedTok, 0);
    const sumCompAll = allPoints.reduce((s, p) => s + p.compTok, 0);
    const totalDurMs = allPoints.reduce((s, p) => s + p.durationMs, 0);
    // 聚合口径不变（scope 内 sum(cached)/sum(prompt)），只补 [0,100] clamp。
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
    // Guard sub-50ms offline demo runs from showing unrealistic 100k+ t/s
    const avgTps = totalDurMs >= 50 ? (sumCompAll / (totalDurMs / 1000)) : 0;

    // Count sharp provider cache-hit regressions within the same agentId.
    // A follow-up restarts `step_in_turn` at 1 but keeps the same agent/session lineage,
    // so it must not be treated as a cold start.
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
            // BUG-CHART-01：按目标点在 allPoints 中的出现序号排序，避免 UI 出现 S2 @ #47 · S3 @ #46 乱序。
            atIdx: Number(targetPoint.idx) || 0,
          });
        }
      });
      // label 仍对应 subs 顺序（S1..Sn），只把输出顺序按位置升序重排。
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

  function renderContextCacheSvg(run, metrics, state) {
    const pts = metrics.points || [];
    const w = 326;
    const isSplit = state.chartMode === 'split';
    const h = isSplit ? 168 : 126;
    const padL = 28;
    const padR = 26;
    // BUG-CHART-01：padT ≥ 16 —— 100% 刻度线画在 topY 处，顶部留足余量让描边 + 序列图例不被裁。
    // viewBox 仍为 `0 0 w h`，不改变既有坐标系。
    const padT = 18;
    const padB = 18;
    const maxCtxAxis = Math.max(20, Math.ceil((clampPct(metrics.peakCtxPct) * 1.25) / 5) * 5);
    const plotW = w - padL - padR;
    const barW = Math.max(2, Math.min(10, (plotW / Math.max(1, pts.length)) * 0.62));
    const xAt = (idx) => (pts.length === 1 ? padL + plotW / 2 : padL + (idx / (pts.length - 1)) * plotW);

    // BUG-CHART-01：按代理分段的序列（主 Agent 在前）。旧 metrics 没有 series 时兜底为单序列，
    // 保证 renderContextCacheSvg 对老调用方仍然可用。
    const series = Array.isArray(metrics.series) && metrics.series.length
      ? metrics.series
      : [{ agentId: 'all', agent: 'agent', isSubagent: false, points: pts }];
    const ptIndex = new Map();
    pts.forEach((p, i) => ptIndex.set(p, i));
    // 横轴位置沿用「点在全量 points 中的序号」；series 里的点若不是同一引用，按 idx+agentId 回查。
    const idxOf = (p) => {
      if (ptIndex.has(p)) return ptIndex.get(p);
      const hit = pts.findIndex((q) => q && q.idx === p.idx && q.agentId === p.agentId);
      return hit >= 0 ? hit : 0;
    };
    const legendNote = series.length > 1 ? '每个代理独立冷启动 · 折线按代理分段' : '每个代理独立冷启动';
    const legendTitle = '每个代理独立冷启动：缓存命中在各自会话内起算，折线按代理分段、不跨代理连线';
    const clipBase = `mj-ctx-clip-${++chartClipSeq}`;

    const renderTrack = (topY, botY, showBars, showCtx, showCache, clipId) => {
      const th = botY - topY;
      // 折线 y 坐标再夹到 [topY + 0.8, botY - 0.8]，保证 1.6~1.7px 描边不被绘图区上下边界裁掉。
      const clampY = (y) => Math.min(botY - 0.8, Math.max(topY + 0.8, y));
      const yCtx = (v) => clampY(botY - (Math.min(maxCtxAxis, clampPct(v)) / maxCtxAxis) * th);
      const yHit = (v) => clampY(botY - (clampPct(v) / 100) * th);
      const poly = (coords) => coords.map((c) => `${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');

      // 每条序列单独取坐标：横向位置沿用点在全量 points 中的序号，
      // 但折线只连本代理自己的点，绝不跨 agent 连线。
      const seriesCoords = series.map((s, si) => {
        const items = ((s && s.points) || [])
          .map((p) => ({ p, i: idxOf(p) }))
          .sort((a, b) => a.i - b.i);
        return {
          si,
          agentId: (s && s.agentId) || 'agent',
          opacity: seriesOpacity(si),
          ctx: items.map((it) => [xAt(it.i), yCtx(it.p.ctxPct)]),
          hit: items.map((it) => [xAt(it.i), yHit(it.p.hitPct)]),
        };
      });

      const seriesLineHtml = (coords, agentId, si, opacity, color, width) => {
        if (coords.length > 1) {
          return `<polyline data-agent="${escapeHtml(agentId)}" data-series="${si}" fill="none" stroke="${color}" stroke-width="${width}" stroke-opacity="${opacity}" stroke-linejoin="round" stroke-linecap="round" points="${poly(coords)}" />`;
        }
        if (coords.length === 1) {
          return `<circle data-agent="${escapeHtml(agentId)}" data-series="${si}" cx="${coords[0][0].toFixed(1)}" cy="${coords[0][1].toFixed(1)}" r="3" fill="${color}" fill-opacity="${opacity}" />`;
        }
        return '';
      };

      const barsHtml = showBars ? pts.map((p, i) => {
        const cx = xAt(i) - barW / 2;
        const totalH = Math.max(2, botY - yCtx(p.ctxPct));
        // BUG-CHART-01：四色比例直接用归一化后的 share（sys+usr+his+tool === 1）。
        // 旧实现用 Math.max(1, sum) 当分母，buckets 为 {} / 全 0 时前三段高度全为 0，
        // remainder 把整根柱子都判给 Tools → 视觉上「Tools 占满」。
        const shares = normalizeBuckets({ system: p.sysShare, user: p.usrShare, history: p.histShare, tools: p.toolShare });
        const hSys = totalH * shares.system;
        const hUsr = totalH * shares.user;
        const hHis = totalH * shares.history;
        // shares 已归一化到和为 1，remainder 与 totalH * shares.tools 等价，Tools 不可能独占整根柱子。
        const hTool = Math.max(0, totalH - hSys - hUsr - hHis);
        let curY = botY;
        const segs = [
          { h: hSys, fill: 'var(--tix-text-tertiary)' },
          { h: hUsr, fill: 'var(--tix-info)' },
          { h: hHis, fill: 'var(--tix-success)' },
          { h: hTool, fill: 'var(--tix-warning)' },
        ];
        const rects = segs.map((s) => {
          curY -= s.h;
          return `<rect x="${cx.toFixed(1)}" y="${curY.toFixed(1)}" width="${barW.toFixed(1)}" height="${s.h.toFixed(1)}" fill="${s.fill}" opacity="0.58" />`;
        }).join('');
        return `<g><title>${escapeHtml(p.label)} · ${escapeHtml(p.agent)}\nContext: ${p.ctxPct.toFixed(1)}% · ${formatNumber(p.promptTok)} / ${formatNumber(p.ctxWindow)} tok${p.ctxThreshold ? ` · 阈值 ${formatNumber(p.ctxThreshold)} tok` : ''}\nCached: ${formatNumber(p.cachedTok)} tok (${p.hitPct.toFixed(1)}%)\n耗时: ${p.durationMs}ms</title>${rects}</g>`;
      }).join('') : '';

      const ctxLinesHtml = showCtx
        ? seriesCoords.map((c) => seriesLineHtml(c.ctx, c.agentId, c.si, c.opacity, 'var(--tix-warning)', 1.6)).join('')
        : '';
      const hitLinesHtml = showCache
        ? seriesCoords.map((c) => seriesLineHtml(c.hit, c.agentId, c.si, c.opacity, 'var(--tix-info)', 1.7)).join('')
        : '';

      return `
        <defs>
          <clipPath id="${clipId}">
            <rect x="${padL}" y="${topY}" width="${plotW}" height="${th}" />
          </clipPath>
        </defs>
        <line x1="${padL}" y1="${topY}" x2="${w - padR}" y2="${topY}" stroke="var(--tix-chart-grid)" stroke-width="1" />
        <line x1="${padL}" y1="${(topY + botY) / 2}" x2="${w - padR}" y2="${(topY + botY) / 2}" stroke="var(--tix-chart-grid)" stroke-width="1" />
        <line x1="${padL}" y1="${botY}" x2="${w - padR}" y2="${botY}" stroke="var(--tix-chart-axis)" stroke-width="1" />
        <g clip-path="url(#${clipId})">
          ${barsHtml}
          ${ctxLinesHtml}
          ${hitLinesHtml}
        </g>
      `;
    };

    const firstLabel = pts.length ? escapeHtml(pts[0].label) : '';
    const lastLabel = pts.length > 1 ? escapeHtml(pts[pts.length - 1].label) : '';
    const legendText = `<text x="${padL}" y="${padT - 6}" fill="var(--tix-chart-label)" font-size="8.5">${escapeHtml(legendNote)}</text>`;

    if (isSplit) {
      const top1 = padT;
      const bot1 = 76;
      const top2 = 92;
      const bot2 = h - padB;
      return `
        <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" aria-label="上下文压力与缓存命中双轨图">
          <title>上下文压力与缓存命中双轨图 · ${escapeHtml(legendTitle)}</title>
          ${legendText}
          ${renderTrack(top1, bot1, true, true, false, `${clipBase}-0`)}
          ${renderTrack(top2, bot2, false, false, true, `${clipBase}-1`)}
          <text x="${padL - 4}" y="${top1 + 6}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${maxCtxAxis}%</text>
          <text x="${padL - 4}" y="${bot1}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">0%</text>
          <text x="${w - padR + 4}" y="${top2 + 6}" fill="var(--tix-info)" font-size="9" class="tix-mono">100</text>
          <text x="${w - padR + 4}" y="${bot2}" fill="var(--tix-info)" font-size="9" class="tix-mono">0</text>
          <text x="${padL}" y="${h - 4}" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${firstLabel}</text>
          ${lastLabel ? `<text x="${w - padR}" y="${h - 4}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${lastLabel}</text>` : ''}
        </svg>`;
    }

    const bot = h - padB;
    return `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" aria-label="上下文压力与缓存命中融合图">
        <title>上下文压力与缓存命中融合图 · ${escapeHtml(legendTitle)}</title>
        ${legendText}
        ${renderTrack(padT, bot, true, true, true, `${clipBase}-0`)}
        <text x="${padL - 4}" y="${padT + 6}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${maxCtxAxis}%</text>
        <text x="${padL - 4}" y="${(padT + bot) / 2 + 3}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${Math.round(maxCtxAxis / 2)}%</text>
        <text x="${padL - 4}" y="${bot}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">0%</text>
        <text x="${w - padR + 4}" y="${padT + 6}" fill="var(--tix-info)" font-size="9" class="tix-mono">100</text>
        <text x="${w - padR + 4}" y="${(padT + bot) / 2 + 3}" fill="var(--tix-info)" font-size="9" class="tix-mono">50</text>
        <text x="${w - padR + 4}" y="${bot}" fill="var(--tix-info)" font-size="9" class="tix-mono">0</text>
        <text x="${padL}" y="${h - 4}" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${firstLabel}</text>
        ${lastLabel ? `<text x="${w - padR}" y="${h - 4}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${lastLabel}</text>` : ''}
      </svg>`;
  }

  /* --------------------------------------------------------------------------
     Sprint 1：任务账本 / 策略徽标 / 完成门禁拦截卡片
     -------------------------------------------------------------------------- */

  // 策略判定徽标：allow / ask / deny。ruleId 可选，传入时追加 rule_id chip。
  function renderPolicyBadge(decision, ruleId) {
    const key = String(decision || 'allow').toLowerCase();
    const label = POLICY_DECISION_LABEL[key] || decision || '';
    const chip = ruleId ? `<span class="policy-chip">${escapeHtml(ruleId)}</span>` : '';
    return `<span class="policy-badge is-${escapeHtml(key)}">${escapeHtml(label)}</span>${chip}`;
  }

  // 任务账本：tasks = GET /api/runs/{run_id}/tasks 的响应数组
  function renderTaskLedgerHtml(tasks) {
    const list = Array.isArray(tasks) ? tasks.slice() : [];
    if (!list.length) return '';
    list.sort((a, b) => (Number(a?.position) || 0) - (Number(b?.position) || 0));
    const total = list.length;
    const done = list.filter((t) => t && t.status === 'done').length;
    return `
      <div class="task-ledger">
        <div class="chart-head">
          <strong>任务账本</strong>
          <span class="subagent-meta">${done}/${total} 已完成</span>
        </div>
        ${list.map((t) => {
          const task = t || {};
          const status = String(task.status || 'pending');
          const badge = escapeHtml(TASK_STATUS_LABEL[status] || status);
          const blockedReason = task.blocked_reason
            ? `<span class="task-blocked">阻塞：${escapeHtml(task.blocked_reason)}</span>`
            : (status === 'blocked' ? '<span class="task-blocked">阻塞：未填写阻塞原因</span>' : '');
          return `
            <div class="task-row is-${escapeHtml(status)}">
              <span class="task-badge is-${escapeHtml(status)} task-badge--${escapeHtml(status)}">${badge}</span>
              <div class="task-main">
                <strong class="task-title">${escapeHtml(task.title || '')}</strong>
                ${task.acceptance_criteria ? `<span class="subagent-meta">验收：${escapeHtml(task.acceptance_criteria)}</span>` : ''}
                ${task.evidence ? `<span class="task-evidence">证据：${escapeHtml(task.evidence)}</span>` : ''}
                ${blockedReason}
              </div>
            </div>`;
        }).join('')}
      </div>`;
  }

  // 完成门禁拦截卡片：ev.type === 'completion_gate_blocked'，data = { agent_id, blockers[] }
  function renderGateBlockedCard(ev) {
    const data = (ev && ev.data) || {};
    const blockers = Array.isArray(data.blockers) ? data.blockers : [];
    const agent = data.agent_id || (ev && ev.agent) || '';
    return `
      <div class="gate-blocker-card">
        <strong>完成门禁拦截</strong>
        <span class="subagent-meta">${escapeHtml(agent)}</span>
        <ul class="gate-blocker-list">${blockers.length
          ? blockers.map((b) => `<li>${escapeHtml(b)}</li>`).join('')
          : '<li>未提供阻塞原因</li>'}</ul>
      </div>`;
  }

  function renderInspector(run, state) {
    if (!state.inspectorOpen || !run) return '';
    const subs = run.subagents || [];
    const filterPersona = state.selectedAgentFilter ? PERSONAS.find((p) => p.id === state.selectedAgentFilter) : null;
    const filteredSubs = filterPersona ? subs.filter((s) => filterPersona.types.includes(s.agent_type)) : subs;
    const allToolEvents = (run.events || []).filter((e) => e.type === 'tool_call');
    const toolEvents = allToolEvents.slice(-80).reverse();
    const keyEvents = (run.events || []).filter((e) => e.type !== 'tool_call' && e.type !== 'llm_call').slice(-12).reverse();
    const totalTok = (run.input_tokens || 0) + (run.output_tokens || 0);
    const failedTools = allToolEvents.filter((e) => e.data?.ok === false).length;
    const heaviestSub = subs.reduce((best, cur) => (!best || (cur.turns || 0) > (best.turns || 0) ? cur : best), null);
    const arts = run.artifacts || [];
    const metrics = computeTrajectoryMetrics(run, state);

    const segTabs = [
      { id: 'overview', label: '分析概览' },
      { id: 'tools', label: '执行流' },
      { id: 'members', label: '协同成员' },
      { id: 'files', label: '代码与产物' },
      { id: 'tasks', label: '任务账本' },
    ];

    let body = '';
    if (state.inspectorTab === 'overview') {
      body = `
        <div class="traj-summary tix-mono">
          <span>耗时 <strong>${escapeHtml(formatDurationRun(run))}</strong></span>
          <span>总用量 <strong>${escapeHtml(formatCompactTokens(totalTok))}</strong></span>
          <span>吞吐 <strong>${metrics.avgTps > 0 ? `${metrics.avgTps.toFixed(1)} t/s` : '--'}</strong></span>
          <span>峰值 <strong>${metrics.peakCtxPct.toFixed(1)}%</strong></span>
        <span class="is-cache" title="当前范围: ${metrics.cacheHitPct.toFixed(1)}% · 热缓存(不含首轮): ${metrics.warmCacheHitPct.toFixed(1)}% · 含子代理: ${metrics.allCacheHitPct.toFixed(1)}%（均不含压缩摘要调用）">缓存 <strong>${metrics.hasRealLlm ? `${metrics.cacheHitPct.toFixed(1)}%` : '--'}</strong></span>
          ${metrics.totalCostCny > 0 ? `<span title="约 $${metrics.totalCostUsd.toFixed(4)} · 缓存节省 $${metrics.totalSavingsUsd.toFixed(4)}">费用 <strong>¥${metrics.totalCostCny.toFixed(3)}</strong></span>` : ''}
          <span>模型 <strong>${escapeHtml(run.model)}</strong></span>
        </div>

        <div class="tix-card chart-card">
          <div class="traj-chart-top">
            <div class="traj-chart-title-row">
              <strong>上下文压力 × 缓存命中</strong>
              <span class="cache-break-pill ${metrics.cacheBreaks ? 'is-warn' : ''}">${metrics.cacheBreaks ? `缓存断层 ×${metrics.cacheBreaks}` : '缓存稳定'}</span>
            </div>
            <div style="display:flex;align-items:center;flex-wrap:wrap;gap:4px;">
              ${metrics.hasMainAndSubs ? `
                <div class="mode-seg" role="group" aria-label="统计范围">
                  <button class="mode-seg-btn ${state.chartScope === 'main' ? 'active' : ''}" type="button" data-action="set-chart-scope" data-scope="main">主对话</button>
                  <button class="mode-seg-btn ${state.chartScope === 'all' ? 'active' : ''}" type="button" data-action="set-chart-scope" data-scope="all">全部</button>
                </div>` : ''}
              <div class="mode-seg" role="group" aria-label="图表视图切换">
                <button class="mode-seg-btn ${state.chartMode === 'split' ? 'active' : ''}" type="button" data-action="set-chart-mode" data-mode="split">双轨</button>
                <button class="mode-seg-btn ${state.chartMode === 'fused' ? 'active' : ''}" type="button" data-action="set-chart-mode" data-mode="fused">融合</button>
              </div>
              ${metrics.hasRealLlm ? `<button class="file-chip" type="button" data-action="open-xray" title="透视模型上下文与缓存归因">透视上下文</button>` : ''}
            </div>
          </div>

          <div class="traj-legend-row tix-mono">
            <span><i class="legend-dot" style="background:var(--tix-warning);"></i>Context 峰值 ${metrics.peakCtxPct.toFixed(1)}%${metrics.peakCtxLabel ? ` @${escapeHtml(metrics.peakCtxLabel)}` : ''}</span>
            <span><i class="legend-dot" style="background:var(--tix-info);"></i>Cache hit ${metrics.hasRealLlm ? `${metrics.cacheHitPct.toFixed(1)}%` : '--'}</span>
            <span>协同成员 ${metrics.spanCount} 个</span>
          </div>

          ${renderContextCacheSvg(run, metrics, state)}
          ${metrics.series && metrics.series.length > 1 ? `
            <div class="traj-series-legend tix-mono" title="每个代理独立冷启动：缓存命中在各自会话内起算，折线按代理分段、不跨代理连线">
              ${metrics.series.map((s, si) => `<span><i class="legend-dot" style="background:var(--tix-info);opacity:${seriesOpacity(si)};"></i>${escapeHtml(s.agent || s.agentId)}</span>`).join('')}
            </div>` : ''}
          ${metrics.spanMarkers.length ? `<div class="subagent-meta tix-mono" style="margin:0 0 6px;">启动位置：${metrics.spanMarkers.map((m) => `<span title="${escapeHtml(m.role)}">${escapeHtml(m.label)} @ ${escapeHtml(m.at)}</span>`).join(' · ')}</div>` : ''}

          <div class="traj-bucket-row">
            <span title="system 角色消息（系统提示词）"><i class="bucket-sq" style="background:var(--tix-text-tertiary);"></i>System</span>
            <span title="用户消息 + compacted-summary checkpoint（摘要按 user 角色注入）"><i class="bucket-sq" style="background:var(--tix-info);"></i>User/摘要</span>
            <span title="assistant 消息正文文本（history 桶，不含 tool_calls 参数块）"><i class="bucket-sq" style="background:var(--tix-success);"></i>Assistant 文本</span>
            <span title="工具定义 schema（每次调用注入的 tools 列表）+ assistant 的 tool_call 参数 + role=tool 的工具结果消息；口径见 src/multijagent/subagents/telemetry.py::_estimate_context_buckets"><i class="bucket-sq" style="background:var(--tix-warning);"></i>Tools</span>
          </div>
        </div>

        <div class="inspector-two-col">
          <div class="tix-card stat-mini">
            <span class="stat-mini-label">01 失败与重试</span>
            <span class="stat-mini-val tix-mono ${failedTools ? 'is-danger' : ''}">${failedTools} 次异常</span>
            <span class="stat-mini-sub">${failedTools ? '可在执行流中查看详情' : '工具调用全部正常'}</span>
          </div>
          <div class="tix-card stat-mini">
            <span class="stat-mini-label">02 耗时与负载</span>
        <span class="stat-mini-val tix-mono">${metrics.totalDurMs ? `${(metrics.totalDurMs / 1000).toFixed(1)}s` : (heaviestSub ? `${heaviestSub.turns || 0} 步` : '0s')}</span>
            <span class="stat-mini-sub">${heaviestSub ? `峰值成员: ${escapeHtml(heaviestSub.role)}` : `${metrics.points.length} 次模型调用`}</span>
          </div>
        </div>

        <div class="tix-card chart-card">
          <div class="chart-head">
            <strong>关键协同事件</strong>
            <span class="subagent-meta">${keyEvents.length} 条记录</span>
          </div>
          ${keyEvents.length ? keyEvents.slice(0, 5).map((ev) => {
            if (ev.type === 'completion_gate_blocked') {
              return renderGateBlockedCard(ev);
            }
            return `
            <div style="display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-top:1px solid var(--tix-divider);font-size:11.5px;">
              <span style="min-width:0;overflow-wrap:anywhere;color:var(--tix-text-secondary);">${escapeHtml(ev.message)}</span>
              <time class="tix-mono" style="flex-shrink:0;color:var(--tix-text-tertiary);font-size:10.5px;">${escapeHtml(shortTime(ev.ts))}</time>
            </div>`;
          }).join('') : '<p class="subagent-meta" style="margin:0;">暂无事件记录。</p>'}
        </div>`;
    } else if (state.inspectorTab === 'tools') {
      body = toolEvents.length ? toolEvents.map((ev) => {
        const ok = ev.data?.ok !== false;
        const argsText = ev.data?.args ? JSON.stringify(ev.data.args) : '';
        const resObj = ev.data?.result ?? ev.data?.summary;
        const summaryText = resObj ? JSON.stringify(resObj) : '';
        return `
          <div class="tool-call-card ${ok ? '' : 'is-err'}">
            <div class="tool-call-head">
              <span class="status-dot ${ok ? 'dot-completed' : 'dot-failed'}"></span>
              <span class="tool-call-name">${escapeHtml(ev.data?.tool || 'tool')}</span>
              <span class="tool-call-agent">${escapeHtml(ev.agent || 'agent')}</span>
              <time class="tix-mono" style="font-size:10px;color:var(--tix-text-tertiary);">${escapeHtml(shortTime(ev.ts))}</time>
            </div>
            <div class="tool-call-msg">${escapeHtml(ev.message)}</div>
            ${argsText && argsText !== '{}' ? `<pre class="tool-call-kv">${escapeHtml(argsText)}</pre>` : ''}
            ${summaryText && summaryText !== '{}' ? `<pre class="tool-call-kv">${escapeHtml(summaryText)}</pre>` : ''}
          </div>`;
      }).join('') : '<div class="tix-card" style="padding:14px;"><p class="subagent-meta" style="margin:0;">暂无底层工具调用记录。</p></div>';
    } else if (state.inspectorTab === 'members') {
      body = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <span class="subagent-meta">${filterPersona ? `已筛选：${filterPersona.name} (${filterPersona.role})` : `共 ${filteredSubs.length} 个协同成员（SubAgent 实例）`}</span>
          ${filterPersona ? '<button class="file-chip" type="button" data-action="clear-agent-filter">查看全部</button>' : ''}
        </div>
        ${filteredSubs.length ? filteredSubs.map((sa) => {
          const tok = (sa.input_tokens || 0) + (sa.output_tokens || 0);
          return `
            <article class="tix-card subagent-card">
              <header class="subagent-card-head">
                <div>
                  <h3>${escapeHtml(sa.role)}</h3>
        <div class="subagent-meta">模板 ${escapeHtml(sa.agent_type)} · ${sa.turns || 0} 步 · ${formatCompactTokens(tok)}</div>
                </div>
                <span class="status-tag"><span class="status-dot dot-${escapeHtml(sa.status)}"></span><span>${escapeHtml(STATUS_LABEL[sa.status] || sa.status)}</span></span>
              </header>
              <div class="subagent-task">${escapeHtml(sa.task)}</div>
              ${sa.reply ? `<div class="subagent-reply">${renderMarkdown(sa.reply)}</div>` : ''}
              ${sa.files_changed?.length ? `<div class="chip-row">${sa.files_changed.map((f) => `<button class="file-chip" type="button" data-action="jump-file" data-path="${escapeHtml(f)}">${escapeHtml(f)}</button>`).join('')}</div>` : ''}
            </article>`;
        }).join('') : '<div class="tix-card" style="padding:14px;"><p class="subagent-meta" style="margin:0;">当前筛选下暂无子代理记录。</p></div>'}`;
    } else if (state.inspectorTab === 'tasks') {
      const taskList = Array.isArray(state.tasks) ? state.tasks : [];
      const policyEvents = (run.events || [])
        .filter((e) => e.type === 'policy_decision')
        .slice(-20)
        .reverse();
      const gateEvents = (run.events || [])
        .filter((e) => e.type === 'completion_gate_blocked')
        .slice(-5)
        .reverse();
      body = `
        ${renderTaskLedgerHtml(taskList) || '<div class="tix-card" style="padding:14px;"><p class="subagent-meta" style="margin:0;">当前会话暂无任务账本。</p></div>'}

        ${gateEvents.length ? `<div class="tix-card chart-card">
          <div class="chart-head">
            <strong>完成门禁拦截</strong>
            <span class="subagent-meta">${gateEvents.length} 条记录</span>
          </div>
          ${gateEvents.map((ev) => renderGateBlockedCard(ev)).join('')}
        </div>` : ''}

        <div class="tix-card chart-card">
          <div class="chart-head">
            <strong>策略判定</strong>
            <span class="subagent-meta">${policyEvents.length} 条记录</span>
          </div>
          ${policyEvents.length ? policyEvents.map((ev) => `
            <div class="policy-hit-row">
              <span class="policy-badge is-${escapeHtml(String(ev.data?.decision || 'allow'))}">${escapeHtml(POLICY_DECISION_LABEL[ev.data?.decision] || ev.data?.decision || '')}</span>
              <code class="tix-mono">${escapeHtml(ev.data?.rule_id || '')}</code>
              <span class="subagent-meta">${escapeHtml(ev.message)}</span>
            </div>`).join('') : '<p class="subagent-meta" style="margin:0;">暂无策略判定记录。</p>'}
        </div>`;
    } else {
      const cps = (state.checkpoints || []).slice().reverse();
      const renderUnifiedDiff = (diffText) => {
        if (!diffText) return '<div class="subagent-meta" style="padding:6px 8px;">（无文本差异）</div>';
        return `<pre class="diff-viewer">${diffText.split('\n').map((line) => {
          if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('@@')) {
            return `<div class="diff-line diff-hunk">${escapeHtml(line)}</div>`;
          }
          if (line.startsWith('+')) return `<div class="diff-line diff-add">${escapeHtml(line)}</div>`;
          if (line.startsWith('-')) return `<div class="diff-line diff-del">${escapeHtml(line)}</div>`;
          return `<div class="diff-line">${escapeHtml(line)}</div>`;
        }).join('')}</pre>`;
      };
      body = `
        ${state.gitInfo?.is_git_repo ? `
          <div class="tix-card" style="padding:10px 12px;display:flex;flex-direction:column;gap:6px;">
            <div class="chart-head" style="margin-bottom:0;">
              <strong class="tix-mono" style="font-size:11.5px;">Git · ${escapeHtml(state.gitInfo.branch || 'HEAD')} (${escapeHtml(state.gitInfo.head || '')})</strong>
              <button class="file-chip" type="button" data-action="toggle-git-diff">${state.gitDiffOpen ? '收起 Diff' : `变更 (${(state.gitInfo.changed_files || []).length})`}</button>
            </div>
            ${(state.gitInfo.changed_files || []).length ? `
              <div class="chip-row">${state.gitInfo.changed_files.slice(0, 12).map((cf) => `<span class="file-chip tix-mono">${escapeHtml(cf.status)} ${escapeHtml(cf.path)}</span>`).join('')}</div>` : '<span class="subagent-meta">工作树干净</span>'}
            ${state.gitDiffOpen && state.gitInfo.diff ? renderUnifiedDiff(state.gitInfo.diff) : ''}
          </div>` : ''}

        ${cps.length ? `
          <div class="tix-card" style="padding:10px 12px;display:flex;flex-direction:column;gap:8px;">
            <div class="chart-head" style="margin-bottom:2px;">
              <strong>变更 Diff & 回滚 (${cps.length})</strong>
              <span class="subagent-meta">每次写/改/删自动快照</span>
            </div>
            <div style="display:flex;flex-direction:column;gap:6px;max-height:240px;overflow-y:auto;">
              ${cps.map((cp) => {
                const isExp = Boolean(state.expandedDiffs[cp.id]);
                return `
                  <div class="cp-card ${cp.rolled_back ? 'is-rolled' : ''}">
                    <div class="cp-head">
                      <button class="cp-toggle" type="button" data-action="toggle-diff" data-cp-id="${escapeHtml(cp.id)}">
                        <span class="tix-mono" style="font-size:11px;font-weight:600;">${escapeHtml(cp.path)}</span>
                        <span class="tix-mono diff-badge-add">+${cp.added_lines || 0}</span>
                        <span class="tix-mono diff-badge-del">-${cp.removed_lines || 0}</span>
                      </button>
                      <div style="display:flex;align-items:center;gap:4px;">
                        ${cp.rolled_back
                          ? '<span class="subagent-meta">已回滚</span>'
                          : `<button class="file-chip" type="button" ${isActive(run) ? 'disabled' : ''} data-action="rollback-cp" data-cp-id="${escapeHtml(cp.id)}">回滚到此步</button>`}
                      </div>
                    </div>
                    <div class="subagent-meta" style="padding:0 8px 4px;">${escapeHtml(cp.agent_label || cp.agent_id)} · ${escapeHtml(cp.tool)} · ${escapeHtml(shortTime(cp.ts))}</div>
                    ${isExp ? renderUnifiedDiff(cp.unified_diff) : ''}
                  </div>`;
              }).join('')}
            </div>
          </div>` : ''}

        <div class="tix-card" style="padding:10px 12px;">
          <div class="chart-head" style="margin-bottom:6px;">
            <strong>工作区文件 (${state.wsFiles.length})</strong>
            ${!isActive(run) ? `<button class="file-chip" type="button" data-action="open-rework">${icon('rotate', 11)} 打回重做</button>` : ''}
          </div>
          <div class="ws-file-list">
            ${state.wsFiles.length ? state.wsFiles.map((f) => `
              <button class="ws-file-item ${state.selectedFilePath === f.path ? 'active' : ''}" type="button" data-action="select-ws-file" data-path="${escapeHtml(f.path)}">
                <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(f.path)}</span>
                <span>${formatBytes(f.size)}</span>
              </button>`).join('') : '<span class="subagent-meta">工作区暂无文件</span>'}
          </div>
        </div>

        <div class="tix-card" style="padding:10px 12px;">
          <div class="chart-head" style="margin-bottom:6px;">
            <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(state.selectedFilePath || '源码预览')}</strong>
            ${state.selectedFileContent ? `<button class="file-chip" type="button" data-action="copy-file">${icon('copy', 11)} 复制</button>` : ''}
          </div>
          <pre class="code-viewer"><code>${state.selectedFileLoading ? '正在读取…' : escapeHtml(state.selectedFileContent || '// 点击上方文件查看代码')}</code></pre>
        </div>

        <div class="tix-card" style="padding:10px 12px;display:flex;flex-direction:column;gap:6px;">
          <div class="chart-head" style="margin-bottom:2px;">
            <strong>证据产物 (${arts.length})</strong>
          </div>
          ${arts.length ? arts.map((a) => `
            <button class="artifact-card" type="button" data-action="open-artifact" data-artifact-id="${escapeHtml(a.id)}">
              ${icon('file', 15)}
              <span class="artifact-info">
                <strong>${escapeHtml(a.title || a.name)}</strong>
                <span>${escapeHtml(a.name)} · ${formatBytes(a.size)}</span>
              </span>
            </button>`).join('') : '<span class="subagent-meta">暂无持久化产物</span>'}
        </div>`;
    }

    return `
      <aside class="tix-inspector" aria-label="执行轨迹">
        <div class="inspector-head">
          <h2>执行轨迹</h2>
          <div style="display:flex;align-items:center;gap:4px;">
            <button class="icon-btn" type="button" data-action="refresh-run" aria-label="刷新" title="刷新轨迹">${icon('refresh', 14)}</button>
            <button class="icon-btn" type="button" data-action="toggle-inspector" aria-label="关闭执行轨迹" title="关闭面板">${icon('x', 14)}</button>
          </div>
        </div>
        <div class="inspector-tabs" role="tablist">
          ${segTabs.map((t) => `
            <button class="inspector-tab ${state.inspectorTab === t.id ? 'active' : ''}" type="button" role="tab" data-action="switch-inspector-tab" data-tab="${t.id}">
              ${escapeHtml(t.label)}
            </button>`).join('')}
        </div>
        <div class="inspector-body">${body}</div>
      </aside>`;
  }


  window.MJ.inspector = {
    computeTrajectoryMetrics,
    renderContextCacheSvg,
    renderInspector,
    renderTaskLedgerHtml,
    renderPolicyBadge,
    renderGateBlockedCard,
  };
})();

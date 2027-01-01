/* Multi-JAgent — Right Inspector & Context/Cache Telemetry */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const {
    PERSONAS,
    STATUS_LABEL,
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
        const hitPct = promptTok > 0 ? Math.min(100, Math.max(0, (cachedTok / promptTok) * 100)) : 0;
        const ctxPct = Math.min(100, Math.max(0, (promptTok / ctxWindow) * 100));
        const buckets = d.buckets || { system: 1, user: 1, history: 1, tools: 1 };
        const bTotal = Math.max(1, (buckets.system || 0) + (buckets.user || 0) + (buckets.history || 0) + (buckets.tools || 0));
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
          sysShare: (buckets.system || 0) / bTotal,
          usrShare: (buckets.user || 0) / bTotal,
          histShare: (buckets.history || 0) / bTotal,
          toolShare: (buckets.tools || 0) / bTotal,
          isSubagent: Boolean(d.is_subagent),
          ts: ev.ts,
        };
      });
    } else if (subs.length) {
      allPoints = subs.map((sa, idx) => {
        const turns = Math.max(1, Number(sa.turns) || 1);
        const avgInTok = Math.round((Number(sa.input_tokens) || 0) / turns);
        const avgOutTok = Math.round((Number(sa.output_tokens) || 0) / turns);
        const ctxPct = Math.min(100, Math.max(0, (avgInTok / contextWindow) * 100));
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
        ctxPct: Math.min(100, (inTok / contextWindow) * 100),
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

    const sumPromptAll = allPoints.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedAll = allPoints.reduce((s, p) => s + p.cachedTok, 0);
    const sumCompAll = allPoints.reduce((s, p) => s + p.compTok, 0);
    const totalDurMs = allPoints.reduce((s, p) => s + p.durationMs, 0);
    const allCacheHitPct = sumPromptAll > 0 ? (sumCachedAll / sumPromptAll) * 100 : 0;

    const sumPromptScope = points.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedScope = points.reduce((s, p) => s + p.cachedTok, 0);
    const cacheHitPct = sumPromptScope > 0 ? (sumCachedScope / sumPromptScope) * 100 : 0;
    const warmPoints = points.filter((p) => p.stepInTurn > 1);
    const sumPromptWarm = warmPoints.reduce((s, p) => s + p.promptTok, 0);
    const sumCachedWarm = warmPoints.reduce((s, p) => s + p.cachedTok, 0);
    const warmCacheHitPct = sumPromptWarm > 0 ? (sumCachedWarm / sumPromptWarm) * 100 : cacheHitPct;
    const peakCtxPct = Math.max(0, ...points.map((p) => p.ctxPct));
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
          });
        }
      });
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
    const pts = metrics.points;
    const w = 326;
    const isSplit = state.chartMode === 'split';
    const h = isSplit ? 168 : 126;
    const padL = 28;
    const padR = 26;
    const padT = 14;
    const padB = 18;
    const maxCtxAxis = Math.max(20, Math.ceil((metrics.peakCtxPct * 1.25) / 5) * 5);
    const plotW = w - padL - padR;
    const barW = Math.max(2, Math.min(10, (plotW / Math.max(1, pts.length)) * 0.62));
    const xAt = (idx) => (pts.length === 1 ? padL + plotW / 2 : padL + (idx / (pts.length - 1)) * plotW);

    const renderTrack = (topY, botY, showBars, showCtx, showCache) => {
      const th = botY - topY;
      const yCtx = (v) => botY - (Math.min(maxCtxAxis, v) / maxCtxAxis) * th;
      const yHit = (v) => botY - (Math.min(100, Math.max(0, v)) / 100) * th;
      const ctxCoords = pts.map((p, i) => [xAt(i), yCtx(p.ctxPct)]);
      const hitCoords = pts.map((p, i) => [xAt(i), yHit(p.hitPct)]);
      const poly = (coords) => coords.map((c) => `${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');

      const barsHtml = showBars ? pts.map((p, i) => {
        const cx = xAt(i) - barW / 2;
        const totalH = Math.max(2, botY - yCtx(p.ctxPct));
        const hSys = totalH * p.sysShare;
        const hUsr = totalH * p.usrShare;
        const hHis = totalH * p.histShare;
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

      return `
        <line x1="${padL}" y1="${topY}" x2="${w - padR}" y2="${topY}" stroke="var(--tix-chart-grid)" stroke-width="1" />
        <line x1="${padL}" y1="${(topY + botY) / 2}" x2="${w - padR}" y2="${(topY + botY) / 2}" stroke="var(--tix-chart-grid)" stroke-width="1" />
        <line x1="${padL}" y1="${botY}" x2="${w - padR}" y2="${botY}" stroke="var(--tix-chart-axis)" stroke-width="1" />
        ${barsHtml}
        ${showCtx && pts.length > 1 ? `<polyline fill="none" stroke="var(--tix-warning)" stroke-width="1.6" points="${poly(ctxCoords)}" />` : ''}
        ${showCache && pts.length > 1 ? `<polyline fill="none" stroke="var(--tix-info)" stroke-width="1.7" points="${poly(hitCoords)}" />` : ''}
        ${showCtx && pts.length === 1 ? `<circle cx="${ctxCoords[0][0]}" cy="${ctxCoords[0][1]}" r="3" fill="var(--tix-warning)" />` : ''}
        ${showCache && pts.length === 1 ? `<circle cx="${hitCoords[0][0]}" cy="${hitCoords[0][1]}" r="3" fill="var(--tix-info)" />` : ''}
      `;
    };

    if (isSplit) {
      const top1 = padT;
      const bot1 = 74;
      const top2 = 90;
      const bot2 = h - padB;
      return `
        <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" aria-label="上下文压力与缓存命中双轨图">
          ${renderTrack(top1, bot1, true, true, false)}
          ${renderTrack(top2, bot2, false, false, true)}
          <text x="${padL - 4}" y="${top1 + 6}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${maxCtxAxis}%</text>
          <text x="${padL - 4}" y="${bot1}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">0%</text>
          <text x="${w - padR + 4}" y="${top2 + 6}" fill="var(--tix-info)" font-size="9" class="tix-mono">100</text>
          <text x="${w - padR + 4}" y="${bot2}" fill="var(--tix-info)" font-size="9" class="tix-mono">0</text>
          <text x="${padL}" y="${h - 4}" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${escapeHtml(pts[0].label)}</text>
          ${pts.length > 1 ? `<text x="${w - padR}" y="${h - 4}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${escapeHtml(pts[pts.length - 1].label)}</text>` : ''}
        </svg>`;
    }

    const bot = h - padB;
    return `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" aria-label="上下文压力与缓存命中融合图">
        ${renderTrack(padT, bot, true, true, true)}
        <text x="${padL - 4}" y="${padT + 6}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${maxCtxAxis}%</text>
        <text x="${padL - 4}" y="${(padT + bot) / 2 + 3}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${Math.round(maxCtxAxis / 2)}%</text>
        <text x="${padL - 4}" y="${bot}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">0%</text>
        <text x="${w - padR + 4}" y="${padT + 6}" fill="var(--tix-info)" font-size="9" class="tix-mono">100</text>
        <text x="${w - padR + 4}" y="${(padT + bot) / 2 + 3}" fill="var(--tix-info)" font-size="9" class="tix-mono">50</text>
        <text x="${w - padR + 4}" y="${bot}" fill="var(--tix-info)" font-size="9" class="tix-mono">0</text>
        <text x="${padL}" y="${h - 4}" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${escapeHtml(pts[0].label)}</text>
        ${pts.length > 1 ? `<text x="${w - padR}" y="${h - 4}" text-anchor="end" fill="var(--tix-chart-label)" font-size="9" class="tix-mono">${escapeHtml(pts[pts.length - 1].label)}</text>` : ''}
      </svg>`;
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
          ${metrics.spanMarkers.length ? `<div class="subagent-meta tix-mono" style="margin:0 0 6px;">启动位置：${metrics.spanMarkers.map((m) => `<span title="${escapeHtml(m.role)}">${escapeHtml(m.label)} @ ${escapeHtml(m.at)}</span>`).join(' · ')}</div>` : ''}

          <div class="traj-bucket-row">
            <span><i class="bucket-sq" style="background:var(--tix-text-tertiary);"></i>System</span>
            <span title="用户消息 + compacted-summary checkpoint（摘要按 user 角色注入）"><i class="bucket-sq" style="background:var(--tix-info);"></i>User/摘要</span>
            <span title="assistant 的非工具文本（工具调用参数与 tool 结果计入 Tools）"><i class="bucket-sq" style="background:var(--tix-success);"></i>Assistant 文本</span>
            <span><i class="bucket-sq" style="background:var(--tix-warning);"></i>Tools</span>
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
          ${keyEvents.length ? keyEvents.slice(0, 5).map((ev) => `
            <div style="display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-top:1px solid var(--tix-divider);font-size:11.5px;">
              <span style="min-width:0;overflow-wrap:anywhere;color:var(--tix-text-secondary);">${escapeHtml(ev.message)}</span>
              <time class="tix-mono" style="flex-shrink:0;color:var(--tix-text-tertiary);font-size:10.5px;">${escapeHtml(shortTime(ev.ts))}</time>
            </div>`).join('') : '<p class="subagent-meta" style="margin:0;">暂无事件记录。</p>'}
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
  };
})();

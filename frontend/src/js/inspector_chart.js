/* Multi-JAgent — Context Pressure & Cache Hit SVG Chart Renderer */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const { escapeHtml, formatNumber } = window.MJ.constants;
  const { clampPct, normalizeBuckets, seriesOpacity } = window.MJ.inspectorMetrics;

  let chartClipSeq = 0;

  function renderContextCacheSvg(run, metrics, state) {
    const pts = metrics.points || [];
    const w = 326;
    const isSplit = state.chartMode === 'split';
    const h = isSplit ? 168 : 126;
    const padL = 28;
    const padR = 26;
    const padT = 18;
    const padB = 18;
    const maxCtxAxis = Math.max(20, Math.ceil((clampPct(metrics.peakCtxPct) * 1.25) / 5) * 5);
    const plotW = w - padL - padR;
    const barW = Math.max(2, Math.min(10, (plotW / Math.max(1, pts.length)) * 0.62));
    const xAt = (idx) => (pts.length === 1 ? padL + plotW / 2 : padL + (idx / (pts.length - 1)) * plotW);

    const series = Array.isArray(metrics.series) && metrics.series.length
      ? metrics.series
      : [{ agentId: 'all', agent: 'agent', isSubagent: false, points: pts }];
    const ptIndex = new Map();
    pts.forEach((p, i) => ptIndex.set(p, i));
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
      const clampY = (y) => Math.min(botY - 0.8, Math.max(topY + 0.8, y));
      const yCtx = (v) => clampY(botY - (Math.min(maxCtxAxis, clampPct(v)) / maxCtxAxis) * th);
      const yHit = (v) => clampY(botY - (clampPct(v) / 100) * th);
      const poly = (coords) => coords.map((c) => `${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');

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
        const shares = normalizeBuckets({ system: p.sysShare, user: p.usrShare, history: p.histShare, tools: p.toolShare });
        const hSys = totalH * shares.system;
        const hUsr = totalH * shares.user;
        const hHis = totalH * shares.history;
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

  window.MJ.inspectorChart = { renderContextCacheSvg };
})();

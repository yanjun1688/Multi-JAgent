/* Multi-JAgent — Billing Analytics & Engineering Regression Evals Views */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const { icon, escapeHtml, formatCompactTokens } = window.MJ.constants;

  function renderBillingView(state) {
    const u = state.analytics.usage;
    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>用量与账单</h1>
              <p>跨会话 Token 消耗、缓存节省、部门分摊与模型效能统计。</p>
            </div>
          </div>

          ${state.analytics.loading && !u ? '<div class="tix-card" style="padding:18px;"><p class="subagent-meta">正在聚合全局用量与账单数据…</p></div>' : ''}

          ${u ? `
            <div class="analytics-kpi-grid">
              <div class="tix-card stat-mini">
                <span class="stat-mini-label">任务总成功率</span>
                <span class="stat-mini-val tix-mono">${u.success_rate}%</span>
                <span class="stat-mini-sub">${u.completed_runs}/${u.total_runs} 任务成功 · ${u.failed_runs} 失败</span>
              </div>
              <div class="tix-card stat-mini">
                <span class="stat-mini-label">累计消耗与缓存节省</span>
                <span class="stat-mini-val tix-mono">¥${Number(u.total_cost_cny || 0).toFixed(4)}</span>
                <span class="stat-mini-sub">缓存节省 ¥${Number(u.total_cached_savings_cny ?? (u.total_cached_savings_usd || 0) * 7.25).toFixed(4)}（人民币计费）</span>
              </div>
              <div class="tix-card stat-mini">
                <span class="stat-mini-label">全局缓存命中率</span>
                <span class="stat-mini-val tix-mono">${u.avg_cache_hit_pct}%</span>
                <span class="stat-mini-sub">总用量 ${formatCompactTokens(u.total_tokens || 0)}</span>
              </div>
              <div class="tix-card stat-mini">
                <span class="stat-mini-label">工具调用健康度</span>
                <span class="stat-mini-val tix-mono">${(100 - (u.tool_failure_rate || 0)).toFixed(1)}%</span>
                <span class="stat-mini-sub">${u.tool_total} 次调用 · ${u.tool_failed} 次异常</span>
              </div>
            </div>

            <div class="analytics-two-col">
              <div class="tix-card" style="padding:12px 14px;">
                <div class="chart-head"><strong>按部门用量分摊</strong><span class="subagent-meta">${(u.by_department || []).length} 个部门</span></div>
                <table class="analytics-table tix-mono">
                  <thead><tr><th>部门</th><th>任务</th><th>Tokens</th><th>费用</th></tr></thead>
                  <tbody>
                    ${(u.by_department || []).map((d) => `
                      <tr><td>${escapeHtml(d.department)}</td><td>${d.runs}</td><td>${formatCompactTokens(d.tokens)}</td><td>¥${Number(d.cost_cny || 0).toFixed(3)}</td></tr>`).join('')}
                  </tbody>
                </table>
              </div>
              <div class="tix-card" style="padding:12px 14px;">
                <div class="chart-head"><strong>按模型效能分布</strong><span class="subagent-meta">${(u.by_model || []).length} 个模型</span></div>
                <table class="analytics-table tix-mono">
                  <thead><tr><th>模型</th><th>调用</th><th>缓存</th><th>费用</th></tr></thead>
                  <tbody>
                    ${(u.by_model || []).map((m) => `
                      <tr><td>${escapeHtml(m.model)}</td><td>${m.calls}</td><td>${m.avg_cache_hit_pct}%</td><td>¥${Number(m.cost_cny || 0).toFixed(3)}</td></tr>`).join('')}
                  </tbody>
                </table>
              </div>
            </div>` : ''}
        </div>
      </div>`;
  }

  function renderEvalComparisonSvg(evals) {
    const recent = (evals || []).slice(0, 10).reverse();
    if (!recent.length) {
      return '<p class="subagent-meta" style="margin:18px 0;">暂无历次评测记录，运行两次以上即可直观对比成功率变化趋势。</p>';
    }
    const w = 420;
    const h = 150;
    const padL = 28;
    const padR = 16;
    const padT = 20;
    const padB = 24;
    const innerW = w - padL - padR;
    const innerH = h - padT - padB;
    const n = recent.length;
    const stepX = n > 1 ? innerW / n : innerW;
    const barW = Math.min(24, Math.max(10, stepX * 0.45));
    const pts = [];
    const bars = recent.map((ev, idx) => {
      const pct = Math.max(0, Math.min(100, Number(ev.pass_rate || 0) * 100));
      const cx = padL + stepX * idx + stepX / 2;
      const barH = (pct / 100) * innerH;
      const y = padT + innerH - barH;
      pts.push(`${cx.toFixed(1)},${y.toFixed(1)}`);
      const label = `#${idx + 1}`;
      return `
        <rect x="${(cx - barW / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, barH).toFixed(1)}" rx="3" fill="var(--tix-surface-3)" stroke="var(--tix-border)" />
        <circle cx="${cx.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="var(--tix-success)" />
        <text x="${cx.toFixed(1)}" y="${Math.max(11, y - 6).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="var(--tix-text-secondary)" class="tix-mono">${pct.toFixed(0)}%</text>
        <text x="${cx.toFixed(1)}" y="${h - 6}" text-anchor="middle" font-size="9.5" fill="var(--tix-text-tertiary)" class="tix-mono">${label}</text>`;
    }).join('');
    const line = pts.length > 1
      ? `<polyline fill="none" stroke="var(--tix-success)" stroke-width="2" points="${pts.join(' ')}" />`
      : '';
    return `
      <svg class="eval-trend-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="历次评测成功率趋势图">
        <line x1="${padL}" y1="${padT + innerH}" x2="${w - padR}" y2="${padT + innerH}" stroke="var(--tix-divider)" stroke-width="1" />
        <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="var(--tix-divider)" stroke-dasharray="3 3" stroke-width="1" />
        <text x="4" y="${padT + 4}" font-size="9" fill="var(--tix-text-tertiary)" class="tix-mono">100</text>
        <text x="10" y="${padT + innerH}" font-size="9" fill="var(--tix-text-tertiary)" class="tix-mono">0</text>
        ${bars}
        ${line}
      </svg>`;
  }

  function renderEvalsView(state) {
    const evals = state.analytics.evals || [];
    const evalCases = state.analytics.evalCases || [];
    const latestEval = evals[0] || null;
    const prevEval = evals[1] || null;

    const currPct = latestEval ? Number(latestEval.pass_rate || 0) * 100 : null;
    const prevPct = prevEval ? Number(prevEval.pass_rate || 0) * 100 : null;
    const suiteDelta = (currPct !== null && prevPct !== null) ? (currPct - prevPct) : null;

    const regCases = (latestEval?.cases || []).filter((c) => c.category === 'regression');
    const regPassed = regCases.filter((c) => c.passed).length;
    const regPct = regCases.length ? (regPassed / regCases.length) * 100 : null;

    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>工程回归评测</h1>
              <p>本机确定性工程回归：安全拦截、工作区隔离、回滚/熔断与失败任务回放。它不是 SWE-bench / Terminal-Bench 这类模型能力基准；单次通过率只用于工程防回退。</p>
            </div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <button class="header-badge-btn" type="button" data-action="collect-failed-evals" ${state.analytics.collectingFailures ? 'disabled' : ''}>
                ${icon('rotate', 14)} <span>${state.analytics.collectingFailures ? '收集中…' : `一键收集失败任务 (${evalCases.length})`}</span>
              </button>
              <button class="header-btn-primary" type="button" data-action="run-eval-suite" ${state.analytics.runningEval ? 'disabled' : ''}>
                ${icon('activity', 14)} <span>${state.analytics.runningEval ? '评测运行中…' : '运行回归集'}</span>
              </button>
            </div>
          </div>

          ${state.analytics.loading && !evals.length && !evalCases.length ? '<div class="tix-card" style="padding:18px;"><p class="subagent-meta">正在加载评测历史与失败回归集…</p></div>' : ''}

          <div class="analytics-two-col">
            <div class="tix-card" style="padding:14px;display:flex;flex-direction:column;gap:14px;">
              <div class="chart-head">
                <strong>历次回归通过率对比</strong>
                ${suiteDelta !== null ? `<span class="eval-delta-badge tix-mono ${suiteDelta >= 0 ? 'is-up' : 'is-down'}">${suiteDelta >= 0 ? '+' : ''}${suiteDelta.toFixed(1)}%</span>` : '<span class="subagent-meta">对比基线</span>'}
              </div>

              <div class="eval-bar-group">
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;">
                  <strong>失败任务回归修复率</strong>
                  ${regPct !== null ? `<span class="eval-delta-badge tix-mono is-up">+${regPct.toFixed(1)}% (${regPassed}/${regCases.length})</span>` : '<span class="subagent-meta">收集失败任务后重跑可见</span>'}
                </div>
                <div class="eval-bar-row">
                  <span class="eval-bar-label">收集前基线</span>
                  <div class="eval-bar-track"><div class="eval-bar-fill is-before" style="width:0%;"></div></div>
                  <span class="tix-mono" style="width:48px;text-align:right;">0.0%</span>
                </div>
                <div class="eval-bar-row">
                  <span class="eval-bar-label">本轮回归重跑</span>
                  <div class="eval-bar-track"><div class="eval-bar-fill is-after" style="width:${regPct !== null ? regPct.toFixed(1) : 0}%;"></div></div>
                  <span class="tix-mono" style="width:48px;text-align:right;">${regPct !== null ? `${regPct.toFixed(1)}%` : '--'}</span>
                </div>
              </div>

              <div class="eval-bar-group" style="padding-top:8px;border-top:1px solid var(--tix-divider);">
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;">
                  <strong>回归集总通过率</strong>
                  <span class="tix-mono subagent-meta">${latestEval ? `${latestEval.passed_cases}/${latestEval.total_cases} 通过` : '待运行'}</span>
                </div>
                <div class="eval-bar-row">
                  <span class="eval-bar-label">上一轮全量</span>
                  <div class="eval-bar-track"><div class="eval-bar-fill is-before" style="width:${prevPct !== null ? prevPct.toFixed(1) : 0}%;"></div></div>
                  <span class="tix-mono" style="width:48px;text-align:right;">${prevPct !== null ? `${prevPct.toFixed(1)}%` : '--'}</span>
                </div>
                <div class="eval-bar-row">
                  <span class="eval-bar-label">本轮全量</span>
                  <div class="eval-bar-track"><div class="eval-bar-fill is-after" style="width:${currPct !== null ? currPct.toFixed(1) : 0}%;"></div></div>
                  <span class="tix-mono" style="width:48px;text-align:right;">${currPct !== null ? `${currPct.toFixed(1)}%` : '--'}</span>
                </div>
              </div>
            </div>

            <div class="tix-card" style="padding:14px;">
              <div class="chart-head">
                <strong>历次回归通过率趋势</strong>
                <span class="subagent-meta tix-mono">共 ${evals.length} 轮记录</span>
              </div>
              ${renderEvalComparisonSvg(evals)}
            </div>
          </div>

          <div class="tix-card" style="padding:14px;">
            <div class="chart-head" style="margin-bottom:8px;">
              <strong>已收集的失败回归用例 (${evalCases.length})</strong>
              <span class="subagent-meta">点击「运行回归集」时将自动与内置工程检查一同在隔离临时目录重跑</span>
            </div>
            ${evalCases.length ? `
              <div style="display:flex;flex-direction:column;gap:6px;">
                ${evalCases.map((ec) => `
                  <div class="cp-card" style="padding:8px 10px;display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
                    <div style="min-width:0;flex:1;">
                      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                        <strong style="font-size:12.5px;">${escapeHtml(ec.name)}</strong>
                        <span class="scope-pill tix-mono">${escapeHtml(ec.original_status)}</span>
                        <span class="tix-mono subagent-meta">${escapeHtml(ec.source_run_id || ec.id)}</span>
                      </div>
                      ${ec.original_error ? `<div class="tix-mono subagent-meta" style="margin-top:2px;overflow-wrap:anywhere;">原异常: ${escapeHtml(ec.original_error)}</div>` : ''}
                    </div>
                    <button class="icon-btn" type="button" data-action="delete-eval-case" data-ecid="${escapeHtml(ec.id)}" aria-label="移除回归用例">${icon('trash', 13)}</button>
                  </div>`).join('')}
              </div>` : '<p class="subagent-meta" style="margin:4px 0 0;">暂未收集失败任务。点击右上角「一键收集失败任务」即可从历史失败/中断/熔断会话中抽取回归用例。</p>'}
          </div>

          <div class="tix-card" style="padding:14px;">
            <div class="chart-head">
              <strong>最新回归评测明细（Eval Harness）</strong>
              <span class="subagent-meta tix-mono">${latestEval ? `通过率 ${(latestEval.pass_rate * 100).toFixed(1)}% (${latestEval.passed_cases}/${latestEval.total_cases}) · 平均 ${latestEval.avg_duration_ms}ms` : '尚未运行评测'}</span>
            </div>
            ${latestEval ? `
              <table class="analytics-table">
                <thead><tr><th>用例</th><th>来源 / 分类</th><th>状态</th><th>耗时</th><th>详情</th></tr></thead>
                <tbody>
                  ${(latestEval.cases || []).map((c) => `
                    <tr>
                      <td><strong>${escapeHtml(c.name)}</strong> <span class="tix-mono subagent-meta">${escapeHtml(c.id)}</span></td>
                      <td><span class="scope-pill">${c.category === 'regression' ? '失败回归' : '内置基准'}</span> <span class="tix-mono subagent-meta">${escapeHtml(c.category)}</span></td>
                      <td><span class="status-tag"><span class="status-dot dot-${c.passed ? 'completed' : 'failed'}"></span><span>${c.passed ? 'PASS' : 'FAIL'}</span></span></td>
                      <td class="tix-mono">${c.duration_ms}ms</td>
                      <td class="tix-mono subagent-meta">${escapeHtml(c.detail)}</td>
                    </tr>`).join('')}
                </tbody>
              </table>` : '<p class="subagent-meta" style="margin:6px 0 0;">点击右上角「运行全量评测」即可一键验证内置基准与失败回归用例。</p>'}
          </div>
        </div>
      </div>`;
  }

  window.MJ.views = Object.assign(window.MJ.views || {}, {
    renderBillingView,
    renderEvalComparisonSvg,
    renderEvalsView,
  });
})();

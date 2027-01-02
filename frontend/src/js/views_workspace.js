/* Multi-JAgent — Workspace Secondary Views (Billing, Evals, Memory, Rules, MCP, Settings, Agents) */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const {
    icon,
    escapeHtml,
    formatCompactTokens,
    workspaceFolderName,
  } = window.MJ.constants;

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

  function resolveActiveProjectPath(state) {
    if (state.activeProjectPath) return state.activeProjectPath;
    const runWs = String(state.currentRun?.workspace_path || '').trim();
    const matched = (state.projects || []).find((p) => p.path === runWs);
    if (matched) return matched.path;
    return (state.projects[0] && state.projects[0].path) || runWs || '';
  }

  function renderProjectBar(state, contextLabel) {
    const activePath = resolveActiveProjectPath(state);
    const projects = state.projects || [];
    const hasActiveInList = projects.some((p) => p.path === activePath);
    const options = hasActiveInList || !activePath
      ? projects
      : [{ path: activePath, name: workspaceFolderName(activePath), is_default: false }, ...projects];
    return `
      <div class="tix-card project-context-bar">
        <div class="project-context-left">
          <span class="scope-pill">${icon('folder', 12)} <span>所属项目</span></span>
          <select id="project-bar-select" class="home-ws-input" style="max-width:440px;flex:1;min-width:220px;" aria-label="选择项目目录">
            ${options.map((p) => `<option value="${escapeHtml(p.path)}" ${p.path === activePath ? 'selected' : ''}>${escapeHtml(p.name)}${p.is_default ? '（默认项目）' : ''} — ${escapeHtml(p.path)}</option>`).join('')}
          </select>
          <button class="file-chip" type="button" data-action="open-ws-picker" data-target="project">${icon('folder', 12)} 选择其他目录…</button>
        </div>
        <span class="subagent-meta">项目规则与项目级配置按「本地项目目录」生效，与单个会话无关（${escapeHtml(contextLabel)}）。</span>
      </div>`;
  }

  function renderMemoryView(state) {
    const em = state.extModal;
    const activeProj = resolveActiveProjectPath(state);
    const projects = state.projects || [];
    const hasScopeInProjects = em.memScope === 'global' || projects.some((p) => p.path === em.memScope);
    const projectOpts = hasScopeInProjects || !em.memScope
      ? projects
      : [{ path: em.memScope, name: workspaceFolderName(em.memScope), is_default: false }, ...projects];
    const filteredMems = (em.memories || []).filter((m) => {
      if (state.memFilter === 'global') return m.scope === 'global';
      if (state.memFilter === 'project') return activeProj && m.scope === activeProj;
      return true;
    });
    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>记忆管理</h1>
              <p>区分「全局记忆（跨所有项目）」与「指定本地项目记忆」，与临时会话完全解耦。</p>
            </div>
          </div>

          <div class="tix-card" style="padding:16px;">
            <form id="mem-add-form" style="display:flex;flex-direction:column;gap:10px;margin-bottom:16px;">
              <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                <label class="subagent-meta" for="mem-scope-sel" style="min-width:64px;">生效范围</label>
                <select id="mem-scope-sel" class="home-ws-input" style="flex:1;min-width:260px;">
                  <option value="global" ${em.memScope === 'global' ? 'selected' : ''}>全局记忆（所有项目均自动注入）</option>
                  ${projectOpts.map((p) => `<option value="${escapeHtml(p.path)}" ${em.memScope === p.path ? 'selected' : ''}>项目：${escapeHtml(p.name)} (${escapeHtml(p.path)})</option>`).join('')}
                </select>
                <select id="mem-cat-inp" class="home-ws-input" style="width:150px;" aria-label="记忆分类">
                  <option value="preference" ${em.memCat === 'preference' ? 'selected' : ''}>偏好 (preference)</option>
                  <option value="architecture" ${em.memCat === 'architecture' ? 'selected' : ''}>架构 (architecture)</option>
                  <option value="workflow" ${em.memCat === 'workflow' ? 'selected' : ''}>流程 (workflow)</option>
                  <option value="convention" ${em.memCat === 'convention' ? 'selected' : ''}>规范 (convention)</option>
                  <option value="general" ${em.memCat === 'general' ? 'selected' : ''}>通用 (general)</option>
                </select>
              </div>
              <textarea id="mem-content-inp" class="tix-textarea" rows="4" placeholder="输入多行持久化记忆，例如：&#10;1. 本项目统一使用 uv 与 pytest，禁止直接修改生产数据库迁移脚本；&#10;2. 所有对外 HTTP 请求必须经过 httpx 并设置 15s 超时。">${escapeHtml(em.memDraft)}</textarea>
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <span class="subagent-meta tix-mono">${(em.memDraft || '').length} 字符 · 仅全局或绑定到真实项目目录，不绑定单个会话</span>
                <button class="btn-primary" type="submit">保存记忆</button>
              </div>
            </form>

            <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding-top:10px;border-top:1px solid var(--tix-divider);margin-bottom:10px;">
              <div class="chip-row">
                <button class="file-chip ${state.memFilter === 'all' ? 'active' : ''}" type="button" data-action="mem-filter" data-filter="all">全部 (${(em.memories || []).length})</button>
                <button class="file-chip ${state.memFilter === 'global' ? 'active' : ''}" type="button" data-action="mem-filter" data-filter="global">仅全局</button>
                ${activeProj ? `<button class="file-chip ${state.memFilter === 'project' ? 'active' : ''}" type="button" data-action="mem-filter" data-filter="project">仅项目: ${escapeHtml(workspaceFolderName(activeProj))}</button>` : ''}
              </div>
            </div>

            ${em.loading ? '<p class="subagent-meta">正在加载记忆列表…</p>' : `
              <div style="display:flex;flex-direction:column;gap:8px;">
                ${filteredMems.length ? filteredMems.map((m) => `
                  <div class="cp-card" style="padding:10px 12px;display:flex;justify-content:space-between;gap:10px;align-items:flex-start;">
                    <div style="min-width:0;flex:1;">
                      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:4px;">
                        <span class="scope-pill">${m.scope === 'global' ? '全局' : `项目：${escapeHtml(workspaceFolderName(m.scope))}`}</span>
                        <span class="tix-mono subagent-meta">${escapeHtml(m.category)}</span>
                        ${m.scope !== 'global' ? `<span class="tix-mono subagent-meta" title="${escapeHtml(m.scope)}">${escapeHtml(m.scope)}</span>` : ''}
                      </div>
                      <div style="font-size:13px;line-height:1.55;color:var(--tix-text);white-space:pre-wrap;overflow-wrap:anywhere;">${escapeHtml(m.content)}</div>
                    </div>
                    <button class="icon-btn" type="button" data-action="delete-memory" data-mid="${escapeHtml(m.id)}" aria-label="删除记忆">${icon('trash', 14)}</button>
                  </div>`).join('') : '<p class="subagent-meta">当前筛选条件下暂无持久化记忆。</p>'}
              </div>`}
          </div>
        </div>
      </div>`;
  }

  function renderRulesView(state) {
    const em = state.extModal;
    const srcs = em.rules?.sources || [];
    const rContent = em.rules?.content || '';
    const activeProj = em.rules?.workspace_path || resolveActiveProjectPath(state);
    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>项目规则</h1>
              <p>按本地项目目录读取与编辑 <code>AGENTS.md</code>，并自动汇总 <code>CLAUDE.md</code>、<code>.cursorrules</code> 与 <code>.multijagent/rules/*.md</code>。</p>
            </div>
          </div>

          ${renderProjectBar(state, '绑定到所选项目根目录')}

          <div class="tix-card" style="padding:14px;">
            <form id="project-rules-form" style="display:flex;flex-direction:column;gap:10px;">
              <div class="chart-head">
                <div>
                  <strong>编辑项目主规则：<code>AGENTS.md</code></strong>
                  <div class="tix-mono subagent-meta" style="margin-top:2px;">${escapeHtml(activeProj)}</div>
                </div>
                <button class="btn-primary" type="submit" ${state.rulesSaving ? 'disabled' : ''}>${state.rulesSaving ? '保存中…' : '保存 AGENTS.md'}</button>
              </div>
              <textarea id="rules-content-inp" class="tix-textarea tix-mono" rows="12" placeholder="# 项目开发与协作规范&#10;- 所有模块必须补充 pytest 单元测试...">${escapeHtml(state.rulesDraft)}</textarea>
            </form>
          </div>

          <div class="tix-card" style="padding:14px;">
            <div class="chart-head" style="margin-bottom:8px;">
              <strong>已发现的完整规则汇总</strong>
              <span class="subagent-meta">${srcs.length} 个规则文件</span>
            </div>
            ${em.loading ? '<p class="subagent-meta">正在扫描项目规则文件…</p>' : `
              ${srcs.length ? `<div class="chip-row" style="margin-bottom:10px;">${srcs.map((s) => `<span class="file-chip tix-mono">${escapeHtml(s)}</span>`).join('')}</div>` : ''}
              ${rContent ? `<pre class="code-viewer" style="max-height:420px;"><code>${escapeHtml(rContent)}</code></pre>` : '<p class="subagent-meta">当前项目目录下暂无规则文件，可在上方直接编写并保存 <code>AGENTS.md</code>。</p>'}`}
          </div>
        </div>
      </div>`;
  }

  function renderMcpView(state) {
    const em = state.extModal;
    const f = state.mcpForm;
    const activeProj = resolveActiveProjectPath(state);
    const tr = f.testResult;
    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>MCP 扩展</h1>
              <p>配置全局或项目级 MCP 工具端点、鉴权凭据，并实时测试连接可达性与可用工具列表。</p>
            </div>
            <button class="header-badge-btn" type="button" data-action="mcp-probe-all">
              ${icon('activity', 14)} <span>全部探测</span>
            </button>
          </div>

          ${renderProjectBar(state, '切换查看或新增项目级 MCP')}

          <div class="tix-card" style="padding:16px;">
            <div class="chart-head" style="margin-bottom:10px;">
              <strong>${f.editing ? `编辑 MCP 服务：${escapeHtml(f.name)}` : '添加 MCP 服务端点'}</strong>
              ${f.editing ? '<button class="file-chip" type="button" data-action="mcp-cancel-edit">取消编辑</button>' : ''}
            </div>
            <form id="mcp-save-form" style="display:flex;flex-direction:column;gap:10px;">
              <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;">
                <div class="field">
                  <label for="mcp-name">服务名称 *</label>
                  <input id="mcp-name" class="tix-mono" type="text" value="${escapeHtml(f.name)}" ${f.editing ? 'readonly' : ''} placeholder="例如：github / postgres-mcp" />
                </div>
                <div class="field">
                  <label for="mcp-scope">生效范围</label>
                  <select id="mcp-scope" class="home-ws-input" ${f.editing ? 'disabled' : ''}>
                    <option value="global" ${f.scope === 'global' ? 'selected' : ''}>全局 MCP（所有项目可用）</option>
                    ${activeProj ? `<option value="project" ${f.scope === 'project' ? 'selected' : ''}>仅项目：${escapeHtml(workspaceFolderName(activeProj))}</option>` : ''}
                  </select>
                </div>
                <div class="field">
                  <label for="mcp-transport">传输协议</label>
                  <select id="mcp-transport" class="home-ws-input">
                    <option value="http" ${f.transport === 'http' ? 'selected' : ''}>HTTP / Streamable HTTP</option>
                    <option value="stdio" ${f.transport === 'stdio' ? 'selected' : ''}>Stdio 本地子进程</option>
                  </select>
                </div>
              </div>

              ${f.transport === 'http' ? `
                <div class="field">
                  <label for="mcp-url">端点 URL *</label>
                  <input id="mcp-url" class="tix-mono" type="url" value="${escapeHtml(f.url)}" placeholder="https://mcp.example.com/mcp 或 http://127.0.0.1:9000/mcp" />
                </div>
                <div style="display:grid;grid-template-columns:180px 1fr;gap:10px;">
                  <div class="field">
                    <label for="mcp-auth-type">鉴权方式</label>
                    <select id="mcp-auth-type" class="home-ws-input">
                      <option value="none" ${f.auth_type === 'none' ? 'selected' : ''}>无鉴权</option>
                      <option value="bearer" ${f.auth_type === 'bearer' ? 'selected' : ''}>Bearer Token</option>
                      <option value="api_key" ${f.auth_type === 'api_key' ? 'selected' : ''}>API Key Header</option>
                      <option value="custom" ${f.auth_type === 'custom' ? 'selected' : ''}>自定义 Headers JSON</option>
                    </select>
                  </div>
                  ${f.auth_type === 'bearer' ? `
                    <div class="field">
                      <label for="mcp-auth-token">Bearer Token</label>
                      <input id="mcp-auth-token" class="tix-mono" type="password" value="${escapeHtml(f.auth_token)}" placeholder="${f.editing ? '留空保持已保存 Token 不变' : '输入 Token（自动添加 Bearer 前缀）'}" />
                    </div>` : ''}
                  ${f.auth_type === 'api_key' ? `
                    <div style="display:grid;grid-template-columns:160px 1fr;gap:8px;">
                      <div class="field"><label for="mcp-auth-header">Header 名称</label><input id="mcp-auth-header" class="tix-mono" type="text" value="${escapeHtml(f.auth_header_name || 'X-API-Key')}" /></div>
                      <div class="field"><label for="mcp-auth-token">API Key 值</label><input id="mcp-auth-token" class="tix-mono" type="password" value="${escapeHtml(f.auth_token)}" placeholder="${f.editing ? '留空保持原值不变' : '输入密钥'}" /></div>
                    </div>` : ''}
                  ${f.auth_type === 'custom' ? `
                    <div class="field">
                      <label for="mcp-headers-json">Headers JSON</label>
                      <input id="mcp-headers-json" class="tix-mono" type="text" value="${escapeHtml(f.headersJson)}" placeholder='{"X-Tenant": "acme", "Authorization": "Token xxx"}' />
                    </div>` : ''}
                  ${f.auth_type === 'none' ? '<div class="field"><label>鉴权说明</label><div class="subagent-meta" style="padding:7px 0;">直接请求端点，不附加鉴权请求头。</div></div>' : ''}
                </div>
              ` : `
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
                  <div class="field"><label for="mcp-cmd">启动命令 *</label><input id="mcp-cmd" class="tix-mono" type="text" value="${escapeHtml(f.command)}" placeholder="例如：npx / uvx / python" /></div>
                  <div class="field"><label for="mcp-args">命令参数（空格分隔）</label><input id="mcp-args" class="tix-mono" type="text" value="${escapeHtml(f.args)}" placeholder="例如：-y @modelcontextprotocol/server-filesystem ." /></div>
                </div>
                <div class="field">
                  <label for="mcp-env-json">环境变量 JSON（可选）</label>
                  <input id="mcp-env-json" class="tix-mono" type="text" value="${escapeHtml(f.envJson)}" placeholder='{"GITHUB_TOKEN": "ghp_xxx"}' />
                </div>
              `}

              ${tr ? `
                <div class="mcp-test-banner ${tr.ok ? 'is-ok' : 'is-fail'}">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                    <strong>${tr.ok ? `连接成功 · 发现 ${tr.tool_count} 个工具` : '连接失败'}</strong>
                    <span class="tix-mono subagent-meta">${tr.latency_ms} ms</span>
                  </div>
                  ${tr.error ? `<p class="form-error" style="margin:4px 0 0;">${escapeHtml(tr.error)}</p>` : ''}
                  ${(tr.tools || []).length ? `<div class="chip-row" style="margin-top:6px;">${tr.tools.map((tool) => `<span class="file-chip tix-mono" title="${escapeHtml(tool.description || '')}">${escapeHtml(tool.name)}</span>`).join('')}</div>` : ''}
                </div>` : ''}

              <div class="modal-actions" style="justify-content:flex-end;">
                <button class="btn-ghost" type="button" data-action="mcp-test-form" ${f.testing ? 'disabled' : ''}>${f.testing ? '正在探测…' : '测试连接'}</button>
                <button class="btn-primary" type="submit" ${f.saving ? 'disabled' : ''}>${f.saving ? '保存中…' : '保存配置'}</button>
              </div>
            </form>
          </div>

          <div class="tix-card" style="padding:14px;">
            <div class="chart-head" style="margin-bottom:8px;">
              <strong>已配置的 MCP 服务 (${em.mcpServers.length})</strong>
            </div>
            ${em.loading ? '<p class="subagent-meta">正在读取 MCP 配置…</p>' : `
              <div style="display:flex;flex-direction:column;gap:8px;">
                ${em.mcpServers.length ? em.mcpServers.map((s) => {
                  const key = `${s.scope}:${s.name}`;
                  const probe = state.mcpSavedTests[key];
                  const connState = probe ? probe.connected : s.connected;
                  const errMsg = probe ? probe.error : s.error;
                  const toolsList = probe ? (probe.tools || []).map((x) => x.name || x) : (s.tools || []);
                  const toolCnt = probe ? probe.tool_count : s.tool_count;
                  const statusLabel = connState === true
                    ? `已连通 · ${toolCnt} 工具${probe?.latency_ms ? ` (${probe.latency_ms}ms)` : ''}`
                    : (connState === false ? '连接失败' : '已配置 · 未探测');
                  const dotCls = connState === true ? 'completed' : (connState === false ? 'failed' : 'queued');
                  return `
                    <div class="cp-card" style="padding:10px 12px;">
                      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                          <strong class="tix-mono" style="font-size:12.5px;">${escapeHtml(s.name)}</strong>
                          <span class="scope-pill">${escapeHtml(s.scope === 'global' ? '全局' : `项目：${s.scope_name}`)}</span>
                          <span class="tix-mono subagent-meta">${escapeHtml(s.transport)}</span>
                          ${s.has_auth ? `<span class="scope-pill tix-mono" title="${escapeHtml(s.masked_auth || '')}">${escapeHtml(s.auth_type)} · ${escapeHtml(s.masked_auth || '已配置')}</span>` : ''}
                        </div>
                        <div style="display:flex;align-items:center;gap:6px;">
                          <span class="status-tag"><span class="status-dot dot-${dotCls}"></span><span>${escapeHtml(statusLabel)}</span></span>
                          <button class="file-chip" type="button" data-action="mcp-test-saved" data-name="${escapeHtml(s.name)}" data-scope="${escapeHtml(s.scope)}" data-path="${escapeHtml(s.scope_path)}">测试</button>
                          <button class="file-chip" type="button" data-action="mcp-edit" data-name="${escapeHtml(s.name)}" data-scope="${escapeHtml(s.scope)}">编辑</button>
                          <button class="icon-btn" type="button" data-action="mcp-delete" data-name="${escapeHtml(s.name)}" data-scope="${escapeHtml(s.scope)}" data-path="${escapeHtml(s.scope_path)}" aria-label="删除 MCP">${icon('trash', 13)}</button>
                        </div>
                      </div>
                      <div class="tix-mono subagent-meta" style="margin-top:4px;overflow-wrap:anywhere;">
                        ${s.transport === 'http' ? escapeHtml(s.url) : escapeHtml(`${s.command} ${(s.args || []).join(' ')}`.trim())}
                      </div>
                      ${errMsg ? `<p class="form-error" style="margin:6px 0 0;">${escapeHtml(errMsg)}</p>` : ''}
                      ${toolsList.length ? `<div class="chip-row" style="margin-top:8px;">${toolsList.map((tn) => `<span class="file-chip tix-mono">${escapeHtml(tn)}</span>`).join('')}</div>` : ''}
                    </div>`;
                }).join('') : '<p class="subagent-meta">暂无已配置的 MCP 服务，请在上方表单添加端点并测试连接。</p>'}
              </div>`}
          </div>
        </div>
      </div>`;
  }

  function renderSettingsView(state) {
    const em = state.extModal;
    const prov = state.meta?.provider || {};
    const sd = em.settingsDraft || {
      planner_model: prov.planner_model || '',
      fast_model: prov.fast_model || '',
      max_cost_usd: prov.max_cost_usd ?? 0,
      require_approval: Boolean(prov.require_approval),
      allow_shell: Boolean(prov.allow_shell),
      sandbox_mode: prov.sandbox_mode || 'process',
    };
    const sb = state.analytics.usage?.sandbox || {
      sandbox_mode: prov.sandbox_mode || 'process',
      secret_scrubbing: true,
      ssrf_guard: true,
      approval_gate: Boolean(prov.require_approval),
      docker_available: false,
    };
    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>运行与安全</h1>
              <p>配置主/子代理模型路由、费用熔断上限、执行沙盒隔离与高危操作审批策略。</p>
            </div>
          </div>

          <div class="tix-card" style="padding:12px 14px;display:flex;flex-direction:column;gap:8px;">
            <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
              <strong style="font-size:12.5px;">Agent Harness 安全宪法与防护机制</strong>
              <span class="scope-pill tix-mono">v${escapeHtml(state.meta?.harness?.version || '1.0.0')} · 连续拦截 ${escapeHtml(String(state.meta?.harness?.max_consecutive_blocks || 3))} 次熔断</span>
            </div>
            <div class="chip-row tix-mono">
              ${(state.meta?.harness?.hard_block_rules || ['HRN-DESTRUCTIVE-CMD','HRN-PIPE-TO-SHELL','HRN-EXFILTRATION','HRN-SENSITIVE-PATH']).map((r) => `<span class="file-chip">${escapeHtml(r)}</span>`).join('')}
            </div>
          </div>

          <div class="tix-card" style="padding:12px 14px;display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;">
            <strong style="font-size:12.5px;">安全沙盒与治理策略</strong>
            <div class="chip-row tix-mono">
              <span class="file-chip">沙盒模式: ${escapeHtml(sb.sandbox_mode)}</span>
              <span class="file-chip">密钥脱敏: ${sb.secret_scrubbing ? '已启用' : '关闭'}</span>
              <span class="file-chip">SSRF 防护: ${sb.ssrf_guard ? '已启用' : '关闭'}</span>
              <span class="file-chip">高危审批门: ${sb.approval_gate ? '强制审批' : '自动放行'}</span>
              <span class="file-chip">Docker: ${sb.docker_available ? '可用' : '未安装'}</span>
            </div>
          </div>

          <div class="tix-card" style="padding:14px;">
            <form id="runtime-settings-form" style="display:flex;flex-direction:column;gap:12px;">
              <div class="field"><label for="set-planner">Planner 模型（主 Agent / 架构师）</label><input id="set-planner" class="tix-mono" type="text" value="${escapeHtml(sd.planner_model || '')}" placeholder="留空则使用默认模型" /></div>
              <div class="field"><label for="set-fast">Fast 模型（Explorer / 分析 / 评审）</label><input id="set-fast" class="tix-mono" type="text" value="${escapeHtml(sd.fast_model || '')}" placeholder="留空则使用默认模型" /></div>
              <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
                <div class="field"><label for="set-cost">单次运行费用上限 (USD, 0=不限)</label><input id="set-cost" class="tix-mono" type="number" step="0.01" min="0" value="${escapeHtml(String(sd.max_cost_usd ?? 0))}" /></div>
                <div class="field"><label for="set-sandbox">执行沙盒模式</label><select id="set-sandbox" class="home-ws-input"><option value="process" ${sd.sandbox_mode === 'process' ? 'selected' : ''}>process（进程密钥脱敏）</option><option value="docker" ${sd.sandbox_mode === 'docker' ? 'selected' : ''}>docker（容器隔离）</option></select></div>
              </div>
              <div style="display:flex;flex-wrap:wrap;gap:14px;font-size:12.5px;">
                <label class="xray-check"><input id="set-approval" type="checkbox" ${sd.require_approval ? 'checked' : ''} /> <span>高危操作强制审批</span></label>
                <label class="xray-check"><input id="set-shell" type="checkbox" ${sd.allow_shell ? 'checked' : ''} /> <span>允许非完全权限执行 Shell</span></label>
                <label class="xray-check"><input id="set-notify" type="checkbox" ${state.desktopNotify ? 'checked' : ''} /> <span>长任务完成/审批桌面提醒</span></label>
              </div>
              <div class="modal-actions"><button class="btn-primary" type="submit" ${em.settingsSaving ? 'disabled' : ''}>${em.settingsSaving ? '保存中…' : '应用运行设置'}</button></div>
            </form>
          </div>
        </div>
      </div>`;
  }

  function renderAgentsView(state, run) {
    const profiles = state.meta?.subagent_profiles || state.meta?.subagents || [];
    const subs = run?.subagents || [];
    return `
      <div class="canvas-scroll">
        <div class="tix-page">
          <div class="page-header">
            <div>
              <h1>SubAgent 角色模板</h1>
              <p>可派发的内置角色模板库。当前 run 实际创建的成员另见右侧「协同成员」页；下方计数只表示本次 run 已派发的实例数。</p>
            </div>
            ${run?.id && subs.length ? `<button class="file-chip" type="button" data-action="open-inspector-tab" data-tab="members">查看协同成员 (${subs.length}) →</button>` : ''}
          </div>
          <div class="agents-grid">
            ${profiles.map((p) => {
              const count = subs.filter((s) => s.agent_type === p.name).length;
              return `
                <article class="tix-card agent-profile-card">
                  <div style="display:flex;align-items:center;justify-content:space-between;">
                    <strong style="font-size:13.5px;">${escapeHtml(p.display_name || p.name)}</strong>
                    <span class="subagent-meta">${escapeHtml(p.name)}${count ? ` · 当前 run 已派发 ×${count}` : ''}</span>
                  </div>
                  <p style="margin:0;font-size:12px;color:var(--tix-text-secondary);line-height:1.55;">${escapeHtml(p.description)}</p>
                  <div class="chip-row">${(p.tools || []).slice(0, 6).map((t) => `<span class="file-chip">${escapeHtml(t)}</span>`).join('')}</div>
                </article>`;
            }).join('')}
          </div>
        </div>
      </div>`;
  }


  window.MJ.views = {
    renderBillingView,
    renderEvalComparisonSvg,
    renderEvalsView,
    resolveActiveProjectPath,
    renderProjectBar,
    renderMemoryView,
    renderRulesView,
    renderMcpView,
    renderSettingsView,
    renderAgentsView,
  };
})();

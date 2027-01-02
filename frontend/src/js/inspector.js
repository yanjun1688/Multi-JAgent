/* Multi-JAgent — Right Inspector Shell & Tab Renderers */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const {
    PERSONAS,
    STATUS_LABEL,
    TASK_STATUS_LABEL,
    POLICY_DECISION_LABEL,
    icon,
    escapeHtml,
    formatCompactTokens,
    formatBytes,
    shortTime,
    formatDurationRun,
    isActive,
  } = window.MJ.constants;
  const { seriesOpacity, computeTrajectoryMetrics } = window.MJ.inspectorMetrics;
  const { renderContextCacheSvg } = window.MJ.inspectorChart;
  const renderMarkdown = (t) => (window.MJ.renderMarkdown ? window.MJ.renderMarkdown(t) : escapeHtml(t));

  function renderPolicyBadge(decision, ruleId) {
    const key = String(decision || 'allow').toLowerCase();
    const label = POLICY_DECISION_LABEL[key] || decision || '';
    const chip = ruleId ? `<span class="policy-chip">${escapeHtml(ruleId)}</span>` : '';
    return `<span class="policy-badge is-${escapeHtml(key)}">${escapeHtml(label)}</span>${chip}`;
  }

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

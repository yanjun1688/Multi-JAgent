/* Multi-JAgent — Overlays, Modals & Root Render */
(() => {
  'use strict';

  const A = window.MJ._app;
  const {
    state, flags,
    PACE_MODES, PERSONAS, STATUS_LABEL, TASK_STATUS_LABEL, EVENT_LABELS,
    PERMISSION_MODES, ICONS, IS_MAC, KBD_SEARCH,
    icon, escapeHtml, formatNumber, formatCompactTokens, formatBytes, shortTime,
    formatDurationRun, workspaceFolderName, isActive,
    computeTrajectoryMetrics, renderContextCacheSvg, renderInspector,
    renderTaskLedgerHtml, renderPolicyBadge, renderGateBlockedCard,
    renderBillingView, renderEvalsView, resolveActiveProjectPath,
    renderMemoryView, renderRulesView, renderMcpView, renderSettingsView, renderAgentsView,
    renderUsersView,
    runView, needsResync, shouldResubscribe, shouldCloseStream,
    isActiveStatus, isTerminalStatus, SYNC_POLL_MS,
  } = A;

  const currentRunView = (...args) => A.currentRunView(...args);
  const syncThemeColor = (...args) => A.syncThemeColor(...args);
  const applyTheme = (...args) => A.applyTheme(...args);
  const toggleTheme = (...args) => A.toggleTheme(...args);
  const api = (...args) => A.api(...args);
  const renderInline = (...args) => A.renderInline(...args);
  const renderMarkdown = (...args) => A.renderMarkdown(...args);
  const renderSidebar = (...args) => A.renderSidebar(...args);
  const renderTopHeader = (...args) => A.renderTopHeader(...args);
  const renderHomeView = (...args) => A.renderHomeView(...args);
  const renderChatView = (...args) => A.renderChatView(...args);
  const showToast = (...args) => A.showToast(...args);
  const streamRunIsTerminal = (...args) => A.streamRunIsTerminal(...args);
  const clearStreamReconnect = (...args) => A.clearStreamReconnect(...args);
  const scheduleStreamReconnect = (...args) => A.scheduleStreamReconnect(...args);
  const closeStream = (...args) => A.closeStream(...args);
  const emptyLiveStream = (...args) => A.emptyLiveStream(...args);
  const stashFollowupComposer = (...args) => A.stashFollowupComposer(...args);
  const loadFollowupComposer = (...args) => A.loadFollowupComposer(...args);
  const resetRunScopedUi = (...args) => A.resetRunScopedUi(...args);
  const renderLiveStreamHtml = (...args) => A.renderLiveStreamHtml(...args);
  const renderApprovalBannerHtml = (...args) => A.renderApprovalBannerHtml(...args);
  const notifyDesktop = (...args) => A.notifyDesktop(...args);
  const attachStream = (...args) => A.attachStream(...args);
  const loadBillingData = (...args) => A.loadBillingData(...args);
  const loadEvalsData = (...args) => A.loadEvalsData(...args);
  const loadWorkspaceSection = (...args) => A.loadWorkspaceSection(...args);
  const openContextXray = (...args) => A.openContextXray(...args);
  const browseWorkspaceDir = (...args) => A.browseWorkspaceDir(...args);
  const openWorkspacePicker = (...args) => A.openWorkspacePicker(...args);
  const loadWsFile = (...args) => A.loadWsFile(...args);
  const runSignature = (...args) => A.runSignature(...args);
  const cacheRunEntry = (...args) => A.cacheRunEntry(...args);
  const ensureInspectorFilesLoaded = (...args) => A.ensureInspectorFilesLoaded(...args);
  const selectRun = (...args) => A.selectRun(...args);
  const warnSyncFailure = (...args) => A.warnSyncFailure(...args);
  const syncRunsRow = (...args) => A.syncRunsRow(...args);
  const reconcileStream = (...args) => A.reconcileStream(...args);
  const syncSelectedRun = (...args) => A.syncSelectedRun(...args);
  const refreshAll = (...args) => A.refreshAll(...args);
  const boot = (...args) => A.boot(...args);
  const startSyncPolling = (...args) => A.startSyncPolling(...args);

  function renderOverlays() {
    const root = document.getElementById('modal-root');
    if (!root) return;
    const parts = [];
    if (state.directiveOpen) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-directive"></div>
          <form id="directive-form" class="modal" role="dialog" aria-modal="true" aria-labelledby="dir-title">
            <header class="modal-head">
              <h2 id="dir-title">下达新任务指令</h2>
              <button class="icon-btn" type="button" data-action="close-directive" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="dir-name">任务标题 *</label>
              <input id="dir-name" type="text" required value="${escapeHtml(state.directiveDraft.title)}" placeholder="例如：实现高并发分布式限流网关模块" />
            </div>
            <div class="field">
              <label for="dir-desc">任务目标与验收要求 *</label>
              <textarea id="dir-desc" rows="4" required placeholder="清晰描述要完成的功能模块、技术约束与测试要求…">${escapeHtml(state.directiveDraft.description)}</textarea>
            </div>
            <div class="field">
              <label for="dir-ws">目标工作区路径（可选）</label>
              <input id="dir-ws" type="text" value="${escapeHtml(state.directiveDraft.workspace_path)}" placeholder="留空则新建隔离沙盒目录" />
            </div>
            <div class="field">
              <label>工作区权限</label>
              <div class="perm-radio-group" role="radiogroup" aria-label="工作区权限">
                ${PERMISSION_MODES.map((m) => {
                  const active = (state.directiveDraft.permission_mode || 'workspace_write') === m.id;
                  return `
                    <button class="perm-radio-card ${active ? 'active' : ''}" type="button" role="radio" aria-checked="${active ? 'true' : 'false'}" data-action="select-directive-perm" data-mode="${m.id}">
                      <span class="perm-option-icon">${icon(m.icon, 15)}</span>
                      <span class="perm-option-body">
                        <strong>${escapeHtml(m.label)}</strong>
                        <span>${escapeHtml(m.desc)}</span>
                      </span>
                      <span class="perm-option-check">${active ? icon('check', 14) : ''}</span>
                    </button>`;
                }).join('')}
              </div>
            </div>
            ${state.directiveError ? `<p class="form-error">${escapeHtml(state.directiveError)}</p>` : ''}
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-directive">取消</button>
              <button class="btn-primary" type="submit" ${state.directiveSending ? 'disabled' : ''}>${state.directiveSending ? '启动中…' : '立即启动'}</button>
            </div>
          </form>
        </div>`);
    }
    if (state.searchOpen) {
      const q = state.searchQuery.trim().toLowerCase();
      const matched = state.runs.filter((r) => !q || String(r.title || '').toLowerCase().includes(q) || String(r.id || '').toLowerCase().includes(q));
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-search"></div>
          <div class="modal" role="dialog" aria-modal="true" aria-labelledby="search-title">
            <header class="modal-head">
              <h2 id="search-title">快速切换会话 (${KBD_SEARCH})</h2>
              <button class="icon-btn" type="button" data-action="close-search" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <input id="search-input" type="text" value="${escapeHtml(state.searchQuery)}" placeholder="输入任务标题或 Run ID 搜索…" autofocus />
            </div>
            <div style="max-height:280px;overflow-y:auto;display:flex;flex-direction:column;gap:4px;">
              ${matched.length ? matched.map((r) => `
                <button class="board-item" type="button" data-action="pick-search-run" data-run-id="${escapeHtml(r.id)}">
                  <div style="display:flex;align-items:center;gap:7px;">
                    <span class="status-dot dot-${escapeHtml(r.status)}"></span>
                    <strong>${escapeHtml(r.title)}</strong>
                  </div>
                  <span class="tix-mono">${escapeHtml(r.id)} · ${escapeHtml(STATUS_LABEL[r.status] || r.status)}</span>
                </button>`).join('') : '<p class="subagent-meta">无匹配会话</p>'}
            </div>
          </div>
        </div>`);
    }
    if (state.renameTarget) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-rename"></div>
          <form id="rename-form" class="modal" role="dialog" aria-modal="true" aria-labelledby="ren-title">
            <header class="modal-head">
              <h2 id="ren-title">重命名会话</h2>
              <button class="icon-btn" type="button" data-action="close-rename" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="ren-input">会话标题 *</label>
              <input id="ren-input" type="text" required maxlength="120" value="${escapeHtml(state.renameDraft)}" />
            </div>
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-rename">取消</button>
              <button class="btn-primary" type="submit" ${state.renameSending ? 'disabled' : ''}>${state.renameSending ? '保存中…' : '保存'}</button>
            </div>
          </form>
        </div>`);
    }
    if (state.deleteTarget) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-delete"></div>
          <div class="modal" role="dialog" aria-modal="true" aria-labelledby="del-title">
            <header class="modal-head">
              <h2 id="del-title">确认删除会话</h2>
              <button class="icon-btn" type="button" data-action="close-delete" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <p style="margin:0 0 10px;font-size:13px;color:var(--tix-text-secondary);line-height:1.6;">
              确定要删除会话「<strong>${escapeHtml(state.deleteTarget.title)}</strong>」吗？该操作将永久移除其对话记录、子代理轨迹与隔离沙盒数据，无法恢复。
            </p>
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-delete">取消</button>
              <button class="btn-danger" type="button" data-action="execute-delete-run" ${state.deleteSending ? 'disabled' : ''}>${state.deleteSending ? '删除中…' : '确认删除'}</button>
            </div>
          </div>
        </div>`);
    }
    if (state.reworkOpen) {
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-rework"></div>
          <form id="rework-form" class="modal" role="dialog" aria-modal="true" aria-labelledby="rw-title">
            <header class="modal-head">
              <h2 id="rw-title">打回重做 · 附加修改指令</h2>
              <button class="icon-btn" type="button" data-action="close-rework" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="rw-note">修改要求 *</label>
              <textarea id="rw-note" rows="3" required placeholder="说明需要补充或修改的具体问题…">${escapeHtml(state.reworkNote)}</textarea>
            </div>
            <div class="modal-actions">
              <button class="btn-ghost" type="button" data-action="close-rework">取消</button>
              <button class="btn-primary" type="submit" ${state.reworkSending ? 'disabled' : ''}>${state.reworkSending ? '提交中…' : '确认打回'}</button>
            </div>
          </form>
        </div>`);
    }
    if (state.artifact.open) {
      const rec = state.artifact.record;
      const isHtml = rec && String(rec.name || '').toLowerCase().endsWith('.html');
      const isMd = rec && String(rec.name || '').toLowerCase().endsWith('.md');
      let body = '<p class="subagent-meta">正在读取产物…</p>';
      if (state.artifact.error) body = `<p class="form-error">${escapeHtml(state.artifact.error)}</p>`;
      else if (rec) {
        if (isHtml && state.artifact.mode === 'preview') {
          body = `<iframe class="artifact-iframe" sandbox="" srcdoc="${escapeHtml(rec.content || '')}"></iframe>`;
        } else if (isMd && state.artifact.mode === 'rendered') {
          body = renderMarkdown(rec.content || '');
        } else {
          body = `<pre class="code-viewer" style="max-height:none;"><code>${escapeHtml(rec.content || '')}</code></pre>`;
        }
      }
      parts.push(`
        <div class="overlay-layer overlay-artifact-layer">
          <div class="overlay-backdrop" data-action="close-artifact"></div>
          <aside class="artifact-drawer" role="dialog" aria-modal="true" aria-labelledby="art-title" tabindex="-1">
            <header class="artifact-head">
              <div><span class="subagent-meta">EVIDENCE ARTIFACT</span><h2 id="art-title">${rec ? escapeHtml(rec.title || rec.name) : '读取产物'}</h2></div>
              <button class="icon-btn" type="button" data-action="close-artifact" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            ${rec ? `<div class="artifact-toolbar">
              <div class="artifact-meta"><code>${escapeHtml(rec.name)}</code><span>${formatBytes(rec.size)}</span></div>
              <div class="artifact-actions">
                ${(isHtml || isMd) ? `<button class="file-chip" type="button" data-action="artifact-mode" data-mode="${state.artifact.mode === 'source' ? (isHtml ? 'preview' : 'rendered') : 'source'}">${state.artifact.mode === 'source' ? '渲染预览' : '查看源码'}</button>` : ''}
                <button class="file-chip" type="button" data-action="copy-artifact">${icon('copy', 12)} 复制</button>
              </div>
            </div>` : ''}
            <div class="artifact-body">${body}</div>
          </aside>
        </div>`);
    }
    if (state.xray.open) {
      const d = state.xray.data;
      const curStep = d?.step || state.xray.step || 1;
      const totSteps = d?.total_steps || state.xray.totalSteps || 1;
      const turnIndex = Number(d?.turn_index) || 1;
      const stepInTurn = Number(d?.step_in_turn ?? d?.turn) || curStep;
      const ctxLimit = d?.context_window_tokens
        ? ` · 窗口 ${formatNumber(d.context_window_tokens)} tok · 阈值 ${formatNumber(d.context_threshold_tokens || 0)} tok`
        : '';
      const prevPct = d?.prev_hit_rate != null ? `${(d.prev_hit_rate * 100).toFixed(1)}%` : null;
      const curPct = d ? `${((d.cache_hit_rate || 0) * 100).toFixed(1)}%` : '--';
      const msgs = d?.messages || [];
      const sysMsgs = d?.system_messages || [];
      const toolsList = d?.tools || [];
      const q = (state.xray.query || '').trim().toLowerCase();
      const filteredMsgs = msgs.filter((m) => {
        if (state.xray.onlyChanged && m.reused) return false;
        if (q && !String(m.content || m.preview || '').toLowerCase().includes(q) && !String(m.role || '').toLowerCase().includes(q)) return false;
        return true;
      });
      const roleMap = { system: '系统', user: '用户', assistant: '助手', tool: '工具' };

      let xrayBody = '<p class="subagent-meta">正在加载上下文快照…</p>';
      if (state.xray.error) {
        xrayBody = `<p class="form-error">${escapeHtml(state.xray.error)}</p>`;
      } else if (d) {
        let tabHtml = '';
        if (state.xray.tab === 'messages') {
          tabHtml = `
            <div class="xray-filter-row">
              <label class="xray-check"><input id="xray-only-changed" type="checkbox" ${state.xray.onlyChanged ? 'checked' : ''} /> <span>仅看本步变化</span></label>
              <input id="xray-search" class="xray-search" type="text" value="${escapeHtml(state.xray.query)}" placeholder="搜索消息关键字…" />
            </div>
            <div style="display:flex;flex-direction:column;gap:7px;">
              ${filteredMsgs.length ? filteredMsgs.map((m) => {
                const isExp = Boolean(state.xray.expanded[m.index]);
                return `
                  <div class="xray-msg-card">
                    <div class="xray-msg-head">
                      <div class="xray-msg-tags">
                        <span class="tix-mono" style="font-size:11px;font-weight:600;">#${m.index} ${escapeHtml(roleMap[m.role] || m.role)}</span>
                        <span class="xray-pill ${m.reused ? '' : 'is-new'}">${m.reused ? '前缀复用' : '本步新增'}</span>
                      </div>
                      <div style="display:flex;align-items:center;gap:8px;">
                        <span class="tix-mono" style="font-size:10.5px;color:var(--tix-text-tertiary);">${formatBytes(m.size_bytes)}</span>
                        <button class="file-chip" type="button" data-action="xray-toggle-msg" data-idx="${m.index}">${isExp ? '收起' : '展开'}</button>
                      </div>
                    </div>
                    ${isExp ? `<pre class="xray-msg-full">${escapeHtml(m.content || '')}</pre>` : `<div class="xray-msg-preview">${escapeHtml(m.preview || '')}</div>`}
                  </div>`;
              }).join('') : '<p class="subagent-meta">当前筛选条件下无消息。</p>'}
            </div>`;
        } else if (state.xray.tab === 'system') {
          tabHtml = sysMsgs.length ? sysMsgs.map((m) => `
            <div class="xray-msg-card">
              <div class="xray-msg-head">
                <span class="tix-mono" style="font-size:11px;font-weight:600;">#${m.index} 系统提示词</span>
                <span class="tix-mono" style="font-size:10.5px;color:var(--tix-text-tertiary);">${formatBytes(m.size_bytes)}</span>
              </div>
              <pre class="xray-msg-full">${escapeHtml(m.content || '')}</pre>
            </div>`).join('') : '<p class="subagent-meta">该历史快照暂无独立系统提示词记录。</p>';
        } else {
          tabHtml = toolsList.length ? toolsList.map((tl, idx) => `
            <div class="xray-msg-card">
              <div class="xray-msg-head">
                <span class="tix-mono" style="font-size:11.5px;font-weight:600;">#${idx + 1} ${escapeHtml(tl.name)}</span>
              </div>
              <div style="font-size:12px;color:var(--tix-text-secondary);">${escapeHtml(tl.description)}</div>
            </div>`).join('') : '<p class="subagent-meta">该步调用未挂载工具声明。</p>';
        }

        xrayBody = `
          <div style="display:flex;flex-direction:column;gap:12px;">
            <div class="xray-banner">
              <div>
                <div class="xray-banner-title"><span class="status-dot dot-${d.attribution?.kind === 'cache_break' ? 'failed' : 'running'}"></span><span>${escapeHtml(d.attribution?.title || '本步缓存归因')}</span></div>
                <p class="xray-banner-detail">${escapeHtml(d.attribution?.detail || '')}</p>
              </div>
              <span class="xray-pill tix-mono">${prevPct ? `${prevPct} → ${curPct}` : curPct}</span>
            </div>

            <div class="xray-diff-grid">
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">系统提示词</span>
                <strong>${d.system_changed ? '已变化' : '未变化'}</strong>
              </div>
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">工具声明</span>
                <strong>${d.tools_changed ? '已变化' : '未变化'}</strong>
              </div>
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">前缀完全复用</span>
                <strong class="tix-mono">${d.prefix_reused_count || 0} / ${msgs.length} 条</strong>
              </div>
              <div class="xray-diff-card">
                <span class="xray-diff-lbl">本步估算增量</span>
                <strong class="tix-mono">${d.delta_messages >= 0 ? `+${d.delta_messages}` : d.delta_messages} 条 · ${d.delta_tokens >= 0 ? `+${formatNumber(d.delta_tokens)}` : formatNumber(d.delta_tokens)} tok</strong>
              </div>
            </div>

            <div class="mode-seg" role="tablist" style="align-self:flex-start;">
              <button class="mode-seg-btn ${state.xray.tab === 'messages' ? 'active' : ''}" type="button" data-action="xray-tab" data-tab="messages">对话消息 (${msgs.length})</button>
              <button class="mode-seg-btn ${state.xray.tab === 'system' ? 'active' : ''}" type="button" data-action="xray-tab" data-tab="system">系统提示词 (${sysMsgs.length})</button>
              <button class="mode-seg-btn ${state.xray.tab === 'tools' ? 'active' : ''}" type="button" data-action="xray-tab" data-tab="tools">工具目录 (${toolsList.length})</button>
            </div>

            ${tabHtml}
          </div>`;
      }

      parts.push(`
        <div class="overlay-layer overlay-artifact-layer">
          <div class="overlay-backdrop" data-action="close-xray"></div>
          <aside class="artifact-drawer xray-drawer" role="dialog" aria-modal="true" aria-labelledby="xray-title" tabindex="-1">
            <header class="artifact-head">
              <div>
                <div style="display:flex;align-items:center;gap:8px;">
                  <h2 id="xray-title" style="margin:0;">模型上下文透视</h2>
                  <span class="xray-pill tix-mono">Turn ${turnIndex} · Step ${stepInTurn} · 快照 #${curStep}</span>
                </div>
                <div class="xray-head-meta">${d ? `${escapeHtml(d.agent_label || d.agent_id)} · ${escapeHtml(d.model)} · 输入 ${formatNumber(d.prompt_tokens)} tok${ctxLimit} · 上限输出 ${formatNumber(d.max_output_tokens)} tok · ${formatBytes(d.total_bytes)}` : '加载中…'}</div>
              </div>
              <div style="display:flex;align-items:center;gap:6px;">
                <button class="file-chip" type="button" data-action="xray-step" data-step="${curStep - 1}" ${curStep <= 1 ? 'disabled' : ''}>上一步</button>
                <button class="file-chip" type="button" data-action="xray-step" data-step="${curStep + 1}" ${curStep >= totSteps ? 'disabled' : ''}>下一步</button>
                <button class="file-chip" type="button" data-action="copy-xray" ${d ? '' : 'disabled'}>${icon('copy', 12)} 复制快照</button>
                <button class="icon-btn" type="button" data-action="close-xray" aria-label="关闭">${icon('x', 16)}</button>
              </div>
            </header>
            <div class="artifact-body">${xrayBody}</div>
          </aside>
        </div>`);
    }
    if (state.wsPicker.open) {
      const bd = state.wsPicker.browseData;
      const roots = bd?.roots || [];
      const recent = bd?.recent || [];
      const dirs = bd?.dirs || [];
      parts.push(`
        <div class="overlay-layer">
          <div class="overlay-backdrop" data-action="close-ws-picker"></div>
          <div class="modal" role="dialog" aria-modal="true" aria-labelledby="ws-picker-title" style="max-width:560px;">
            <header class="modal-head">
              <h2 id="ws-picker-title">绑定 / 切换工作区目录</h2>
              <button class="icon-btn" type="button" data-action="close-ws-picker" aria-label="关闭">${icon('x', 16)}</button>
            </header>
            <div class="field">
              <label for="ws-picker-input">目标工作区路径（若目录不存在将自动创建）</label>
              <div style="display:flex;gap:6px;">
                <input id="ws-picker-input" class="tix-mono" style="flex:1;font-size:12px;" type="text" value="${escapeHtml(state.wsPicker.pathInput)}" placeholder="例如：D:\\测试工作\\ego_lite_test" />
                <button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(state.wsPicker.pathInput)}">定位</button>
              </div>
            </div>
            <div class="ws-chip-row">
              ${roots.map((r) => `<button class="file-chip tix-mono" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(r)}">${escapeHtml(r)}</button>`).join('')}
              ${bd?.home ? `<button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(bd.home)}">用户目录</button>` : ''}
              ${bd?.cwd ? `<button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(bd.cwd)}">当前项目</button>` : ''}
            </div>
            ${recent.length ? `
              <div class="field" style="gap:4px;">
                <label>最近使用</label>
                <div class="ws-chip-row">
                  ${recent.map((p) => `<button class="file-chip tix-mono" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(p)}" title="${escapeHtml(p)}">${escapeHtml(workspaceFolderName(p))}</button>`).join('')}
                </div>
              </div>` : ''}
            <div class="ws-browser-box">
              <div class="ws-browser-head">
                <span class="tix-mono" style="font-size:11px;color:var(--tix-text-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(bd?.path || '请选择磁盘或目录')}</span>
                ${bd?.parent ? `<button class="file-chip" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(bd.parent)}">上一级</button>` : ''}
              </div>
              <div class="ws-browser-list">
                ${state.wsPicker.loading ? '<p class="subagent-meta" style="padding:8px;">正在读取目录…</p>' : (
                  dirs.length
                    ? dirs.map((d) => `<button class="ws-browser-item" type="button" data-action="ws-browse-dir" data-path="${escapeHtml(d.path)}">${icon('folder', 13)}<span>${escapeHtml(d.name)}</span></button>`).join('')
                    : `<p class="subagent-meta" style="padding:8px;">${bd?.path && !bd?.exists ? '该目录尚未创建，确认绑定时将自动新建。' : '当前目录下无子文件夹'}</p>`
                )}
              </div>
            </div>
            ${state.wsPicker.error ? `<p class="form-error">${escapeHtml(state.wsPicker.error)}</p>` : ''}
            <div class="modal-actions" style="justify-content:space-between;">
              <button class="btn-ghost" type="button" data-action="ws-picker-sandbox" ${state.wsPicker.sending ? 'disabled' : ''}>恢复隔离沙盒</button>
              <div style="display:flex;gap:8px;">
                <button class="btn-ghost" type="button" data-action="close-ws-picker">取消</button>
                <button class="btn-primary" type="button" data-action="ws-picker-confirm" ${state.wsPicker.sending ? 'disabled' : ''}>${state.wsPicker.sending ? '保存中…' : '确认绑定'}</button>
              </div>
            </div>
          </div>
        </div>`);
    }
    root.innerHTML = parts.join('');
  }

  function render() {
    const app = document.getElementById('app');
    if (!app) return;
    if (state.authRequired) {
      app.innerHTML = `<div class="boot-screen"><form id="auth-form" class="modal"><h2>访问令牌验证</h2><div class="field"><input id="auth-token-input" type="password" placeholder="输入 MULTIJ_ACCESS_TOKEN" /></div><p class="form-error">${escapeHtml(state.authError || '')}</p><button class="btn-primary" type="submit">登录</button></form></div>`;
      return;
    }
    if (!state.meta) {
      app.innerHTML = `<div class="boot-screen"><p class="boot-title">${escapeHtml(state.metaError || '正在连接 Multi-JAgent…')}</p></div>`;
      return;
    }

    const activeEl = document.activeElement;
    const activeId = activeEl && app.contains(activeEl) ? activeEl.id : null;
    const selStart = activeId && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;
    const selEnd = activeId && typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null;

    const currentRunId = state.currentRun ? state.currentRun.id : null;
    const sameRun = state.lastRenderedRunId === currentRunId;
    const scrollSelectors = ['.canvas-scroll', '.sider-scroll', '.inspector-body', '.ws-file-list', '.code-viewer'];
    const savedScrolls = {};
    if (sameRun) {
      for (const sel of scrollSelectors) {
        const el = app.querySelector(sel);
        if (el) savedScrolls[sel] = el.scrollTop;
      }
    }

    let centerHtml = '';
    if (state.navView === 'home') centerHtml = renderHomeView();
    else if (state.navView === 'agents') centerHtml = renderAgentsView(state, state.currentRun);
    else if (state.navView === 'billing') centerHtml = renderBillingView(state);
    else if (state.navView === 'evals') centerHtml = renderEvalsView(state);
    else if (state.navView === 'memory') centerHtml = renderMemoryView(state);
    else if (state.navView === 'rules') centerHtml = renderRulesView(state);
    else if (state.navView === 'mcp') centerHtml = renderMcpView(state);
    else if (state.navView === 'settings') centerHtml = renderSettingsView(state);
    else if (state.navView === 'users') centerHtml = typeof renderUsersView === 'function' ? renderUsersView(state) : '<div class="tix-card" style="padding:18px;">用户模块未加载</div>';
    else centerHtml = renderChatView(state.currentRun);

    app.innerHTML = `
      <input id="att-file-input" type="file" multiple style="display:none;" />
      <div class="tix-shell">
        ${renderSidebar(state.currentRun)}
        <div class="tix-workspace">
          ${renderTopHeader(state.currentRun)}
          <div class="tix-split">
            <main id="main-content" class="tix-center">${centerHtml}</main>
            ${state.navView === 'chat' ? renderInspector(state.currentRun, state) : ''}
          </div>
        </div>
      </div>`;

    state.lastRenderedRunId = currentRunId;
    if (sameRun) {
      for (const [sel, top] of Object.entries(savedScrolls)) {
        const el = app.querySelector(sel);
        if (el) el.scrollTop = top;
      }
    }
    if (state.scrollChatToBottom) {
      state.scrollChatToBottom = false;
      const cs = app.querySelector('.canvas-scroll');
      if (cs) cs.scrollTop = cs.scrollHeight;
    }

    if (activeId) {
      const restored = document.getElementById(activeId);
      if (restored) {
        restored.focus();
        if (selStart !== null && selEnd !== null && typeof restored.setSelectionRange === 'function') {
          try { restored.setSelectionRange(selStart, selEnd); } catch (e) { /* ignore */ }
        }
      }
    }
  }


  Object.assign(A, { renderOverlays, render });
})();

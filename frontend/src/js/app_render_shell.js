/* Multi-JAgent — Shell, Home & Chat Renderers */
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
  const renderOverlays = (...args) => A.renderOverlays(...args);
  const render = (...args) => A.render(...args);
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

  function renderSidebar(run) {
    const curView = currentRunView();
    return `
      <aside class="tix-sider ${state.siderCollapsed ? 'is-collapsed' : ''}" aria-label="导航与会话">
        <div class="sider-brand">
          <button class="brand-btn" type="button" data-action="set-nav" data-nav="chat" title="Multi-JAgent">
            <span class="brand-mark">${icon('cpu', 15)}</span>
            <span class="brand-label">本地空间</span>
          </button>
          <button class="icon-btn" type="button" data-action="toggle-sider" aria-label="折叠侧栏" title="折叠/展开侧栏">
            ${icon('sidebar', 15)}
          </button>
        </div>

        <div class="sider-new-wrap">
          <button class="sider-new-btn" type="button" data-action="new-chat-home" title="新建对话">
            <span class="sider-new-left">${icon('plus', 15)} <span class="sider-item-text">新建会话</span></span>
          </button>
        </div>

        <div class="sider-scroll">
          <div class="sider-group-label"><span>工作区</span></div>
          <button class="sider-nav-item ${state.navView === 'chat' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="chat" title="对话工作台">
            ${icon('chat', 15)} <span class="sider-item-text">对话</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'agents' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="agents" title="SubAgent 角色模板库（角色模板，不是本次运行的成员）">
            ${icon('users', 15)} <span class="sider-item-text">角色模板</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'billing' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="billing" title="用量统计与费用账单">
            ${icon('receipt', 15)} <span class="sider-item-text">用量账单</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'evals' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="evals" title="确定性工程回归与失败回放（不是模型能力基准）">
            ${icon('activity', 15)} <span class="sider-item-text">工程回归</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'memory' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="memory" title="持久化记忆管理">
            ${icon('bookmark', 15)} <span class="sider-item-text">记忆管理</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'rules' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="rules" title="项目规则文件">
            ${icon('file', 15)} <span class="sider-item-text">项目规则</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'mcp' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="mcp" title="MCP 工具扩展">
            ${icon('box', 15)} <span class="sider-item-text">MCP 扩展</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'settings' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="settings" title="运行设置与安全沙盒">
            ${icon('sliders', 15)} <span class="sider-item-text">运行与安全</span>
          </button>
          <button class="sider-nav-item ${state.navView === 'users' ? 'active' : ''}" type="button" data-action="set-nav" data-nav="users" title="用户与权限管理">
            ${icon('shieldCheck', 15)} <span class="sider-item-text">用户权限</span>
          </button>

          <div class="sider-rule"></div>

          <div class="sider-group-label">
            <span>项目会话 (${state.runs.length})</span>
            <button class="icon-btn" type="button" data-action="open-search" aria-label="搜索会话" title="搜索会话 (${KBD_SEARCH})">${icon('search', 13)}</button>
          </div>
          <div class="sider-sessions">
            ${state.runs.length ? state.runs.map((r) => {
              const sel = run && r.id === run.id && state.navView === 'chat';
              // BUG-UI-SYNC-01：选中行一律用更权威的 currentRun 视图（state.runs 里的
              // 列表 stub 可能滞后于详情接口）；非选中行才用列表数据。
              const rowView = (curView && curView.id === r.id)
                ? curView
                : runView(r, null, null, r.id, r.pending_approvals || 0);
              const dotClass = rowView.dotClass;
              const statusText = rowView.statusLabel;
              return `
                <div class="session-row-wrap">
                  <button class="session-row ${sel ? 'active' : ''}" type="button" data-action="select-run" data-run-id="${escapeHtml(r.id)}">
                    <div class="session-row-top">
                      <span class="status-dot dot-${escapeHtml(dotClass)}"></span>
                      <span class="session-row-title">${escapeHtml(r.title)}</span>
                    </div>
                    <div class="session-row-meta tix-mono">
                      <span>${r.completed_subagents || 0}/${r.subagent_count || 0} 子代理</span>
                      <span>${escapeHtml(statusText)}</span>
                    </div>
                  </button>
                  <div class="session-row-actions">
                    <button class="session-act-btn" type="button" data-action="open-rename-run" data-run-id="${escapeHtml(r.id)}" data-run-title="${escapeHtml(r.title)}" aria-label="重命名会话" title="重命名">${icon('edit', 12)}</button>
                    <button class="session-act-btn session-del-btn" type="button" data-action="confirm-delete-run" data-run-id="${escapeHtml(r.id)}" data-run-title="${escapeHtml(r.title)}" aria-label="删除会话" title="删除会话">${icon('trash', 12)}</button>
                  </div>
                </div>`;
            }).join('') : '<p class="subagent-meta" style="padding:8px 9px;">暂无会话，点击上方新建。</p>'}
          </div>
        </div>

        <div class="sider-footer">
          <div class="sider-footer-left">
            <span class="status-dot dot-${state.runs.some(isActive) ? 'running' : 'completed'}"></span>
            <span class="sider-footer-label">${escapeHtml(state.meta?.provider?.model || 'local')}</span>
          </div>
          <div class="sider-footer-actions">
            <button class="icon-btn" type="button" data-action="toggle-theme" aria-pressed="${state.theme === 'dark' ? 'true' : 'false'}" aria-label="切换深浅主题" title="切换深浅主题">
              ${icon(state.theme === 'dark' ? 'sun' : 'moon', 15)}
              <span class="tix-sr-only">切换主题</span>
            </button>
          </div>
        </div>
      </aside>`;
  }

  /* ============================================================================
     RENDER: TOP UNIFIED HEADER (.tix-header) — AI Team on Top!
     ============================================================================ */
  function renderTopHeader(run) {
    const subs = run?.subagents || [];
    const wsName = workspaceFolderName(run?.workspace_path);
    const toolCount = (run?.events || []).filter((e) => e.type === 'tool_call').length;
    // BUG-UI-SYNC-01：任务计数只认当前 run 的任务账本（view.showTaskCount 已校验归属），
    // 未加载完就省略计数，绝不复用上一个 run 的任务数。
    const view = currentRunView();
    const taskTotal = view.showTaskCount ? view.totalTasks : 0;
    const taskDone = view.showTaskCount ? view.doneTasks : 0;
    const taskBlocked = view.showTaskCount ? view.blockedTasks : 0;

    const teamChips = PERSONAS.map((p) => {
      const matched = subs.filter((s) => p.types.includes(s.agent_type));
      const latest = matched[matched.length - 1] || null;
      let dotCls = '';
      if (latest) {
        if (latest.status === 'running' || latest.status === 'queued') dotCls = 'dot-running';
        else if (latest.status === 'completed') dotCls = 'dot-completed';
        else if (latest.status === 'failed' || latest.status === 'cancelled') dotCls = 'dot-failed';
      }
      const active = state.selectedAgentFilter === p.id;
      return `
        <button class="team-chip ${active ? 'active' : ''}" type="button" data-action="select-agent" data-agent-id="${escapeHtml(p.id)}" title="${escapeHtml(p.name)} · ${escapeHtml(p.role)}">
          <span class="status-dot ${dotCls}"></span>
          <span>${escapeHtml(p.name)}</span>
          ${matched.length ? `<span class="team-chip-count">${matched.length}</span>` : ''}
        </button>`;
    }).join('');

    return `
      <header class="tix-header">
        <div class="header-left">
          <span class="header-ws-chip">${icon('folder', 13)} <span>${escapeHtml(wsName)}</span></span>
          ${taskTotal ? `
            <span class="header-ws-chip" title="任务账本进度：${taskDone}/${taskTotal} 已完成">
              <span class="task-badge is-${taskBlocked ? 'blocked' : 'done'}">${escapeHtml(taskBlocked ? TASK_STATUS_LABEL.blocked : TASK_STATUS_LABEL.done)}</span>
              <span class="tix-mono">${taskDone}/${taskTotal}</span>
            </span>` : ''}
          <span class="header-sep">/</span>
          <h1 class="header-session-title">${run ? escapeHtml(run.title) : 'Multi-JAgent 多智能体协同工作台'}</h1>
        </div>

        <div class="header-team" role="toolbar" aria-label="AI 团队成员">
          ${teamChips}
        </div>

        <div class="header-actions">
          <button class="icon-btn is-bordered" type="button" data-action="open-search" aria-label="搜索会话" title="快速搜索会话 (${KBD_SEARCH})">
            ${icon('search', 14)}
          </button>
          <button class="icon-btn is-bordered" type="button" data-action="toggle-theme" aria-pressed="${state.theme === 'dark' ? 'true' : 'false'}" aria-label="切换夜间/日间模式" title="切换夜间/日间模式">
            ${icon(state.theme === 'dark' ? 'sun' : 'moon', 14)}
            <span class="tix-sr-only">切换主题</span>
          </button>
          ${run ? `
            <a class="icon-btn is-bordered" href="/api/runs/${encodeURIComponent(run.id)}/export" download data-action="approve-export" aria-label="导出交付包" title="导出交付包 (.zip)">
              ${icon('download', 14)}
            </a>` : ''}
          <button class="header-badge-btn ${state.inspectorOpen ? 'active' : ''}" type="button" data-action="toggle-inspector" aria-pressed="${state.inspectorOpen ? 'true' : 'false'}" title="展开/收起执行轨迹">
            ${icon('activity', 14)}
            <span>执行轨迹</span>
            ${toolCount ? `<span class="tix-mono">${toolCount}</span>` : ''}
          </button>
          <button class="header-btn-primary" type="button" data-action="open-directive">
            ${icon('plus', 14)} <span>新建任务</span>
          </button>
        </div>
      </header>`;
  }

  /* ============================================================================
     RENDER: RIGHT SIDE INSPECTOR — 「执行轨迹」
     ============================================================================ */
  /* ============================================================================
     RENDER: CENTER MAIN AREA (Chat / Board / Agents)
     ============================================================================ */
  function renderHomeView() {
    const goals = state.meta?.starter_goals || [];
    const curPerm = PERMISSION_MODES.find((m) => m.id === state.homePermission) || PERMISSION_MODES[1];
    return `
      <div class="canvas-scroll home-canvas">
        <div class="home-stage">
          <div class="home-greeting">
            <h2>你好，今天想推进什么工作？</h2>
            <p>直接输入你的目标（周报、方案、财务核算、客户话术或代码任务），系统会自动调度团队协作交付。</p>
          </div>

          <div class="composer-shell">
            <form id="home-form" class="composer-form">
              <textarea id="home-input" rows="3" placeholder="例如：帮我整理本周业务复盘与下周决策简报…（Enter 立即开始，Shift+Enter 换行）">${escapeHtml(state.homeDraft)}</textarea>
              ${state.homeShowWs ? `
                <div style="display:flex;gap:6px;align-items:center;">
                  <input id="home-ws" class="home-ws-input" style="flex:1;" type="text" value="${escapeHtml(state.homeWorkspace)}" placeholder="可选：输入本地工作区目录路径（留空则自动新建沙盒目录）" />
                  <button class="file-chip" type="button" data-action="open-ws-picker" data-target="home">${icon('folder', 12)} 浏览</button>
                </div>` : ''}
              ${state.homeAttachments.length ? `
                <div class="chip-row">${state.homeAttachments.map((a) => `
                  <span class="file-chip">${escapeHtml(a.name)} (${formatBytes(a.size)}) <button type="button" class="chip-x" data-action="remove-attachment" data-target="home" data-aid="${escapeHtml(a.id)}">×</button></span>`).join('')}</div>` : ''}
              <div class="composer-toolbar">
                <div class="composer-left-tools">
                  <button class="icon-btn is-bordered" type="button" data-action="pick-attachment" data-target="home" aria-label="添加附件" title="上传代码/文档/截图附件">${icon('paperclip', 14)}</button>
                  <div class="perm-switcher">
                    <button class="perm-trigger ${curPerm.id === 'full_access' ? 'is-full' : ''}" type="button" data-action="toggle-perm-menu" aria-haspopup="menu" aria-expanded="${state.permMenuOpen ? 'true' : 'false'}" title="${escapeHtml(curPerm.desc)}">
                      ${icon(curPerm.icon, 13)}
                      <span>${escapeHtml(curPerm.label)}</span>
                      ${icon('chevronUp', 12)}
                    </button>
                    ${state.permMenuOpen ? `
                      <div class="perm-menu" role="menu" aria-label="工作区权限模式">
                        ${PERMISSION_MODES.map((m) => `
                          <button class="perm-option ${m.id === curPerm.id ? 'active' : ''}" type="button" role="menuitemradio" aria-checked="${m.id === curPerm.id ? 'true' : 'false'}" data-action="set-home-perm" data-mode="${m.id}">
                            <span class="perm-option-icon">${icon(m.icon, 15)}</span>
                            <span class="perm-option-body">
                              <strong>${escapeHtml(m.label)}</strong>
                              <span>${escapeHtml(m.desc)}</span>
                            </span>
                            <span class="perm-option-check">${m.id === curPerm.id ? icon('check', 14) : ''}</span>
                          </button>`).join('')}
                      </div>` : ''}
                  </div>
                  <button class="file-chip" type="button" data-action="open-ws-picker" data-target="home" title="点击绑定或切换工作区目录">
                    ${icon('folder', 12)}
                    <span class="tix-mono">${escapeHtml(state.homeWorkspace.trim() ? workspaceFolderName(state.homeWorkspace) : '沙盒目录')}</span>
                  </button>
                  <div class="chip-row" style="gap:3px;margin:0;" title="执行节奏档位">
                    ${PACE_MODES.map((pm) => `<button class="file-chip ${state.homePace === pm.id ? 'active' : ''}" style="${state.homePace === pm.id ? 'background:var(--tix-accent);color:#fff;border-color:var(--tix-accent);' : ''}" type="button" data-action="set-home-pace" data-pace="${pm.id}" title="${escapeHtml(pm.desc)}">${escapeHtml(pm.label)}</button>`).join('')}
                  </div>
                  <button class="file-chip ${state.homePlanMode ? 'active' : ''}" style="${state.homePlanMode ? 'background:#1d4ed8;color:#fff;border-color:#1d4ed8;' : ''}" type="button" data-action="toggle-home-plan" title="开启后先只读调研并输出执行计划，经你批准后再动手">
                    <span>${state.homePlanMode ? '✓ Plan 先行' : 'Plan 先行'}</span>
                  </button>
                </div>
                <div class="composer-right-tools">
                  <span class="model-chip">${escapeHtml(state.meta?.provider?.model || 'local')}</span>
                  <button class="btn-send-circle" type="submit" ${state.homeSending ? 'disabled' : ''} aria-label="开始任务" title="立即开始">${icon('send', 15)}</button>
                </div>
              </div>
            </form>
          </div>

          <div>
            <div class="sider-group-label" style="padding:2px 0 8px;"><span>按岗位一键开局</span></div>
            <div class="template-grid">
              ${goals.map((g, idx) => `
                <button class="template-card" type="button" data-action="use-template" data-idx="${idx}">
                  <span class="template-role">${escapeHtml(g.role || '通用')}</span>
                  <strong>${escapeHtml(g.label)}</strong>
                  <span class="template-desc">${escapeHtml(g.summary || g.brief?.description || '')}</span>
                </button>`).join('')}
            </div>
          </div>
        </div>
      </div>`;
  }

  function renderChatView(run) {
    if (!run) return renderHomeView();

    // BUG-UI-SYNC-01：底部状态栏 / 停止按钮 / 占位符与顶部徽章读同一个视图模型
    const view = currentRunView();
    const active = view.isActive;
    const totalTok = (run.input_tokens || 0) + (run.output_tokens || 0);
    const subs = run.subagents || [];
    const runningSubs = subs.filter((s) => s.status === 'running' || s.status === 'queued');
    const toolEvents = (run.events || []).filter((e) => e.type === 'tool_call');
    const policyEvents = (run.events || []).filter((e) => e.type === 'policy_decision');
    const gateBlockedEvents = (run.events || []).filter((e) => e.type === 'completion_gate_blocked');
    // 审批 comment 回灌：tool_call 摘要里的 approval_comment（后端 _SUMMARY_KEYS 新增字段）
    const commentedTools = toolEvents.filter((e) => {
      const summary = e.data?.result || e.data?.summary || null;
      return Boolean(summary && summary.approval_comment);
    });
    const latestEvent = (run.events || []).filter((e) => e.type !== 'tool_call' && e.type !== 'llm_call').slice(-1)[0];
    const currentPerm = PERMISSION_MODES.find((m) => m.id === (run.permission_mode || 'workspace_write')) || PERMISSION_MODES[1];

    const serverConv = Array.isArray(run.conversation) && run.conversation.length
      ? run.conversation
      : [
          { role: 'user', kind: 'initial', content: run.brief?.description || run.title, ts: run.created_at },
          ...(run.final_response ? [{ role: 'assistant', kind: 'reply', content: run.final_response, ts: run.finished_at }] : []),
        ];
    const serverUserTexts = new Set(serverConv.filter((m) => m.role === 'user').map((m) => m.content));
    const pendingOpts = (state.optimisticMessages[run.id] || []).filter((m) => !serverUserTexts.has(m.content));
    if (state.optimisticMessages[run.id] && pendingOpts.length !== state.optimisticMessages[run.id].length) {
      state.optimisticMessages[run.id] = pendingOpts;
    }
    const conversation = [...serverConv, ...pendingOpts];

    return `
      <div class="canvas-scroll">
        <div class="chat-thread">
          ${conversation.map((turn, idx) => {
            if (turn.role === 'user') {
              return `
                <div class="chat-row chat-row-user">
                  <div class="chat-user-meta tix-mono">${turn.ts ? escapeHtml(shortTime(turn.ts)) : '你'}</div>
                  <div class="chat-msg-user">${escapeHtml(turn.content)}${turn.pending ? '<span class="chat-pending">发送中…</span>' : ''}</div>
                </div>`;
            }
            return `
              <div class="chat-row chat-row-assistant">
                <div class="chat-assistant-head">
                  <span class="chat-assistant-brand">
                    <span class="chat-avatar">${icon('cpu', 12)}</span>
                    <span>Multi-JAgent</span>
                    <span class="subagent-meta">${escapeHtml(run.model)}</span>
                  </span>
                  <div class="chat-assistant-tools">
                    ${subs.length ? `<button class="mini-pill" type="button" data-action="open-inspector-tab" data-tab="members"><span class="status-dot dot-${escapeHtml(view.dotClass)}"></span><span>${subs.length} 个子代理协同</span></button>` : ''}
                    <button class="file-chip" type="button" data-action="copy-msg" data-msg-idx="${idx}">${icon('copy', 12)} 复制</button>
                  </div>
                </div>
                <div class="chat-assistant-body">${renderMarkdown(turn.content)}</div>
              </div>`;
          }).join('')}

          ${active ? `
            <div class="chat-thinking">
              <span class="thinking-dot"></span>
              <div class="chat-thinking-body">
                <strong>${runningSubs.length ? `正在协同 ${runningSubs.map((s) => escapeHtml(s.role)).join(' · ')}` : '主 Agent 正在思考与调度…'}</strong>
                ${latestEvent ? `<span>${escapeHtml(latestEvent.message)}</span>` : ''}
              </div>
            </div>
            <div id="live-stream-slot">${renderLiveStreamHtml()}</div>` : ''}
          ${(toolEvents.length || state.checkpoints.length) ? `
            <details class="inline-trace-card">
              <summary class="inline-trace-sum tix-mono">
                <span>执行过程：${toolEvents.length} 次工具调用 · ${state.checkpoints.length} 处文件变更</span>
                <span class="subagent-meta">点击展开</span>
              </summary>
              <div class="inline-trace-body">
                ${toolEvents.slice(-8).reverse().map((ev) => `
                  <div class="inline-trace-row">
                    <span class="status-dot ${ev.data?.ok !== false ? 'dot-completed' : 'dot-failed'}"></span>
                    <span class="tix-mono">${escapeHtml(ev.data?.tool || 'tool')}</span>
                    <span class="subagent-meta" style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(ev.message)}</span>
                  </div>`).join('')}
                ${state.checkpoints.length ? `
                  <div class="chip-row" style="margin-top:4px;">
                    ${state.checkpoints.slice(-6).map((cp) => `<button class="file-chip tix-mono" type="button" data-action="open-inspector-tab" data-tab="files">${escapeHtml(cp.path)} +${cp.added_lines || 0}/-${cp.removed_lines || 0}</button>`).join('')}
                  </div>` : ''}
              </div>
            </details>` : ''}
          ${run.status === 'awaiting_plan' ? `
            <div class="tix-card" style="padding:14px 16px;border-color:#3b82f6;background:rgba(59,130,246,0.06);display:flex;flex-direction:column;gap:10px;">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                <strong style="font-size:13.5px;">📋 执行计划已就绪，等待你的批准</strong>
                <span class="subagent-meta">当前未做任何修改</span>
              </div>
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                <button class="tix-btn primary" type="button" data-action="approve-plan" ${state.planActionSending ? 'disabled' : ''}>${state.planActionSending ? '正在启动…' : '✅ 批准并开始执行'}</button>
                <input id="plan-revise-input" type="text" value="${escapeHtml(state.planReviseDraft)}" placeholder="如需调整计划，输入修改意见…" style="flex:1;min-width:180px;padding:6px 10px;border-radius:8px;border:1px solid var(--tix-border);background:var(--tix-surface);color:var(--tix-text);font-size:12.5px;" />
                <button class="tix-btn" type="button" data-action="revise-plan" ${state.planActionSending ? 'disabled' : ''}>修改计划</button>
              </div>
            </div>` : ''}
          ${gateBlockedEvents.length ? `<div class="chat-gate-blockers">${gateBlockedEvents.slice(-3).reverse().map((ev) => renderGateBlockedCard(ev)).join('')}</div>` : ''}
          ${(policyEvents.length || commentedTools.length) ? `
            <details class="inline-trace-card">
              <summary class="inline-trace-sum tix-mono">
                <span>策略判定 ${policyEvents.length} 次 · 审批理由 ${commentedTools.length} 条</span>
                <span class="subagent-meta">点击展开</span>
              </summary>
              <div class="inline-trace-body">
                ${policyEvents.slice(-8).reverse().map((ev) => `
                  <div class="policy-hit-row">
                    ${renderPolicyBadge(ev.data?.decision || 'allow')}
                    <code class="tix-mono">${escapeHtml(ev.data?.rule_id || '')}</code>
                    <span class="subagent-meta" style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(ev.message)}</span>
                  </div>`).join('')}
                ${commentedTools.slice(-5).reverse().map((ev) => `
                  <div class="policy-hit-row">
                    <span class="task-evidence">审批理由：${escapeHtml(String((ev.data?.result || ev.data?.summary || {}).approval_comment || ''))}</span>
                  </div>`).join('')}
              </div>
            </details>` : ''}
          ${state.tasks.length ? `<div class="chat-task-dock">${renderTaskLedgerHtml(state.tasks)}</div>` : ''}
          ${run.error ? `<div class="chat-error-banner">${escapeHtml(run.error)}</div>` : ''}
        </div>
      </div>

      ${state.pendingApprovals.length ? `<div class="sticky-approval-dock">${renderApprovalBannerHtml()}</div>` : ''}
      <footer class="composer-dock">
        <div class="composer-shell">
          <div class="composer-ws-bar">
            <button class="composer-ws-btn" type="button" data-action="open-ws-picker" data-target="chat" title="点击切换或绑定本地工作区目录">
              ${icon('folder', 13)}
              <span class="tix-mono">${escapeHtml(workspaceFolderName(run.workspace_path))}</span>
              <span class="ws-kind-pill">${String(run.workspace_path || '').includes('runs') ? '沙盒' : '本地'}</span>
              <span>·</span>
              <span class="status-tag"><span class="status-dot dot-${escapeHtml(view.dotClass)}"></span><span>${escapeHtml(view.statusLabel)}</span></span>
            </button>
            <button class="composer-ws-link" type="button" data-action="open-inspector-tab" data-tab="files">
              <span>代码工作区 (${state.wsFiles.length})</span>
              ${icon('chevronRight', 13)}
            </button>
          </div>
          <form id="followup-form" class="composer-form">
            ${state.followupAttachments.length ? `
              <div class="chip-row">${state.followupAttachments.map((a) => `
                <span class="file-chip">${escapeHtml(a.name)} (${formatBytes(a.size)}) <button type="button" class="chip-x" data-action="remove-attachment" data-target="chat" data-aid="${escapeHtml(a.id)}">×</button></span>`).join('')}</div>` : ''}
            <textarea id="followup-input" rows="2" placeholder="${active ? '任务运行中，可直接发送实时纠偏指令（Enter 发送，下一轮立即生效）…' : '随心输入，继续追问或下达新要求（Enter 发送，Shift+Enter 换行）…'}">${escapeHtml(state.followupDraft)}</textarea>
            <div class="composer-toolbar">
              <div class="composer-left-tools">
                <button class="icon-btn is-bordered" type="button" data-action="open-directive" aria-label="新建任务" title="新建任务">${icon('plus', 14)}</button>
                <button class="icon-btn is-bordered" type="button" data-action="pick-attachment" data-target="chat" aria-label="添加附件" title="上传代码/文档/截图附件">${icon('paperclip', 14)}</button>
                <div class="perm-switcher">
                  <button class="perm-trigger ${currentPerm.id === 'full_access' ? 'is-full' : ''}" type="button" data-action="toggle-perm-menu" aria-haspopup="menu" aria-expanded="${state.permMenuOpen ? 'true' : 'false'}" title="${escapeHtml(currentPerm.desc)}">
                    ${icon(currentPerm.icon, 13)}
                    <span>${escapeHtml(currentPerm.label)}</span>
                    ${icon('chevronUp', 12)}
                  </button>
                  ${state.permMenuOpen ? `
                    <div class="perm-menu" role="menu" aria-label="工作区权限模式">
                      ${PERMISSION_MODES.map((m) => `
                        <button class="perm-option ${m.id === currentPerm.id ? 'active' : ''}" type="button" role="menuitemradio" aria-checked="${m.id === currentPerm.id ? 'true' : 'false'}" data-action="set-perm-mode" data-mode="${m.id}">
                          <span class="perm-option-icon">${icon(m.icon, 15)}</span>
                          <span class="perm-option-body">
                            <strong>${escapeHtml(m.label)}</strong>
                            <span>${escapeHtml(m.desc)}</span>
                          </span>
                          <span class="perm-option-check">${m.id === currentPerm.id ? icon('check', 14) : ''}</span>
                        </button>`).join('')}
                    </div>` : ''}
                </div>
                <div class="chip-row" style="gap:3px;margin:0;" title="执行节奏档位">
                  ${PACE_MODES.map((pm) => `<button class="file-chip ${state.chatPace === pm.id ? 'active' : ''}" style="${state.chatPace === pm.id ? 'background:var(--tix-accent);color:#fff;border-color:var(--tix-accent);' : ''}" type="button" data-action="set-chat-pace" data-pace="${pm.id}" title="${escapeHtml(pm.desc)}">${escapeHtml(pm.label)}</button>`).join('')}
                </div>
                <button class="file-chip ${state.chatPlanMode ? 'active' : ''}" style="${state.chatPlanMode ? 'background:#1d4ed8;color:#fff;border-color:#1d4ed8;' : ''}" type="button" data-action="toggle-chat-plan" title="追问时先出计划并等我批准后再执行">
                  <span>${state.chatPlanMode ? '✓ Plan' : 'Plan'}</span>
                </button>
              </div>
              <div class="composer-right-tools">
                <span class="model-chip">${escapeHtml(run.model)}</span>
                ${active
                  ? `${state.stoppingRunId === run.id
                      ? `<button class="btn-stop-pill" type="button" data-action="freeze-run" disabled>${icon('octagon', 12)} <span>正在停止…</span></button>`
                      : `<button class="btn-stop-pill" type="button" data-action="freeze-run">${icon('octagon', 12)} <span>停止</span></button>`}
                     <button class="btn-send-circle" type="submit" ${state.followupSending ? 'disabled' : ''} aria-label="发送实时纠偏" title="发送实时纠偏 (Enter)">${icon('send', 15)}</button>`
                  : `<button class="btn-send-circle" type="submit" ${state.followupSending ? 'disabled' : ''} aria-label="发送" title="发送 (Enter)">${icon('send', 15)}</button>`}
              </div>
            </div>
          </form>
        </div>
        <div class="composer-telemetry tix-mono">
          <span>会话累计 ${conversation.length} 条对话 · ${subs.length} 个子代理 · ${toolEvents.length} 次工具调用${view.showTaskCount ? ` · 任务 ${view.doneTasks}/${view.totalTasks}` : ''}</span>
          <span>耗时 ${escapeHtml(formatDurationRun(run))} · ${formatNumber(totalTok)} tok</span>
        </div>
      </footer>`;
  }

  /* ============================================================================
     RENDER: MODALS & ARTIFACT DRAWER
     ============================================================================ */

  Object.assign(A, { renderSidebar, renderTopHeader, renderHomeView, renderChatView });
})();

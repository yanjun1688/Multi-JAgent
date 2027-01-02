/* Multi-JAgent — Click Action Delegation */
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

  document.addEventListener('click', async (e) => {
    if (state.permMenuOpen && !e.target.closest('.perm-switcher')) {
      state.permMenuOpen = false;
      render();
    }
    const t = e.target.closest('[data-action]');
    if (!t) return;
    const act = t.dataset.action;

    if (act && act.startsWith('u-')) {
      const handler = window.MJ.usersView && window.MJ.usersView.handleAction;
      if (handler) {
        try {
          await handler(act, t, state, { api, refresh: () => render(), toast: showToast });
        } catch (err) {
          showToast((err && err.message) || '操作失败');
        }
      } else {
        showToast('用户模块未加载');
      }
      return;
    }

    if (act === 'toggle-theme') {
      toggleTheme();
    } else if (act === 'toggle-sider') {
      state.siderCollapsed = !state.siderCollapsed;
      render();
    } else if (act === 'set-nav') {
      const nav = t.dataset.nav || 'chat';
      state.navView = nav;
      if (nav === 'billing') {
        await loadBillingData();
      } else if (nav === 'evals') {
        await loadEvalsData();
      } else if (nav === 'memory' || nav === 'rules' || nav === 'mcp' || nav === 'settings') {
        await loadWorkspaceSection(nav);
      } else if (nav === 'users') {
        if (window.MJ.usersView && window.MJ.usersView.ensureLoaded) {
          await window.MJ.usersView.ensureLoaded(state);
        }
        render();
      } else {
        render();
      }
    } else if (act === 'collect-failed-evals') {
      state.analytics.collectingFailures = true;
      render();
      try {
        const res = await api('/api/evals/collect-failures', { method: 'POST' });
        state.analytics.collectingFailures = false;
        state.analytics.evalCases = Array.isArray(res.cases) ? res.cases : [];
        showToast(`已新收集 ${res.collected || 0} 条失败任务，当前回归集共 ${res.total_cases || state.analytics.evalCases.length} 条`);
        render();
      } catch (err) {
        state.analytics.collectingFailures = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'delete-eval-case') {
      const ecId = t.dataset.ecid;
      try {
        await api(`/api/evals/cases/${encodeURIComponent(ecId)}`, { method: 'DELETE' });
        state.analytics.evalCases = (state.analytics.evalCases || []).filter((c) => c.id !== ecId);
        showToast('已移除回归用例');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'run-eval-suite') {
      state.analytics.runningEval = true;
      render();
      try {
        const rep = await api('/api/evals/run', { method: 'POST', body: JSON.stringify({ suite: 'default' }) });
        state.analytics.runningEval = false;
        state.analytics.evals = [rep, ...(state.analytics.evals || [])];
        showToast(`评测完成：${rep.passed_cases}/${rep.total_cases} 通过 (${(rep.pass_rate * 100).toFixed(1)}%)`);
        await loadEvalsData();
      } catch (err) {
        state.analytics.runningEval = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'toggle-inspector') {
      state.inspectorOpen = !state.inspectorOpen;
      try { localStorage.setItem('tix_inspector', state.inspectorOpen ? '1' : '0'); } catch (e) { /* ignore */ }
      render();
      if (state.inspectorOpen && state.inspectorTab === 'files' && state.currentRun) {
        await ensureInspectorFilesLoaded(state.currentRun.id);
      }
    } else if (act === 'switch-inspector-tab') {
      state.inspectorTab = t.dataset.tab || 'overview';
      render();
      if (state.inspectorTab === 'files' && state.currentRun) {
        await ensureInspectorFilesLoaded(state.currentRun.id);
      }
    } else if (act === 'set-chart-mode') {
      state.chartMode = t.dataset.mode === 'split' ? 'split' : 'fused';
      render();
    } else if (act === 'set-chart-scope') {
      state.chartScope = t.dataset.scope === 'all' ? 'all' : 'main';
      render();
    } else if (act === 'open-inspector-tab') {
      // The inspector is rendered only in the chat workspace; from the role-template page
      // switch back to the conversation first or the requested tab is invisible.
      state.navView = 'chat';
      state.selectedAgentFilter = null;
      state.inspectorOpen = true;
      try { localStorage.setItem('tix_inspector', '1'); } catch (e) { /* ignore */ }
      state.inspectorTab = t.dataset.tab || 'overview';
      render();
      if (state.inspectorTab === 'files' && state.currentRun) {
        await ensureInspectorFilesLoaded(state.currentRun.id);
      }
    } else if (act === 'new-chat-home') {
      state.navView = 'home';
      render();
      setTimeout(() => document.getElementById('home-input')?.focus(), 20);
    } else if (act === 'toggle-home-ws') {
      state.homeShowWs = !state.homeShowWs;
      render();
    } else if (act === 'set-home-perm') {
      state.homePermission = t.dataset.mode || 'workspace_write';
      state.permMenuOpen = false;
      render();
    } else if (act === 'use-template') {
      const g = (state.meta?.starter_goals || [])[Number(t.dataset.idx)];
      if (g?.brief?.description) {
        state.homeDraft = g.brief.description;
        render();
        setTimeout(() => document.getElementById('home-input')?.focus(), 20);
      }
    } else if (act === 'open-rename-run') {
      state.renameTarget = { id: t.dataset.runId };
      state.renameDraft = t.dataset.runTitle || '';
      renderOverlays();
      setTimeout(() => document.getElementById('ren-input')?.focus(), 20);
    } else if (act === 'close-rename') {
      state.renameTarget = null;
      renderOverlays();
    } else if (act === 'refresh-run' && state.currentRun) {
      await selectRun(state.currentRun.id, { silent: true });
      showToast('已刷新执行轨迹');
    } else if (act === 'select-agent') {
      const id = t.dataset.agentId;
      state.selectedAgentFilter = state.selectedAgentFilter === id ? null : id;
      state.navView = 'chat';
      state.inspectorOpen = true;
      try { localStorage.setItem('tix_inspector', '1'); } catch (e) { /* ignore */ }
      state.inspectorTab = 'members';
      render();
    } else if (act === 'clear-agent-filter') {
      state.selectedAgentFilter = null;
      render();
    } else if (act === 'confirm-delete-run') {
      state.deleteTarget = { id: t.dataset.runId, title: t.dataset.runTitle || t.dataset.runId };
      renderOverlays();
    } else if (act === 'close-delete') {
      state.deleteTarget = null;
      renderOverlays();
    } else if (act === 'execute-delete-run' && state.deleteTarget) {
      const targetId = state.deleteTarget.id;
      state.deleteSending = true;
      renderOverlays();
      try {
        await api(`/api/runs/${encodeURIComponent(targetId)}`, { method: 'DELETE' });
        state.runCache.delete(targetId);
        state.deleteSending = false;
        state.deleteTarget = null;
        if (state.streamRunId === targetId) closeStream();
        state.runs = state.runs.filter((r) => r.id !== targetId);
        if (state.currentRun && state.currentRun.id === targetId) {
          state.currentRun = null;
          state.selectedRunId = null;
          state.wsFiles = [];
          state.selectedFilePath = null;
          state.selectedFileContent = null;
        }
        renderOverlays();
        showToast('已删除会话');
        const nextId = state.selectedRunId || (state.runs[0] && state.runs[0].id) || null;
        if (nextId) await selectRun(nextId, { silent: true });
        else render();
      } catch (err) {
        state.deleteSending = false;
        renderOverlays();
        showToast(err.message);
      }
    } else if (act === 'select-run') {
      state.navView = 'chat';
      state.selectedFilePath = null;
      state.selectedFileContent = null;
      await selectRun(t.dataset.runId);
    } else if (act === 'pick-search-run') {
      state.searchOpen = false;
      state.navView = 'chat';
      state.selectedFilePath = null;
      state.selectedFileContent = null;
      renderOverlays();
      await selectRun(t.dataset.runId);
    } else if (act === 'select-ws-file' && state.currentRun) {
      await loadWsFile(state.currentRun.id, t.dataset.path);
    } else if (act === 'jump-file' && state.currentRun) {
      state.inspectorOpen = true;
      state.inspectorTab = 'files';
      await loadWsFile(state.currentRun.id, t.dataset.path);
    } else if (act === 'toggle-perm-menu') {
      state.permMenuOpen = !state.permMenuOpen;
      render();
    } else if (act === 'set-home-pace') {
      state.homePace = t.dataset.pace || 'standard';
      render();
    } else if (act === 'toggle-home-plan') {
      state.homePlanMode = !state.homePlanMode;
      render();
    } else if (act === 'set-chat-pace') {
      state.chatPace = t.dataset.pace || 'standard';
      render();
    } else if (act === 'toggle-chat-plan') {
      state.chatPlanMode = !state.chatPlanMode;
      render();
    } else if (act === 'approve-plan' && state.currentRun) {
      const rid = state.currentRun.id;
      state.planActionSending = true;
      render();
      try {
        await api(`/api/runs/${encodeURIComponent(rid)}/plan/approve`, {
          method: 'POST',
          body: JSON.stringify({ note: state.planReviseDraft.trim() }),
        });
        state.planReviseDraft = '';
        state.planActionSending = false;
        showToast('已批准执行计划，开始正式执行');
        await refreshAll(rid);
      } catch (err) {
        state.planActionSending = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'revise-plan' && state.currentRun) {
      const rid = state.currentRun.id;
      const fb = state.planReviseDraft.trim();
      if (!fb) {
        showToast('请先输入修改计划的意见');
        return;
      }
      state.planActionSending = true;
      render();
      try {
        await api(`/api/runs/${encodeURIComponent(rid)}/plan/revise`, {
          method: 'POST',
          body: JSON.stringify({ feedback: fb }),
        });
        state.planReviseDraft = '';
        state.planActionSending = false;
        showToast('已提交修改意见，正在重新规划');
        await refreshAll(rid);
      } catch (err) {
        state.planActionSending = false;
        showToast(err.message);
        render();
      }
    } else if (act === 'set-perm-mode' && state.currentRun) {
      const mode = t.dataset.mode;
      state.permMenuOpen = false;
      try {
        const updated = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/permission`, {
          method: 'PATCH',
          body: JSON.stringify({ permission_mode: mode }),
        });
        state.currentRun = updated;
        const label = (PERMISSION_MODES.find((m) => m.id === mode) || {}).label || mode;
        showToast(`已切换权限为：${label}`);
        render();
      } catch (err) {
        showToast(err.message);
        render();
      }
    } else if (act === 'select-directive-perm') {
      state.directiveDraft.permission_mode = t.dataset.mode || 'workspace_write';
      renderOverlays();
    } else if (act === 'open-directive') {
      state.directiveOpen = true;
      state.directiveError = null;
      renderOverlays();
    } else if (act === 'close-directive') {
      state.directiveOpen = false;
      renderOverlays();
    } else if (act === 'open-search') {
      state.searchOpen = true;
      state.searchQuery = '';
      renderOverlays();
      setTimeout(() => document.getElementById('search-input')?.focus(), 20);
    } else if (act === 'close-search') {
      state.searchOpen = false;
      renderOverlays();
    } else if (act === 'open-rework') {
      state.reworkOpen = true;
      renderOverlays();
    } else if (act === 'close-rework') {
      state.reworkOpen = false;
      renderOverlays();
    } else if (act === 'freeze-run' && state.currentRun) {
      const targetId = state.currentRun.id;
      try {
        if (isActive(state.currentRun)) {
          state.stoppingRunId = targetId;
          render();
          await api(`/api/runs/${encodeURIComponent(targetId)}/cancel`, { method: 'POST' });
          showToast('已停止当前执行');
        } else {
          await api(`/api/runs/${encodeURIComponent(targetId)}/resume`, { method: 'POST', body: '{}' });
          showToast('已恢复任务执行');
        }
        await refreshAll(targetId);
      } catch (err) {
        showToast(err.message);
      } finally {
        if (state.stoppingRunId === targetId) {
          state.stoppingRunId = null;
          render();
        }
      }
    } else if (act === 'approve-export') {
      showToast('正在打包并下载交付物');
    } else if (act === 'open-artifact') {
      state.artifact = { open: true, loading: true, record: null, error: null, mode: 'source' };
      renderOverlays();
      try {
        const rec = await api(`/api/artifacts/${encodeURIComponent(t.dataset.artifactId)}`);
        const isMd = String(rec.name || '').toLowerCase().endsWith('.md');
        state.artifact = { open: true, loading: false, record: rec, error: null, mode: isMd ? 'rendered' : 'source' };
      } catch (err) {
        state.artifact = { open: true, loading: false, record: null, error: err.message, mode: 'source' };
      }
      renderOverlays();
    } else if (act === 'close-artifact') {
      state.artifact.open = false;
      renderOverlays();
    } else if (act === 'artifact-mode') {
      state.artifact.mode = t.dataset.mode || 'source';
      renderOverlays();
    } else if (act === 'copy-artifact' && state.artifact.record) {
      navigator.clipboard?.writeText(state.artifact.record.content || '');
      showToast('已复制产物内容');
    } else if (act === 'copy-file' && state.selectedFileContent) {
      navigator.clipboard?.writeText(state.selectedFileContent);
      showToast('已复制源码');
    } else if (act === 'open-ws-picker') {
      await openWorkspacePicker(t.dataset.target || 'chat');
    } else if (act === 'close-ws-picker') {
      state.wsPicker.open = false;
      renderOverlays();
    } else if (act === 'ws-browse-dir') {
      await browseWorkspaceDir(t.dataset.path || '');
    } else if (act === 'ws-picker-sandbox') {
      if (state.wsPicker.target === 'home') {
        state.homeWorkspace = '';
        state.wsPicker.open = false;
        renderOverlays();
        render();
      } else if (state.currentRun) {
        state.wsPicker.sending = true;
        renderOverlays();
        try {
          const updated = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/workspace`, {
            method: 'PATCH',
            body: JSON.stringify({ workspace_path: null }),
          });
          state.currentRun = updated;
          state.wsPicker.open = false;
          state.wsPicker.sending = false;
          showToast('已恢复隔离沙盒工作区');
          await selectRun(updated.id, { silent: true });
          renderOverlays();
        } catch (err) {
          state.wsPicker.sending = false;
          state.wsPicker.error = err.message;
          renderOverlays();
        }
      }
    } else if (act === 'ws-picker-confirm') {
      const chosen = (state.wsPicker.pathInput || '').trim();
      if (state.wsPicker.target === 'home') {
        state.homeWorkspace = chosen;
        state.homeShowWs = true;
        state.wsPicker.open = false;
        renderOverlays();
        render();
      } else if (state.wsPicker.target === 'project') {
        if (chosen) {
          state.activeProjectPath = chosen;
          if (!state.projects.some((p) => p.path === chosen)) {
            state.projects = [...state.projects, { path: chosen, name: workspaceFolderName(chosen), is_default: false }];
          }
        }
        state.wsPicker.open = false;
        renderOverlays();
        await loadWorkspaceSection(state.navView);
      } else if (state.currentRun) {
        state.wsPicker.sending = true;
        state.wsPicker.error = null;
        renderOverlays();
        try {
          const updated = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/workspace`, {
            method: 'PATCH',
            body: JSON.stringify({ workspace_path: chosen || null }),
          });
          state.currentRun = updated;
          state.wsPicker.open = false;
          state.wsPicker.sending = false;
          showToast(chosen ? `工作区已绑定至：${chosen}` : '已恢复隔离沙盒工作区');
          await selectRun(updated.id, { silent: true });
          renderOverlays();
        } catch (err) {
          state.wsPicker.sending = false;
          state.wsPicker.error = err.message;
          renderOverlays();
        }
      }
    } else if (act === 'toggle-diff') {
      const cpId = t.dataset.cpId;
      state.expandedDiffs = { ...state.expandedDiffs, [cpId]: !state.expandedDiffs[cpId] };
      render();
    } else if (act === 'rollback-cp' && state.currentRun) {
      const cpId = t.dataset.cpId;
      try {
        const res = await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/checkpoints/${encodeURIComponent(cpId)}/rollback`, {
          method: 'POST',
        });
        showToast(`已回滚至 ${cpId}（恢复 ${res.restored_files?.length || 0} 个，删除 ${res.deleted_files?.length || 0} 个）`);
        await selectRun(state.currentRun.id, { silent: true });
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'resolve-approval' && state.currentRun) {
      const aid = t.dataset.aid;
      const decision = t.dataset.decision;
      try {
        // 选择器中的 approval_id 先过滤非法字符，避免属性选择器注入
        const safeAid = String(aid || '').replace(/[^a-zA-Z0-9_-]/g, '');
        const box = safeAid ? document.querySelector(`[data-comment-for="${safeAid}"]`) : null;
        const comment = box ? String(box.value || '').slice(0, 500) : '';
        await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/approvals/${encodeURIComponent(aid)}`, {
          method: 'POST',
          body: JSON.stringify({ decision, comment }),
        });
        state.pendingApprovals = state.pendingApprovals.filter((a) => a.approval_id !== aid);
        showToast(decision === 'deny' ? '已拒绝该操作' : '已批准继续执行');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'delete-memory') {
      const mid = t.dataset.mid;
      try {
        await api(`/api/memories/${encodeURIComponent(mid)}`, { method: 'DELETE' });
        state.extModal.memories = state.extModal.memories.filter((m) => m.id !== mid);
        showToast('已删除记忆');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'mem-filter') {
      state.memFilter = t.dataset.filter || 'all';
      render();
    } else if (act === 'mcp-cancel-edit') {
      state.mcpForm = {
        ...state.mcpForm,
        editing: false,
        name: '',
        url: '',
        auth_token: '',
        headersJson: '',
        command: '',
        args: '',
        envJson: '',
        testResult: null,
      };
      render();
    } else if (act === 'mcp-edit') {
      const s = (state.extModal.mcpServers || []).find((x) => x.name === t.dataset.name && x.scope === t.dataset.scope);
      if (s) {
        state.mcpForm = {
          editing: true,
          name: s.name,
          scope: s.scope,
          transport: s.transport,
          url: s.url || '',
          auth_type: s.auth_type || 'none',
          auth_header_name: s.auth_header_name || 'X-API-Key',
          auth_token: '',
          headersJson: '',
          command: s.command || '',
          args: (s.args || []).join(' '),
          envJson: '',
          saving: false,
          testing: false,
          testResult: null,
        };
        render();
      }
    } else if (act === 'mcp-test-form') {
      const f = state.mcpForm;
      let parsedHeaders = null;
      let parsedEnv = null;
      try {
        if (f.auth_type === 'custom' && f.headersJson.trim()) parsedHeaders = JSON.parse(f.headersJson);
        if (f.transport === 'stdio' && f.envJson.trim()) parsedEnv = JSON.parse(f.envJson);
      } catch (err) {
        state.mcpForm.testResult = { ok: false, latency_ms: 0, tool_count: 0, tools: [], error: `JSON 格式错误: ${err.message}` };
        render();
        return;
      }
      state.mcpForm.testing = true;
      state.mcpForm.testResult = null;
      render();
      try {
        const res = await api('/api/mcp/test', {
          method: 'POST',
          body: JSON.stringify({
            name: f.name.trim() || 'mcp-probe',
            scope: f.scope,
            workspace_path: f.scope === 'project' ? resolveActiveProjectPath(state) : null,
            transport: f.transport,
            url: f.url.trim() || null,
            auth_type: f.auth_type,
            auth_header_name: f.auth_header_name.trim() || 'X-API-Key',
            auth_token: f.auth_token || null,
            headers: parsedHeaders,
            command: f.command.trim() || null,
            args: f.args.trim() || null,
            env: parsedEnv,
          }),
        });
        state.mcpForm.testing = false;
        state.mcpForm.testResult = res;
        render();
      } catch (err) {
        state.mcpForm.testing = false;
        state.mcpForm.testResult = { ok: false, latency_ms: 0, tool_count: 0, tools: [], error: err.message };
        render();
      }
    } else if (act === 'mcp-test-saved') {
      const name = t.dataset.name;
      const scope = t.dataset.scope || 'global';
      const scopePath = t.dataset.path || '';
      const key = `${scope}:${name}`;
      showToast(`正在测试 MCP「${name}」…`);
      try {
        const res = await api('/api/mcp/test', {
          method: 'POST',
          body: JSON.stringify({ name, scope, workspace_path: scope === 'project' ? scopePath : null }),
        });
        state.mcpSavedTests = { ...state.mcpSavedTests, [key]: res };
        showToast(res.ok ? `MCP「${name}」连通 (${res.tool_count} 工具)` : `MCP「${name}」连接失败`);
        render();
      } catch (err) {
        state.mcpSavedTests = { ...state.mcpSavedTests, [key]: { ok: false, connected: false, error: err.message, tools: [], tool_count: 0 } };
        render();
      }
    } else if (act === 'mcp-probe-all') {
      state.extModal.loading = true;
      render();
      const projPath = resolveActiveProjectPath(state);
      const rows = await api(`/api/mcp/servers?probe=true${projPath ? `&workspace_path=${encodeURIComponent(projPath)}` : ''}`).catch(() => state.extModal.mcpServers);
      state.extModal.mcpServers = rows;
      state.extModal.loading = false;
      showToast('已完成全部 MCP 服务探测');
      render();
    } else if (act === 'mcp-delete') {
      const name = t.dataset.name;
      const scope = t.dataset.scope || 'global';
      const scopePath = t.dataset.path || '';
      try {
        await api(`/api/mcp/servers/${encodeURIComponent(name)}?scope=${encodeURIComponent(scope)}${scope === 'project' ? `&workspace_path=${encodeURIComponent(scopePath)}` : ''}`, { method: 'DELETE' });
        state.extModal.mcpServers = state.extModal.mcpServers.filter((s) => !(s.name === name && s.scope === scope));
        showToast(`已删除 MCP 服务「${name}」`);
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (act === 'toggle-git-diff') {
      state.gitDiffOpen = !state.gitDiffOpen;
      render();
    } else if (act === 'pick-attachment') {
      state.pendingAttachTarget = t.dataset.target || 'chat';
      document.getElementById('att-file-input')?.click();
    } else if (act === 'remove-attachment') {
      const aid = t.dataset.aid;
      if (t.dataset.target === 'home') {
        state.homeAttachments = state.homeAttachments.filter((a) => a.id !== aid);
      } else {
        state.followupAttachments = state.followupAttachments.filter((a) => a.id !== aid);
        if (state.currentRun) state.followupAttachmentsByRun[state.currentRun.id] = state.followupAttachments;
      }
      render();
    } else if (act === 'open-xray') {
      await openContextXray(Number(t.dataset.step) || null);
    } else if (act === 'close-xray') {
      state.xray.open = false;
      renderOverlays();
    } else if (act === 'xray-step') {
      const s = Number(t.dataset.step);
      if (s >= 1) await openContextXray(s);
    } else if (act === 'xray-tab') {
      state.xray.tab = t.dataset.tab || 'messages';
      renderOverlays();
    } else if (act === 'xray-toggle-msg') {
      const idx = t.dataset.idx;
      state.xray.expanded = { ...state.xray.expanded, [idx]: !state.xray.expanded[idx] };
      renderOverlays();
    } else if (act === 'copy-xray' && state.xray.data) {
      navigator.clipboard?.writeText(JSON.stringify(state.xray.data, null, 2));
      showToast('已复制上下文快照');
    } else if (act === 'copy-msg' && state.currentRun) {
      const idx = Number(t.dataset.msgIdx);
      const conv = state.currentRun.conversation || [];
      const item = conv[idx];
      if (item?.content) {
        navigator.clipboard?.writeText(item.content);
        showToast('已复制回复内容');
      }
    }
  });

})();

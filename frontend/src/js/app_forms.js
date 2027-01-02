/* Multi-JAgent — Input, Change, Paste, Keydown & Submit Handlers */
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

  document.addEventListener('change', async (e) => {
    const cid = e.target && e.target.id;
    if (cid === 'project-bar-select') {
      state.activeProjectPath = e.target.value;
      await loadWorkspaceSection(state.navView);
      return;
    }
    if (cid === 'mcp-scope') { state.mcpForm.scope = e.target.value; return; }
    if (cid === 'mcp-transport') { state.mcpForm.transport = e.target.value; render(); return; }
    if (cid === 'mcp-auth-type') { state.mcpForm.auth_type = e.target.value; render(); return; }
    if (cid === 'att-file-input') {
      const files = Array.from(e.target.files || []);
      e.target.value = '';
      const target = (state.navView === 'home' || state.pendingAttachTarget === 'home') ? 'home' : 'chat';
      const uploadRunId = state.currentRun ? state.currentRun.id : null;
      for (const f of files.slice(0, 4)) {
        try {
          const b64 = await new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ''));
            reader.onerror = () => reject(new Error('文件读取失败'));
            reader.readAsDataURL(f);
          });
          const uploaded = await api('/api/attachments', {
            method: 'POST',
            body: JSON.stringify({ filename: f.name, content_base64: b64, mime_type: f.type || '' }),
          });
          if (target === 'home') state.homeAttachments = [...state.homeAttachments, uploaded];
          else if (uploadRunId && state.currentRun && state.currentRun.id === uploadRunId) {
            state.followupAttachments = [...state.followupAttachments, uploaded];
            state.followupAttachmentsByRun[uploadRunId] = state.followupAttachments;
          } else if (uploadRunId) {
            // 上传返回时用户已切到别的会话：附件只回填到原来的会话。
            state.followupAttachmentsByRun[uploadRunId] = [...(state.followupAttachmentsByRun[uploadRunId] || []), uploaded];
          }
        } catch (err) {
          showToast(err.message);
        }
      }
      state.pendingAttachTarget = 'chat';
      render();
    }
  });

  document.addEventListener('paste', async (e) => {
    const tid = e.target && e.target.id;
    if (tid !== 'home-input' && tid !== 'followup-input') return;
    const items = Array.from(e.clipboardData?.items || []);
    const imgItem = items.find((it) => it.type && it.type.startsWith('image/'));
    if (!imgItem) return;
    e.preventDefault();
    const file = imgItem.getAsFile();
    if (!file) return;
    const pasteRunId = state.currentRun ? state.currentRun.id : null;
    try {
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ''));
        reader.onerror = () => reject(new Error('图片读取失败'));
        reader.readAsDataURL(file);
      });
      const uploaded = await api('/api/attachments', {
        method: 'POST',
        body: JSON.stringify({
          filename: file.name || `paste-${Date.now()}.png`,
          content_base64: b64,
          mime_type: file.type || 'image/png',
        }),
      });
      if (tid === 'home-input') state.homeAttachments = [...state.homeAttachments, uploaded];
      else if (pasteRunId && state.currentRun && state.currentRun.id === pasteRunId) {
        state.followupAttachments = [...state.followupAttachments, uploaded];
        state.followupAttachmentsByRun[pasteRunId] = state.followupAttachments;
      } else if (pasteRunId) {
        state.followupAttachmentsByRun[pasteRunId] = [...(state.followupAttachmentsByRun[pasteRunId] || []), uploaded];
      }
      showToast('已粘贴图片附件');
      render();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      state.searchOpen = !state.searchOpen;
      state.searchQuery = '';
      renderOverlays();
      if (state.searchOpen) setTimeout(() => document.getElementById('search-input')?.focus(), 20);
      return;
    }
    if (e.key === 'Escape') {
      if (state.searchOpen) { state.searchOpen = false; renderOverlays(); }
      if (state.directiveOpen) { state.directiveOpen = false; renderOverlays(); }
      if (state.deleteTarget) { state.deleteTarget = null; renderOverlays(); }
      if (state.renameTarget) { state.renameTarget = null; renderOverlays(); }
      if (state.reworkOpen) { state.reworkOpen = false; renderOverlays(); }
      if (state.artifact.open) { state.artifact.open = false; renderOverlays(); }
      if (state.xray.open) { state.xray.open = false; renderOverlays(); }
      if (state.wsPicker.open) { state.wsPicker.open = false; renderOverlays(); }
      if (state.permMenuOpen) { state.permMenuOpen = false; render(); }
      return;
    }
    if (e.target && (e.target.id === 'followup-input' || e.target.id === 'home-input') && e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      const form = document.getElementById(e.target.id === 'home-input' ? 'home-form' : 'followup-form');
      if (form) form.requestSubmit();
    }
  });

  document.addEventListener('input', (e) => {
    const id = e.target.id;
    if (id === 'followup-input') state.followupDraft = e.target.value;
    else if (id === 'home-input') state.homeDraft = e.target.value;
    else if (id === 'plan-revise-input') state.planReviseDraft = e.target.value;
    else if (id === 'home-ws') state.homeWorkspace = e.target.value;
    else if (id === 'ws-picker-input') state.wsPicker.pathInput = e.target.value;
    else if (id === 'mem-content-inp') state.extModal.memDraft = e.target.value;
    else if (id === 'mem-cat-inp') state.extModal.memCat = e.target.value;
    else if (id === 'mem-scope-sel') state.extModal.memScope = e.target.value;
    else if (id === 'rules-content-inp') state.rulesDraft = e.target.value;
    else if (id === 'mcp-name') state.mcpForm.name = e.target.value;
    else if (id === 'mcp-url') state.mcpForm.url = e.target.value;
    else if (id === 'mcp-auth-header') state.mcpForm.auth_header_name = e.target.value;
    else if (id === 'mcp-auth-token') state.mcpForm.auth_token = e.target.value;
    else if (id === 'mcp-headers-json') state.mcpForm.headersJson = e.target.value;
    else if (id === 'mcp-cmd') state.mcpForm.command = e.target.value;
    else if (id === 'mcp-args') state.mcpForm.args = e.target.value;
    else if (id === 'mcp-env-json') state.mcpForm.envJson = e.target.value;
    else if (id === 'ren-input') state.renameDraft = e.target.value;
    else if (id === 'xray-only-changed') {
      state.xray.onlyChanged = Boolean(e.target.checked);
      renderOverlays();
    } else if (id === 'xray-search') {
      state.xray.query = e.target.value;
      renderOverlays();
      const inp = document.getElementById('xray-search');
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }
    else if (id === 'dir-name') state.directiveDraft.title = e.target.value;
    else if (id === 'dir-desc') state.directiveDraft.description = e.target.value;
    else if (id === 'dir-ws') state.directiveDraft.workspace_path = e.target.value;
    else if (id === 'rw-note') state.reworkNote = e.target.value;
    else if (id === 'search-input') {
      state.searchQuery = e.target.value;
      renderOverlays();
      const inp = document.getElementById('search-input');
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }
  });

  document.addEventListener('submit', async (e) => {
    if (e.target.id === 'auth-form') {
      e.preventDefault();
      const token = document.getElementById('auth-token-input')?.value || '';
      try {
        await api('/api/auth/login', { method: 'POST', body: JSON.stringify({ token }) });
        state.authRequired = false;
        boot();
      } catch (err) {
        state.authError = err.message;
        render();
      }
    } else if (e.target.id === 'home-form') {
      e.preventDefault();
      const goal = state.homeDraft.trim();
      if (!goal) {
        showToast('请先输入你想完成的任务目标');
        return;
      }
      state.homeSending = true;
      render();
      try {
        const created = await api('/api/runs', {
          method: 'POST',
          body: JSON.stringify({
            goal,
            workspace_path: state.homeWorkspace.trim() || null,
            permission_mode: state.homePermission || 'workspace_write',
            pace_mode: state.homePace || 'standard',
            plan_mode: Boolean(state.homePlanMode),
            attachment_ids: state.homeAttachments.map((a) => a.id),
          }),
        });
        state.homeSending = false;
        state.homeDraft = '';
        state.homeAttachments = [];
        state.navView = 'chat';
        showToast(`已创建会话：${created.title}`);
        await refreshAll(created.id);
      } catch (err) {
        state.homeSending = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'rename-form' && state.renameTarget) {
      e.preventDefault();
      const title = state.renameDraft.trim();
      if (!title) return;
      state.renameSending = true;
      renderOverlays();
      try {
        const updated = await api(`/api/runs/${encodeURIComponent(state.renameTarget.id)}`, {
          method: 'PATCH',
          body: JSON.stringify({ title }),
        });
        state.renameSending = false;
        state.renameTarget = null;
        if (state.currentRun && state.currentRun.id === updated.id) state.currentRun.title = updated.title;
        state.runs = state.runs.map((r) => (r.id === updated.id ? { ...r, title: updated.title } : r));
        renderOverlays();
        render();
        showToast('已重命名会话');
      } catch (err) {
        state.renameSending = false;
        renderOverlays();
        showToast(err.message);
      }
    } else if (e.target.id === 'directive-form') {
      e.preventDefault();
      const title = state.directiveDraft.title.trim();
      const description = state.directiveDraft.description.trim();
      if (title.length < 2 || description.length < 10) {
        state.directiveError = '标题至少 2 字，任务目标至少 10 字。';
        renderOverlays();
        return;
      }
      state.directiveSending = true;
      renderOverlays();
      try {
        const created = await api('/api/runs', {
          method: 'POST',
          body: JSON.stringify({
            brief: { title, description },
            workspace_path: state.directiveDraft.workspace_path.trim() || null,
            permission_mode: state.directiveDraft.permission_mode || 'workspace_write',
          }),
        });
        state.directiveSending = false;
        state.directiveOpen = false;
        state.navView = 'chat';
        state.directiveDraft = { title: '', description: '', workspace_path: '', permission_mode: 'workspace_write' };
        renderOverlays();
        showToast(`已启动任务：${created.title}`);
        await refreshAll(created.id);
      } catch (err) {
        state.directiveSending = false;
        state.directiveError = err.message;
        renderOverlays();
      }
    } else if (e.target.id === 'followup-form' && state.currentRun) {
      e.preventDefault();
      const msg = state.followupDraft.trim();
      if (!msg) return;
      const runId = state.currentRun.id;
      const pendingAttachments = state.followupAttachments;
      const opt = { role: 'user', kind: 'followup', content: msg, pending: true, ts: new Date().toISOString() };
      state.optimisticMessages[runId] = [...(state.optimisticMessages[runId] || []), opt];
      const attIds = pendingAttachments.map((a) => a.id);
      state.followupDraft = '';
      state.followupAttachments = [];
      state.followupDrafts[runId] = '';
      state.followupAttachmentsByRun[runId] = [];
      state.followupSending = true;
      state.navView = 'chat';
      state.scrollChatToBottom = true;
      render();
      try {
        const runningNow = isActive(state.currentRun);
        if (runningNow) {
          await api(`/api/runs/${encodeURIComponent(runId)}/steer`, {
            method: 'POST',
            body: JSON.stringify({ message: msg }),
          });
        } else {
          await api(`/api/runs/${encodeURIComponent(runId)}/followup`, {
            method: 'POST',
            body: JSON.stringify({
              message: msg,
              pace_mode: state.chatPace || 'standard',
              plan_mode: Boolean(state.chatPlanMode),
              attachment_ids: attIds,
            }),
          });
        }
        if (state.selectedRunId === runId) {
          state.followupSending = false;
          showToast(runningNow ? '已发送实时纠偏，下一轮立即生效' : '已发送给 Multi-JAgent');
          await refreshAll(runId);
        } else {
          // 用户在请求期间切走了：只更新侧栏，不要把他拉回旧会话。
          api('/api/runs?limit=60').then((runs) => {
            if (Array.isArray(runs)) { state.runs = runs; render(); }
          }).catch(() => {});
        }
      } catch (err) {
        state.optimisticMessages[runId] = (state.optimisticMessages[runId] || []).filter((x) => x !== opt);
        state.followupDrafts[runId] = msg;
        state.followupAttachmentsByRun[runId] = pendingAttachments;
        if (state.selectedRunId === runId) {
          state.followupDraft = msg;
          state.followupAttachments = pendingAttachments;
          state.followupSending = false;
          render();
        }
        showToast(err.message);
      }
    } else if (e.target.id === 'runtime-settings-form') {
      e.preventDefault();
      state.extModal.settingsSaving = true;
      render();
      const notifyChecked = Boolean(document.getElementById('set-notify')?.checked);
      state.desktopNotify = notifyChecked;
      try { localStorage.setItem('tix_desktop_notify', notifyChecked ? '1' : '0'); } catch (err) { /* ignore */ }
      if (notifyChecked && typeof Notification !== 'undefined' && Notification.permission === 'default') {
        Notification.requestPermission().catch(() => {});
      }
      try {
        const updatedProv = await api('/api/settings/runtime', {
          method: 'PATCH',
          body: JSON.stringify({
            planner_model: document.getElementById('set-planner')?.value || '',
            fast_model: document.getElementById('set-fast')?.value || '',
            max_cost_usd: Number(document.getElementById('set-cost')?.value || 0),
            sandbox_mode: document.getElementById('set-sandbox')?.value || 'process',
            require_approval: Boolean(document.getElementById('set-approval')?.checked),
            allow_shell: Boolean(document.getElementById('set-shell')?.checked),
          }),
        });
        if (state.meta) state.meta.provider = updatedProv;
        state.extModal.settingsSaving = false;
        showToast('运行设置已实时生效');
        render();
      } catch (err) {
        state.extModal.settingsSaving = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'project-rules-form') {
      e.preventDefault();
      state.rulesSaving = true;
      render();
      try {
        const saved = await api('/api/projects/rules', {
          method: 'PUT',
          body: JSON.stringify({
            workspace_path: resolveActiveProjectPath(state),
            filename: 'AGENTS.md',
            content: state.rulesDraft || '',
          }),
        });
        state.extModal.rules = saved;
        state.rulesDraft = saved.primary_content || '';
        state.rulesSaving = false;
        showToast('已保存项目规则 AGENTS.md');
        render();
      } catch (err) {
        state.rulesSaving = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'mcp-save-form') {
      e.preventDefault();
      const f = state.mcpForm;
      if (!f.name.trim()) {
        showToast('请填写 MCP 服务名称');
        return;
      }
      let parsedHeaders = null;
      let parsedEnv = null;
      try {
        if (f.auth_type === 'custom' && f.headersJson.trim()) parsedHeaders = JSON.parse(f.headersJson);
        if (f.transport === 'stdio' && f.envJson.trim()) parsedEnv = JSON.parse(f.envJson);
      } catch (err) {
        showToast(`JSON 格式错误: ${err.message}`);
        return;
      }
      state.mcpForm.saving = true;
      render();
      try {
        await api('/api/mcp/servers', {
          method: 'POST',
          body: JSON.stringify({
            name: f.name.trim(),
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
        state.mcpForm = {
          ...state.mcpForm,
          editing: false,
          saving: false,
          name: '',
          url: '',
          auth_token: '',
          headersJson: '',
          command: '',
          args: '',
          envJson: '',
          testResult: null,
        };
        showToast('已保存 MCP 服务配置');
        await loadWorkspaceSection('mcp');
      } catch (err) {
        state.mcpForm.saving = false;
        showToast(err.message);
        render();
      }
    } else if (e.target.id === 'mem-add-form') {
      e.preventDefault();
      const content = (state.extModal.memDraft || '').trim();
      if (!content) return;
      try {
        const rec = await api('/api/memories', {
          method: 'POST',
          body: JSON.stringify({
            scope: state.extModal.memScope || 'global',
            category: state.extModal.memCat || 'preference',
            content,
          }),
        });
        state.extModal.memories = [rec, ...state.extModal.memories];
        state.extModal.memDraft = '';
        showToast('已保存持久化记忆');
        render();
      } catch (err) {
        showToast(err.message);
      }
    } else if (e.target.id === 'rework-form' && state.currentRun) {
      e.preventDefault();
      const note = state.reworkNote.trim();
      if (!note) return;
      state.reworkSending = true;
      renderOverlays();
      try {
        await api(`/api/runs/${encodeURIComponent(state.currentRun.id)}/followup`, {
          method: 'POST',
          body: JSON.stringify({ message: `【打回重做要求】${note}` }),
        });
        state.reworkSending = false;
        state.reworkOpen = false;
        state.reworkNote = '';
        renderOverlays();
        showToast('已打回 SubAgent 团队重做');
        await refreshAll(state.currentRun.id);
      } catch (err) {
        state.reworkSending = false;
        showToast(err.message);
        renderOverlays();
      }
    }
  });

})();

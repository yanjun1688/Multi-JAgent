/* Multi-JAgent — Memory, Project Rules, and MCP Extension Views */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const { icon, escapeHtml, workspaceFolderName } = window.MJ.constants;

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

  window.MJ.views = Object.assign(window.MJ.views || {}, {
    resolveActiveProjectPath,
    renderProjectBar,
    renderMemoryView,
    renderRulesView,
    renderMcpView,
  });
})();

/* Multi-JAgent — Runtime Settings & SubAgent Role Catalog Views */
(() => {
  'use strict';
  window.MJ = window.MJ || {};
  const { escapeHtml } = window.MJ.constants;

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

  window.MJ.views = Object.assign(window.MJ.views || {}, {
    renderSettingsView,
    renderAgentsView,
  });
})();

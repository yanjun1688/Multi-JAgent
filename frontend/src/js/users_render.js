/* Multi-JAgent — User & RBAC View Renderers */
(() => {
  'use strict';

  const U = (window.MJ && window.MJ._usersInternal) || {};
  const {
    ROLES,
    ROLE_LABEL,
    MODE_LABEL,
    PERM_LABEL,
    store,
    uiMeta,
    icon,
    escapeHtml,
    fmtTime,
    roleLabel,
    statusLabel,
    roleBadgeClass,
    statusBadgeClass,
    isUserLocked,
  } = U;

  function identityLine(me) {
    if (me) {
      const uname = me.username || '未知用户';
      const dept = me.department || '未分配部门';
      return uname + ' · ' + roleLabel(me.role) + ' · ' + dept;
    }
    const mode = store.mode || '';
    if (mode === 'open') return '本地开放模式';
    if (mode === 'shared_token') return '共享令牌模式（root）';
    if (store.error === '未登录或会话已过期') return '未登录';
    return '未登录';
  }

  function renderStatusBlocks() {
    const out = [];
    if (store.error) {
      out.push(
        '<div class="tix-card" style="padding:12px 14px;margin-bottom:12px;border-color:#e5484d;">'
        + '<strong style="color:#e5484d;">' + icon('shieldCheck', 13) + ' 操作未成功</strong>'
        + '<p class="subagent-meta" style="margin:6px 0 0;">' + escapeHtml(store.error) + '</p>'
        + '</div>'
      );
    } else if (store.notice) {
      out.push(
        '<div class="tix-card" style="padding:12px 14px;margin-bottom:12px;">'
        + '<strong>' + icon('check', 13) + ' ' + escapeHtml(store.notice) + '</strong>'
        + '</div>'
      );
    }
    if (store.loading) {
      out.push(
        '<div class="tix-card" style="padding:12px 14px;margin-bottom:12px;">'
        + '<p class="subagent-meta" style="margin:0;">正在加载用户与权限数据…</p>'
        + '</div>'
      );
    }
    if (store.adminAllowed === false && !store.error) {
      out.push(
        '<div class="tix-card" style="padding:12px 14px;margin-bottom:12px;">'
        + '<p class="subagent-meta" style="margin:0;">当前账号没有管理员权限，仅显示个人中心。</p>'
        + '</div>'
      );
    }
    return out.join('');
  }

  function renderApiKeyOnceBlock() {
    if (!store.apiKeyOnce) return '';
    return ''
      + '<div class="users-secret" style="margin-bottom:12px;">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">'
      + '<strong class="users-secret-title">' + icon('shieldCheck', 14) + ' ' + escapeHtml(uiMeta.apiKeyLabel) + '（仅显示一次）</strong>'
      + '<span class="file-chip">' + icon('activity', 12) + ' 请立即保存</span>'
      + '</div>'
      + '<p class="users-secret-hint" style="margin:0;">此明文 API Key 不会再次展示，关闭或刷新后无法找回；请立即复制并妥善保管。</p>'
      + '<div class="tix-mono users-secret-value">'
      + escapeHtml(store.apiKeyOnce) + '</div>'
      + '<div class="users-secret-actions">'
      + '<button class="btn-primary" type="button" data-action="u-copy-apikey">' + icon('copy', 13) + ' 复制 Key</button>'
      + '<button class="btn-ghost" type="button" data-action="u-dismiss-apikey">' + icon('x', 13) + ' 我已保存，关闭</button>'
      + '</div>'
      + '</div>';
  }

  function renderSelfCard(me) {
    const displayName = me ? (me.display_name || '') : '';
    const email = me ? (me.email || '') : '';
    const department = me ? (me.department || '') : '';
    const keyPrefix = me ? (me.api_key_prefix || '') : '';
    const keyRotated = me ? (me.api_key_rotated_at || '') : '';
    const lastLogin = me ? (me.last_login_at || '') : '';
    const permList = store.permissions || [];
    const sessions = store.sessions || [];

    const permChips = permList.length
      ? permList.map((p) => '<span class="file-chip" title="' + escapeHtml(PERM_LABEL[p] || p) + '">'
        + escapeHtml(p) + '</span>').join(' ')
      : '<span class="subagent-meta">暂无权限信息</span>';

    const sessionRows = sessions.length
      ? sessions.map((s) => {
        const sid = escapeHtml(s.id || '');
        const ua = String(s.user_agent || '').slice(0, 60);
        return ''
          + '<tr>'
          + '<td class="tix-mono">' + sid + (s.current ? ' <span class="file-chip">当前</span>' : '') + '</td>'
          + '<td class="tix-mono">' + escapeHtml(s.ip || '—') + '</td>'
          + '<td class="subagent-meta">' + escapeHtml(ua || '—') + '</td>'
          + '<td class="tix-mono">' + escapeHtml(fmtTime(s.created_at)) + '</td>'
          + '<td class="tix-mono">' + escapeHtml(fmtTime(s.last_seen_at)) + '</td>'
          + '<td class="tix-mono">' + escapeHtml(fmtTime(s.expires_at)) + '</td>'
          + '<td><button class="file-chip" type="button" data-action="u-revoke-session" data-sid="' + sid + '"'
          + (s.current ? ' title="当前会话，请在顶栏使用退出登录"' : ' title="吊销该会话"') + '>'
          + icon('x', 12) + ' 吊销</button></td>'
          + '</tr>';
      }).join('')
      : '';

    return ''
      + '<div class="tix-card" style="padding:16px;margin-bottom:12px;">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">'
      + '<h2 style="margin:0;font-size:15px;">我的账号</h2>'
      + '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">'
      + '<span class="subagent-meta">' + escapeHtml(identityLine(me)) + '</span>'
      /* 退出登录入口：仅账号会话渲染（开放 / 共享令牌模式下 me 为空，不显示） */
      + (me
        ? '<button class="btn-ghost" type="button" data-action="u-logout">' + icon('x', 13) + ' 退出登录</button>'
        : '')
      + '</div>'
      + '</div>'

      + (me ? '' : '<p class="subagent-meta" style="margin:8px 0 0;">当前未绑定个人账号（本地开放模式 / 共享令牌模式），资料与密钥操作需要账号会话。</p>')

      + '<div class="analytics-kpi-grid" style="margin-top:12px;">'
      + '<div class="tix-card stat-mini"><span class="stat-mini-label">角色</span>'
      + '<span class="stat-mini-val tix-mono">' + escapeHtml(me ? (me.role || '—') : '—') + '</span>'
      + '<span class="stat-mini-sub">' + escapeHtml(me ? roleLabel(me.role) : (MODE_LABEL[store.mode] || '未登录')) + '</span></div>'
      + '<div class="tix-card stat-mini"><span class="stat-mini-label">部门</span>'
      + '<span class="stat-mini-val tix-mono">' + escapeHtml(department || '—') + '</span>'
      + '<span class="stat-mini-sub">最近登录 ' + escapeHtml(fmtTime(lastLogin)) + '</span></div>'
      + '<div class="tix-card stat-mini"><span class="stat-mini-label">API Key 前缀</span>'
      + '<span class="stat-mini-val tix-mono">' + escapeHtml(keyPrefix || '未生成') + '</span>'
      + '<span class="stat-mini-sub">轮换于 ' + escapeHtml(fmtTime(keyRotated)) + '</span></div>'
      + '<div class="tix-card stat-mini"><span class="stat-mini-label">活跃会话</span>'
      + '<span class="stat-mini-val tix-mono">' + escapeHtml(String(sessions.length)) + '</span>'
      + '<span class="stat-mini-sub">' + escapeHtml(MODE_LABEL[store.mode] || '未知模式') + '</span></div>'
      + '</div>'

      /* 资料编辑 */
      + '<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--tix-divider,rgba(127,127,127,.25));">'
      + '<h3 style="margin:0 0 8px;font-size:13px;">个人资料</h3>'
      + '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">'
      + '<label class="subagent-meta" for="u-profile-display-name" style="min-width:60px;">显示名</label>'
      + '<input id="u-profile-display-name" class="home-ws-input" type="text" maxlength="64" autocomplete="off"'
      + ' placeholder="例如：张三" value="' + escapeHtml(displayName) + '" style="flex:1;min-width:170px;">'
      + '<label class="subagent-meta" for="u-profile-email" style="min-width:60px;">邮箱</label>'
      + '<input id="u-profile-email" class="home-ws-input" type="email" maxlength="128" autocomplete="off"'
      + ' placeholder="name@example.com" value="' + escapeHtml(email) + '" style="flex:1;min-width:180px;">'
      + '<label class="subagent-meta" for="u-profile-department" style="min-width:60px;">部门</label>'
      + '<input id="u-profile-department" class="home-ws-input" type="text" maxlength="64" autocomplete="off"'
      + ' placeholder="例如：研发部" value="' + escapeHtml(department) + '" style="flex:1;min-width:150px;">'
      + '<button class="btn-primary" type="button" data-action="u-save-profile">' + icon('check', 13) + ' 保存资料</button>'
      + '</div>'
      + '</div>'

      /* 修改密码 */
      + '<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--tix-divider,rgba(127,127,127,.25));">'
      + '<h3 style="margin:0 0 8px;font-size:13px;">修改密码</h3>'
      + '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">'
      + '<label class="subagent-meta" for="u-profile-current-password" style="min-width:60px;">当前密码</label>'
      + '<input id="u-profile-current-password" class="home-ws-input" type="password" autocomplete="current-password"'
      + ' placeholder="当前密码" style="flex:1;min-width:160px;">'
      + '<label class="subagent-meta" for="u-profile-new-password" style="min-width:60px;">新密码</label>'
      + '<input id="u-profile-new-password" class="home-ws-input" type="password" autocomplete="new-password"'
      + ' placeholder="至少 10 位，包含大小写/数字/符号中的两类" style="flex:1;min-width:200px;">'
      + '<button class="btn-primary" type="button" data-action="u-change-password">' + icon('shieldCheck', 13) + ' 修改密码</button>'
      + '</div>'
      + '<p class="subagent-meta" style="margin:8px 0 0;">修改成功后除当前会话外，其余会话会被立即吊销。</p>'
      + '</div>'

      /* API Key */
      + '<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--tix-divider,rgba(127,127,127,.25));">'
      + '<h3 style="margin:0 0 8px;font-size:13px;">API Key</h3>'
      + '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">'
      + '<span class="subagent-meta tix-mono">当前前缀：' + escapeHtml(keyPrefix || '未生成') + '</span>'
      + '<button class="btn-ghost" type="button" data-action="u-rotate-apikey">' + icon('rotate', 13) + ' 轮换 API Key</button>'
      + '<button class="btn-ghost" type="button" data-action="u-refresh">' + icon('refresh', 13) + ' 刷新数据</button>'
      + '</div>'
      + '<p class="subagent-meta" style="margin:8px 0 0;">轮换后旧 Key 立即失效，新明文 Key 仅显示一次。</p>'
      + '</div>'

      /* 我的会话 */
      + '<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--tix-divider,rgba(127,127,127,.25));">'
      + '<h3 style="margin:0 0 8px;font-size:13px;">我的会话</h3>'
      + (sessionRows
        ? '<div style="overflow-x:auto;"><table class="analytics-table"><thead><tr>'
          + '<th>会话 ID</th><th>IP</th><th>设备</th><th>创建时间</th><th>最近活跃</th><th>过期时间</th><th>操作</th>'
          + '</tr></thead><tbody>' + sessionRows + '</tbody></table></div>'
        : '<p class="subagent-meta" style="margin:0;">暂无可用会话记录（本地开放模式或尚未登录账号）。</p>')
      + '</div>'

      /* 权限 */
      + '<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--tix-divider,rgba(127,127,127,.25));">'
      + '<h3 style="margin:0 0 8px;font-size:13px;">当前权限</h3>'
      + '<div class="chip-row" style="display:flex;gap:6px;flex-wrap:wrap;">' + permChips + '</div>'
      + '</div>'

      + '</div>';
  }

  function roleSelect(id, current, includeAll) {
    const opts = [];
    if (includeAll) {
      opts.push('<option value=""' + (!current ? ' selected' : '') + '>全部角色</option>');
    }
    ROLES.forEach((r) => {
      opts.push('<option value="' + r + '"' + (current === r ? ' selected' : '') + '>'
        + escapeHtml(ROLE_LABEL[r]) + '（' + r + '）</option>');
    });
    return '<select id="' + id + '" class="home-ws-input" aria-label="角色">' + opts.join('') + '</select>';
  }

  function statusSelect(id, current) {
    const items = [['', '全部状态'], ['active', '启用'], ['disabled', '停用']];
    const opts = items.map((pair) => '<option value="' + pair[0] + '"'
      + (String(current || '') === pair[0] ? ' selected' : '') + '>' + escapeHtml(pair[1]) + '</option>');
    return '<select id="' + id + '" class="home-ws-input" aria-label="状态">' + opts.join('') + '</select>';
  }

  function renderUserRow(u) {
    const safe = u || {};
    const uid = escapeHtml(safe.id || '');
    const isSelf = Boolean(store.me && store.me.id && safe.id && store.me.id === safe.id);
    const locked = isUserLocked(safe);
    const active = String(safe.status || 'active') === 'active';
    return ''
      + '<tr>'
      + '<td class="tix-mono">' + escapeHtml(safe.username || '—') + (isSelf ? ' <span class="file-chip">我</span>' : '') + '</td>'
      + '<td>' + escapeHtml(safe.display_name || '—') + '</td>'
      + '<td><span class="users-badge ' + roleBadgeClass(safe.role) + '">' + escapeHtml(roleLabel(safe.role)) + '</span></td>'
      + '<td>' + escapeHtml(safe.department || '—') + '</td>'
      + '<td><span class="users-status ' + statusBadgeClass(safe.status) + '">' + escapeHtml(statusLabel(safe.status)) + '</span>'
      + (locked ? ' <span class="file-chip" title="登录失败已触发临时锁定">已锁定</span>' : '') + '</td>'
      + '<td class="tix-mono">' + escapeHtml(fmtTime(safe.last_login_at)) + '</td>'
      + '<td class="tix-mono">' + escapeHtml(safe.api_key_prefix || '—') + '</td>'
      + '<td style="white-space:nowrap;">'
      + '<button class="file-chip" type="button" data-action="u-edit-user" data-uid="' + uid + '"'
      + ' title="编辑角色 / 部门 / 资料 / 状态">' + icon('edit', 12) + ' 编辑</button> '
      + '<button class="file-chip" type="button" data-action="u-toggle-status" data-uid="' + uid + '"'
      + ' title="' + (active ? '停用该账号并吊销其全部会话' : '重新启用该账号') + '">'
      + escapeHtml(active ? '停用' : '启用') + '</button> '
      + '<button class="file-chip" type="button" data-action="u-reset-password" data-uid="' + uid + '"'
      + ' title="重置密码并强制下线">重置密码</button> '
      + '<button class="file-chip" type="button" data-action="u-unlock-user" data-uid="' + uid + '"'
      + ' title="清除登录失败计数与锁定">解锁</button> '
      + '<button class="file-chip" type="button" data-action="u-rotate-user-apikey" data-uid="' + uid + '"'
      + ' title="为该用户轮换 API Key（明文仅显示一次）">轮换 Key</button> '
      + '<button class="file-chip" type="button" data-action="u-delete-user" data-uid="' + uid + '"'
      + ' title="删除该用户">' + icon('trash', 12) + ' 删除</button>'
      + '</td>'
      + '</tr>';
  }

  function renderPager() {
    const pages = Math.max(1, Number(store.pages) || 1);
    const cur = Math.max(1, Math.min(pages, Number(store.page) || 1));
    const info = '<span class="subagent-meta tix-mono">共 ' + escapeHtml(String(store.total || 0))
      + ' 位用户 · 第 ' + escapeHtml(String(cur)) + ' / ' + escapeHtml(String(pages)) + ' 页</span>';
    if (pages <= 1) return '<div class="users-pager">' + info + '</div>';

    const nums = [];
    for (let i = 1; i <= pages; i += 1) {
      if (i === 1 || i === pages || Math.abs(i - cur) <= 2) nums.push(i);
      else if (nums[nums.length - 1] !== '…') nums.push('…');
    }
    const btns = nums.map((n) => {
      if (n === '…') return '<span class="subagent-meta" style="padding:0 4px;">…</span>';
      return '<button class="file-chip' + (n === cur ? ' active' : '') + '" type="button"'
        + ' data-action="u-page" data-page="' + n + '">' + n + '</button>';
    }).join(' ');

    return ''
      + '<div class="users-pager">'
      + info
      + '<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-left:auto;">'
      + '<button class="file-chip" type="button" data-action="u-page" data-page="' + Math.max(1, cur - 1) + '"'
      + (cur <= 1 ? ' disabled' : '') + '>上一页</button>'
      + btns
      + '<button class="file-chip" type="button" data-action="u-page" data-page="' + Math.min(pages, cur + 1) + '"'
      + (cur >= pages ? ' disabled' : '') + '>下一页</button>'
      + '</div>'
      + '</div>';
  }

  function renderAdminSection() {
    const rows = (store.items || []).map(renderUserRow).join('');
    const body = rows || '<tr><td colspan="8" class="subagent-meta">暂无用户数据</td></tr>';
    return ''
      + '<div class="tix-card" style="padding:16px;margin-bottom:12px;">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">'
      + '<h2 style="margin:0;font-size:15px;">' + icon('users', 14) + ' 成员管理</h2>'
      + '<span class="subagent-meta tix-mono">共 ' + escapeHtml(String(store.total || 0)) + ' 位用户</span>'
      + '</div>'

      /* 搜索与筛选 */
      + '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px;">'
      + '<input id="u-user-q" class="home-ws-input" type="search" maxlength="64" autocomplete="off"'
      + ' value="' + escapeHtml(store.q || '') + '" placeholder="搜索用户名 / 显示名 / 邮箱 / 部门"'
      + ' style="flex:1;min-width:220px;">'
      + roleSelect('u-user-role', store.role || '', true)
      + statusSelect('u-user-status', store.status || '')
      + '<button class="btn-primary" type="button" data-action="u-search">' + icon('search', 13) + ' 搜索</button>'
      + '<button class="btn-ghost" type="button" data-action="u-reset-search">' + icon('x', 13) + ' 重置</button>'
      + '</div>'

      /* 新建用户 */
      + '<div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--tix-divider,rgba(127,127,127,.25));">'
      + '<h3 style="margin:0 0 8px;font-size:13px;">' + icon('plus', 13) + ' 新建用户</h3>'
      + '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">'
      + '<input id="u-new-username" class="home-ws-input" type="text" maxlength="32" autocomplete="off"'
      + ' placeholder="用户名（3-32 位字母/数字/_.-）" style="flex:1;min-width:190px;">'
      + '<input id="u-new-password" class="home-ws-input" type="password" autocomplete="new-password"'
      + ' placeholder="初始密码（至少 10 位）" style="flex:1;min-width:180px;">'
      + roleSelect('u-new-role', 'member', false)
      + '<input id="u-new-department" class="home-ws-input" type="text" maxlength="64" autocomplete="off"'
      + ' placeholder="部门（默认：研发部）" style="flex:1;min-width:150px;">'
      + '<input id="u-new-display-name" class="home-ws-input" type="text" maxlength="64" autocomplete="off"'
      + ' placeholder="显示名（可选）" style="flex:1;min-width:140px;">'
      + '<input id="u-new-email" class="home-ws-input" type="email" maxlength="128" autocomplete="off"'
      + ' placeholder="邮箱（可选）" style="flex:1;min-width:180px;">'
      + '<button class="btn-primary" type="button" data-action="u-create-user">' + icon('plus', 13) + ' 创建用户</button>'
      + '</div>'
      + '</div>'

      /* 用户表格 */
      + '<div style="overflow-x:auto;margin-top:14px;">'
      + '<table class="analytics-table"><thead><tr>'
      + '<th>用户名</th><th>显示名</th><th>角色</th><th>部门</th><th>状态</th>'
      + '<th>最近登录</th><th>API Key 前缀</th><th>操作</th>'
      + '</tr></thead><tbody>' + body + '</tbody></table>'
      + '</div>'

      + renderPager()
      + '</div>';
  }

  function renderAuditSection() {
    const items = store.audit || [];
    const rows = items.length
      ? items.map((a) => {
        let detail = '';
        if (a && a.detail !== undefined && a.detail !== null) {
          try {
            detail = typeof a.detail === 'string' ? a.detail : JSON.stringify(a.detail);
          } catch (e) { detail = String(a.detail); }
        }
        if (detail.length > 160) detail = detail.slice(0, 160) + '…';
        return ''
          + '<tr>'
          + '<td class="tix-mono">' + escapeHtml(fmtTime(a.ts)) + '</td>'
          + '<td>' + escapeHtml(a.actor_name || a.actor_id || 'system')
          + (a.actor_role ? ' <span class="file-chip">' + escapeHtml(a.actor_role) + '</span>' : '') + '</td>'
          + '<td class="tix-mono">' + escapeHtml(a.action || '—') + '</td>'
          + '<td>' + escapeHtml(a.target_name || a.target_id || '—') + '</td>'
          + '<td><span class="file-chip">' + escapeHtml(a.result || 'ok') + '</span></td>'
          + '<td class="subagent-meta">' + escapeHtml(a.ip || '—') + '</td>'
          + '<td class="subagent-meta tix-mono" style="max-width:260px;word-break:break-all;">' + escapeHtml(detail || '—') + '</td>'
          + '</tr>';
      }).join('')
      : '<tr><td colspan="7" class="subagent-meta">暂无审计记录</td></tr>';

    return ''
      + '<div class="tix-card" style="padding:16px;">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">'
      + '<h2 style="margin:0;font-size:15px;">' + icon('activity', 14) + ' 用户审计日志</h2>'
      + '<span class="subagent-meta">最近 ' + escapeHtml(String(items.length)) + ' 条</span>'
      + '</div>'
      + '<div style="overflow-x:auto;margin-top:12px;">'
      + '<table class="analytics-table"><thead><tr>'
      + '<th>时间</th><th>操作者</th><th>动作</th><th>对象</th><th>结果</th><th>IP</th><th>详情</th>'
      + '</tr></thead><tbody>' + rows + '</tbody></table>'
      + '</div>'
      + '</div>';
  }

  /* 同步渲染入口：只读 store，不发请求 */
  function renderUsersView(state) {
    const s = state || {};
    const me = store.me || s.me || null;
    const adminVisible = store.adminAllowed !== false;
    return ''
      + '<div class="canvas-scroll">'
      + '<div class="tix-page">'
      + '<div class="page-header">'
      + '<div>'
      + '<h1>用户与权限</h1>'
      + '<p>' + escapeHtml(identityLine(me)) + ' — 账号资料、密码与 API Key、会话管理，以及成员角色与审计追踪。</p>'
      + '</div>'
      + '<div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">'
      + (me ? '<span class="file-chip">' + icon('users', 12) + ' ' + escapeHtml(roleLabel(me.role)) + '</span>' : '')
      + '<span class="file-chip">' + icon('shieldCheck', 12) + ' ' + escapeHtml(MODE_LABEL[store.mode] || (me ? '账号会话' : '未登录')) + '</span>'
      + '<button class="file-chip" type="button" data-action="u-refresh" title="重新加载用户数据">'
      + icon('refresh', 12) + ' 刷新</button>'
      + '</div>'
      + '</div>'
      + renderStatusBlocks()
      + renderApiKeyOnceBlock()
      + renderSelfCard(me)
      + (adminVisible ? renderAdminSection() : '')
      + (adminVisible ? renderAuditSection() : '')
      + '</div>'
      + '</div>';
  }

  /* 登录 / 注册表单片段（供未认证界面插入） */
  function renderAuthForm() {
    const errBlock = store.error
      ? '<div class="tix-card users-auth-msg" style="padding:10px 12px;border-color:#e5484d;">'
        + '<p class="subagent-meta" style="margin:0;color:#e5484d;">' + escapeHtml(store.error) + '</p></div>'
      : '';
    const okBlock = (!store.error && store.notice)
      ? '<div class="tix-card users-auth-msg" style="padding:10px 12px;">'
        + '<p class="subagent-meta" style="margin:0;">' + escapeHtml(store.notice) + '</p></div>'
      : '';
    return ''
      + '<div class="u-auth-wrap" style="display:flex;gap:14px;flex-wrap:wrap;">'
      + errBlock + okBlock
      + '<div class="tix-card" style="padding:16px;flex:1;min-width:280px;">'
      + '<h2 style="margin:0 0 4px;font-size:15px;">' + icon('shieldCheck', 14) + ' 账号登录</h2>'
      + '<p class="subagent-meta" style="margin:0 0 10px;">使用用户名与密码登录控制台。</p>'
      + '<div id="u-login-form" style="display:flex;flex-direction:column;gap:8px;">'
      + '<input id="u-login-username" class="home-ws-input" type="text" autocomplete="username"'
      + ' placeholder="用户名" aria-label="登录用户名">'
      + '<input id="u-login-password" class="home-ws-input" type="password" autocomplete="current-password"'
      + ' placeholder="密码" aria-label="登录密码">'
      + '<button class="btn-primary" type="button" data-action="u-login">登录</button>'
      + '</div>'
      + '</div>'
      + '<div class="tix-card" style="padding:16px;flex:1;min-width:280px;">'
      + '<h2 style="margin:0 0 4px;font-size:15px;">' + icon('users', 14) + ' 注册新账号</h2>'
      + '<p class="subagent-meta" style="margin:0 0 10px;">注册后角色固定为「成员」，密码至少 10 位且包含大小写/数字/符号中的两类。</p>'
      + '<div id="u-register-form" style="display:flex;flex-direction:column;gap:8px;">'
      + '<input id="u-reg-username" class="home-ws-input" type="text" maxlength="32" autocomplete="username"'
      + ' placeholder="用户名（3-32 位字母/数字/_.-）" aria-label="注册用户名">'
      + '<input id="u-reg-password" class="home-ws-input" type="password" autocomplete="new-password"'
      + ' placeholder="密码（至少 10 位）" aria-label="注册密码">'
      + '<button class="btn-ghost" type="button" data-action="u-register">注册并登录</button>'
      + '</div>'
      + '</div>'
      + '</div>';
  }

  /* ------------------------------------------------------ 交互辅助（读值） */


  U.renderUsersView = renderUsersView;
  U.renderAuthForm = renderAuthForm;
})();

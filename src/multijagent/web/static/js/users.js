/* NEXUS · Multi-JAgent — User & RBAC Module View */
/*
 * 用户中心 / 成员管理视图（纯原生 JS，无外部依赖）
 * 导出：
 *   window.MJ.renderUsersView(state) -> HTML 字符串（同步，只读 store）
 *   window.MJ.usersView = { store, ensureLoaded, handleAction, renderAuthForm, reset, renderUsersView }
 *
 * 交互契约：
 *   await window.MJ.usersView.ensureLoaded(state)           // 拉取 /api/users/me 与管理员列表，不抛异常
 *   await window.MJ.usersView.handleAction(act, el, state, ctx)  // ctx = { api, refresh, toast }
 */
(() => {
  'use strict';

  window.MJ = window.MJ || {};

  const CONST = window.MJ.constants || {};

  /* ------------------------------------------------------------------ 常量 */

  const ROLES = ['admin', 'member', 'viewer'];
  const ROLE_LABEL = { admin: '管理员', member: '成员', viewer: '只读成员' };
  const STATUS_LABEL = { active: '启用', disabled: '停用' };
  const MODE_LABEL = {
    open: '本地开放模式',
    session: '账号会话',
    shared_token: '共享令牌（root）',
    api_key: 'API Key 凭证',
    anonymous: '未登录',
  };
  const PERM_LABEL = {
    'user.self.read': '个人资料读取',
    'user.self.update': '个人资料修改',
    'user.self.password': '修改密码',
    'user.self.apikey': '轮换 API Key',
    'user.manage.read': '成员列表与审计',
    'user.manage.write': '成员管理写操作',
    'run.create': '创建任务',
    'run.cancel': '取消任务',
    'analytics.read': '用量与账单',
  };

  /* 本地图标兜底：仅使用 constants.js 中确实存在的 key 名 */
  const FALLBACK_ICONS = {
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    shieldCheck: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    refresh: '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>',
    trash: '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    copy: '<rect x="8" y="8" width="11" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h2"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    x: '<path d="m6 6 12 12M18 6 6 18"/>',
    rotate: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  };

  function icon(name, size) {
    const px = size || 15;
    if (typeof CONST.icon === 'function') {
      try {
        const out = CONST.icon(name, px);
        if (typeof out === 'string' && out.indexOf('<svg') === 0) return out;
      } catch (e) { /* 落到本地兜底 */ }
    }
    const paths = FALLBACK_ICONS[name] || FALLBACK_ICONS.users;
    return '<svg class="icon" width="' + px + '" height="' + px + '" viewBox="0 0 24 24" fill="none"'
      + ' stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
      + paths + '</svg>';
  }

  /* 本地转义兜底（始终可用，防 XSS） */
  function localEscapeHtml(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }
  const escapeHtml = typeof CONST.escapeHtml === 'function' ? CONST.escapeHtml : localEscapeHtml;

  /* ------------------------------------------------------------------ store */

  function freshStore() {
    return {
      loaded: false,
      loading: false,
      error: '',
      items: [],
      total: 0,
      page: 1,
      pageSize: 20,
      pages: 1,
      q: '',
      role: '',
      status: '',
      me: null,
      mode: '',
      permissions: [],
      sessions: [],
      audit: [],
      notice: '',
      apiKeyOnce: '',
      adminAllowed: true,
    };
  }

  const store = freshStore();
  /* 一次性明文 API Key 的归属描述（不进入 store 契约字段） */
  let apiKeyLabel = '我的 API Key';

  function reset() {
    const pageSize = store.pageSize || 20;
    const fresh = freshStore();
    fresh.pageSize = pageSize;
    Object.keys(store).forEach((k) => { delete store[k]; });
    Object.assign(store, fresh);
    apiKeyLabel = '我的 API Key';
    return store;
  }

  /* ------------------------------------------------------------------ 工具 */

  function detailText(payload) {
    if (payload === null || payload === undefined) return '';
    if (typeof payload === 'string') return payload;
    const detail = (typeof payload === 'object' && payload !== null) ? payload.detail : '';
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => {
        if (!item) return '';
        if (typeof item === 'string') return item;
        const loc = Array.isArray(item.loc) ? item.loc.filter((x) => x !== 'body').join('.') : '';
        const msg = item.msg || item.message || '';
        return loc ? (loc + ': ' + msg) : String(msg);
      }).filter(Boolean).join('; ');
    }
    if (detail && typeof detail === 'object') {
      try { return JSON.stringify(detail); } catch (e) { return ''; }
    }
    const err = payload.error;
    if (typeof err === 'string') return err;
    return '';
  }

  function statusOf(err) {
    const st = Number((err && err.status) || 0);
    return Number.isFinite(st) ? st : 0;
  }

  function codeOf(err) {
    const payload = err && err.payload;
    return String((err && err.code) || (payload && payload.code) || '');
  }

  function retryAfterOf(err) {
    const payload = err && err.payload;
    const raw = (err && err.retry_after_seconds !== undefined)
      ? err.retry_after_seconds
      : (payload && payload.retry_after_seconds);
    const n = Number(raw || 0);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  /* 把后端错误统一翻译成中文提示 */
  function describeError(err) {
    if (!err) return '操作失败，请稍后重试';
    const status = statusOf(err);
    const code = codeOf(err);
    const detail = detailText(err.payload);
    const rawMsg = detail || String((err && err.message) || '');
    const wait = retryAfterOf(err);

    if (code === 'last_admin') return '不能降级、停用或删除最后一个管理员账号，请先指定另一位管理员';
    if (code === 'cannot_delete_self') return '不能删除当前正在使用的管理员账号';
    if (code === 'username_taken') return '用户名已被占用，请更换';
    if (code === 'weak_password') return rawMsg || '密码强度不足（至少 10 位，且需包含大小写/数字/符号中的两类）';
    if (code === 'locked' || status === 423 || /锁定/.test(rawMsg)) {
      return wait > 0
        ? ('账号已被临时锁定，请在 ' + wait + ' 秒后重试')
        : '账号已被临时锁定，请稍后重试';
    }
    if (status === 403 || code === 'forbidden' || /需要管理员权限|权限不足|forbidden/i.test(rawMsg)) {
      return '需要管理员权限（当前账号无权执行该操作）';
    }
    if (status === 401 || /未认证|未登录|会话已过期|invalid token/i.test(rawMsg)) {
      return '未登录或会话已过期，请重新登录';
    }
    if (status === 404) return rawMsg || '目标不存在或已被删除';
    if (status === 409) return rawMsg || '资源冲突，请检查后重试';
    if (status === 422) return rawMsg || '参数校验失败，请检查输入内容';
    if (!status && /Failed to fetch|NetworkError|Load failed/i.test(rawMsg)) {
      return '网络异常：无法连接控制面服务';
    }
    return rawMsg || ('操作失败' + (status ? '（HTTP ' + status + '）' : ''));
  }

  function fmtTime(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    const p = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function roleLabel(role) {
    if (!role) return '未知角色';
    return ROLE_LABEL[role] || String(role);
  }

  function statusLabel(status) {
    if (!status) return '未知';
    return STATUS_LABEL[status] || String(status);
  }

  /* 角色 / 状态徽章的语义类，与 styles.css 的 .users-badge.is-* / .users-status.is-* 对齐 */
  function roleBadgeClass(role) {
    const r = String(role || '').toLowerCase();
    if (r === 'admin') return 'is-admin';
    if (r === 'member') return 'is-member';
    return 'is-viewer';
  }

  function statusBadgeClass(status) {
    return String(status || 'active').toLowerCase() === 'active' ? 'is-active' : 'is-disabled';
  }

  function isUserLocked(u) {
    if (!u) return false;
    if (u.locked) return true;
    if (u.locked_until) {
      const t = Date.parse(u.locked_until);
      if (!Number.isNaN(t) && t > Date.now()) return true;
    }
    const fails = Number(u.failed_login_count || 0);
    return fails > 0 && Boolean(u.locked_until);
  }

  /* ------------------------------------------------------------ HTTP 封装 */

  async function localApi(path, options) {
    const opts = Object.assign({}, options || {});
    const method = String(opts.method || 'GET').toUpperCase();
    opts.method = method;
    opts.headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
    if (!opts.credentials) opts.credentials = 'same-origin';
    if (opts.body !== undefined && opts.body !== null && typeof opts.body !== 'string') {
      opts.body = JSON.stringify(opts.body);
    }
    if (method === 'GET' || method === 'HEAD') delete opts.body;

    const res = await fetch(path, opts);
    let payload = null;
    let raw = '';
    try { raw = await res.text(); } catch (e) { raw = ''; }
    if (raw) {
      try { payload = JSON.parse(raw); } catch (e) { payload = { detail: raw }; }
    }
    if (!res.ok) {
      const err = new Error(detailText(payload) || ('请求失败 (HTTP ' + res.status + ')'));
      err.status = res.status;
      err.code = (payload && payload.code) || '';
      err.payload = payload || {};
      throw err;
    }
    return (payload === null || payload === undefined) ? {} : payload;
  }

  /* ctx.api 优先，缺失时用本地 fetch 兜底 */
  async function apiCall(api, path, options) {
    if (typeof api === 'function') {
      const out = await api(path, options || {});
      return (out === null || out === undefined) ? {} : out;
    }
    return localApi(path, options);
  }

  /* ------------------------------------------------------- 数据加载 / 解析 */

  function applyMe(payload) {
    const p = payload || {};
    store.me = p.user || null;
    store.mode = p.mode || '';
    store.permissions = Array.isArray(p.permissions) ? p.permissions : [];
    if (store.permissions.length && store.permissions.indexOf('user.manage.read') === -1) {
      store.adminAllowed = false;
    }
  }

  function applyList(payload) {
    if (Array.isArray(payload)) {
      store.items = payload;
      store.total = payload.length;
      store.pages = 1;
      store.page = 1;
      return;
    }
    const p = payload || {};
    store.items = Array.isArray(p.items) ? p.items : [];
    store.total = Number(p.total || store.items.length || 0);
    store.page = Number(p.page || store.page || 1);
    if (p.page_size) store.pageSize = Number(p.page_size) || store.pageSize;
    const size = Number(store.pageSize) || 20;
    store.pages = Number(p.pages || Math.max(1, Math.ceil(store.total / size)));
    if (!store.pages || store.pages < 1) store.pages = 1;
  }

  function listPath() {
    const parts = [
      'paged=1',
      'page=' + encodeURIComponent(store.page || 1),
      'page_size=' + encodeURIComponent(store.pageSize || 20),
    ];
    if (store.q) parts.push('q=' + encodeURIComponent(store.q));
    if (store.role) parts.push('role=' + encodeURIComponent(store.role));
    if (store.status) parts.push('status=' + encodeURIComponent(store.status));
    return '/api/admin/users?' + parts.join('&');
  }

  function handleLoadError(err, silent) {
    const st = statusOf(err);
    if (st === 403) {
      store.adminAllowed = false;
      return;
    }
    if (st === 401) {
      if (!silent || !store.error) store.error = '未登录或会话已过期';
      return;
    }
    if (!silent) {
      store.error = describeError(err);
      store.notice = '';
    }
  }

  async function loadMe(silent) {
    try {
      const payload = await apiCall(null, '/api/users/me', { method: 'GET' });
      applyMe(payload);
      return payload;
    } catch (err) {
      handleLoadError(err, silent);
      return null;
    }
  }

  async function loadList(silent) {
    try {
      const payload = await apiCall(null, listPath(), { method: 'GET' });
      applyList(payload);
      store.adminAllowed = true;
      return payload;
    } catch (err) {
      const st = statusOf(err);
      if (st === 403) {
        store.adminAllowed = false;
        store.items = [];
        return null;
      }
      handleLoadError(err, silent);
      return null;
    }
  }

  async function loadSessions(silent) {
    try {
      const payload = await apiCall(null, '/api/users/me/sessions', { method: 'GET' });
      const p = payload || {};
      store.sessions = Array.isArray(p.items) ? p.items : (Array.isArray(payload) ? payload : []);
      return payload;
    } catch (err) {
      if (statusOf(err) === 403) { store.sessions = []; return null; }
      if (!silent && !store.error && statusOf(err) !== 401) store.error = describeError(err);
      return null;
    }
  }

  async function loadAudit(silent) {
    try {
      const payload = await apiCall(null, '/api/admin/users/audit?limit=20', { method: 'GET' });
      const p = payload || {};
      store.audit = Array.isArray(p.items) ? p.items : (Array.isArray(payload) ? payload : []);
      return payload;
    } catch (err) {
      if (statusOf(err) === 403) { store.adminAllowed = false; store.audit = []; return null; }
      if (!silent && !store.error && statusOf(err) !== 401) store.error = describeError(err);
      return null;
    }
  }

  async function reloadData(flags) {
    const f = flags || {};
    if (f.me) await loadMe(true);
    if (f.sessions) await loadSessions(true);
    if (f.list && store.adminAllowed !== false) await loadList(true);
    if (f.audit && store.adminAllowed !== false) await loadAudit(true);
  }

  /* 主加载入口：绝不抛异常（接线方直接 await 后渲染） */
  async function ensureLoaded(state, force) {
    if (store.loaded && !force) return store;
    store.loading = true;
    store.error = '';
    if (force) store.adminAllowed = true;

    const results = await Promise.allSettled([
      apiCall(null, '/api/users/me', { method: 'GET' }),
      apiCall(null, listPath(), { method: 'GET' }),
    ]);

    /* /api/users/me */
    const meRes = results[0];
    if (meRes && meRes.status === 'fulfilled') {
      applyMe(meRes.value);
    } else {
      const err = meRes ? meRes.reason : null;
      if (statusOf(err) === 401) {
        store.error = '未登录或会话已过期';
      } else if (statusOf(err) !== 403) {
        store.error = describeError(err);
      }
    }

    /* /api/admin/users?paged=1 */
    const listRes = results[1];
    if (listRes && listRes.status === 'fulfilled') {
      applyList(listRes.value);
      if (store.error !== '未登录或会话已过期') store.adminAllowed = true;
    } else {
      const err = listRes ? listRes.reason : null;
      const st = statusOf(err);
      if (st === 403) {
        store.adminAllowed = false;
        store.items = [];
        store.total = 0;
        store.pages = 1;
      } else if (st === 401) {
        store.adminAllowed = false;
        store.error = '未登录或会话已过期';
      } else if (!store.error) {
        store.error = describeError(err);
      }
    }

    /* 个人会话列表（仅真实账号会话才有意义，失败忽略） */
    if (store.me) await loadSessions(true);
    /* 审计日志（仅管理员） */
    if (store.adminAllowed !== false) await loadAudit(true);

    store.loaded = true;
    store.loading = false;
    return store;
  }

  /* --------------------------------------------------------------- 渲染层 */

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
      + '<strong class="users-secret-title">' + icon('shieldCheck', 14) + ' ' + escapeHtml(apiKeyLabel) + '（仅显示一次）</strong>'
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

  function readInput(el, id) {
    const node = (typeof document !== 'undefined' && document)
      ? document.getElementById(id)
      : null;
    if (node && typeof node.value === 'string') return node.value;
    if (el && typeof el.closest === 'function') {
      const scope = el.closest('form, .tix-card, .u-panel');
      if (scope && typeof scope.querySelector === 'function') {
        const inner = scope.querySelector('#' + id);
        if (inner && typeof inner.value === 'string') return inner.value;
      }
    }
    return '';
  }

  function findUser(uid) {
    const items = store.items || [];
    for (let i = 0; i < items.length; i += 1) {
      if (items[i] && items[i].id === uid) return items[i];
    }
    if (store.me && store.me.id === uid) return store.me;
    return null;
  }

  function callToast(ctx, msg) {
    if (ctx && typeof ctx.toast === 'function') {
      try { ctx.toast(msg); } catch (e) { /* ignore */ }
    }
  }

  function doRefresh(ctx) {
    if (ctx && typeof ctx.refresh === 'function') {
      try { ctx.refresh(); return true; } catch (e) { /* ignore */ }
    }
    if (typeof window !== 'undefined' && window.MJ && typeof window.MJ.__forceRender === 'function') {
      try { window.MJ.__forceRender(); return true; } catch (e) { /* ignore */ }
    }
    return false;
  }

  function fail(err, ctx) {
    const msg = describeError(err);
    if (statusOf(err) === 403) store.adminAllowed = false;
    store.error = msg;
    store.notice = '';
    callToast(ctx, msg);
    doRefresh(ctx);
    return msg;
  }

  async function succeed(msg, flags, ctx) {
    store.notice = msg;
    store.error = '';
    callToast(ctx, msg);
    await reloadData(flags || {});
    doRefresh(ctx);
    return msg;
  }

  /* ------------------------------------------------------------- 动作处理 */

  async function handleAction(act, el, state, ctx) {
    const action = String(act || '');
    if (action.slice(0, 2) !== 'u-') return false;

    const c = ctx || {};
    const call = (path, options) => apiCall(c.api, path, options);
    const node = el || null;
    const dataset = (node && node.dataset) ? node.dataset : {};

    try {
      switch (action) {
        /* ---------------- 个人中心 ---------------- */
        case 'u-refresh': {
          store.loaded = false;
          await ensureLoaded(state, true);
          store.notice = '数据已刷新';
          store.error = '';
          callToast(c, store.notice);
          doRefresh(c);
          return true;
        }

        case 'u-save-profile': {
          const payload = {};
          const dn = readInput(node, 'u-profile-display-name').trim();
          const em = readInput(node, 'u-profile-email').trim();
          const dp = readInput(node, 'u-profile-department').trim();
          if (dn) payload.display_name = dn;
          if (em) payload.email = em;
          if (dp) payload.department = dp;
          if (!Object.keys(payload).length) {
            store.error = '请至少填写一项资料（显示名 / 邮箱 / 部门）';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          await call('/api/users/me', { method: 'PATCH', body: payload });
          await succeed('个人资料已更新', { me: true }, c);
          return true;
        }

        case 'u-change-password': {
          const current = readInput(node, 'u-profile-current-password');
          const next = readInput(node, 'u-profile-new-password');
          if (!current || !next) {
            store.error = '请填写当前密码与新密码';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          await call('/api/users/me/password', {
            method: 'POST',
            body: { current_password: current, new_password: next },
          });
          await succeed('密码已修改，其他会话已吊销', { sessions: true }, c);
          return true;
        }

        case 'u-rotate-apikey': {
          const res = await call('/api/users/me/api-key/rotate', { method: 'POST', body: {} });
          const key = (res && (res.api_key || res.apiKey)) || '';
          store.apiKeyOnce = key || '';
          apiKeyLabel = '我的 API Key';
          if (!key) {
            store.error = '服务端未返回 API Key 明文，请重试';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          await succeed('API Key 已轮换（明文仅显示一次）', { me: true }, c);
          return true;
        }

        case 'u-copy-apikey': {
          const key = store.apiKeyOnce || '';
          if (!key) { callToast(c, '没有可复制的 API Key'); return true; }
          try {
            if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
              await navigator.clipboard.writeText(key);
              callToast(c, 'API Key 已复制到剪贴板');
            } else {
              callToast(c, '当前浏览器不支持自动复制，请手动选择复制');
            }
          } catch (e) {
            callToast(c, '复制失败，请手动选择复制');
          }
          return true;
        }

        case 'u-dismiss-apikey': {
          store.apiKeyOnce = '';
          doRefresh(c);
          return true;
        }

        case 'u-revoke-session': {
          const sid = String(dataset.sid || '');
          if (!sid) { callToast(c, '缺少会话 ID'); return true; }
          await call('/api/users/me/sessions/' + encodeURIComponent(sid), { method: 'DELETE' });
          await succeed('会话已吊销', { sessions: true, me: true }, c);
          return true;
        }

        case 'u-logout': {
          try {
            await call('/api/users/logout', { method: 'POST', body: {} });
          } catch (err) {
            /* 401/403 说明会话本已失效，直接按已退出处理；其它错误中文化后提示 */
            const st = statusOf(err);
            if (st !== 401 && st !== 403) {
              store.error = describeError(err);
              store.notice = '';
              callToast(c, store.error);
              doRefresh(c);
              return true;
            }
          }
          reset();
          store.notice = '已退出登录';
          store.error = '';
          callToast(c, '已退出登录');
          if (!doRefresh(c) && typeof window !== 'undefined' && window.location) {
            window.location.reload();
          }
          return true;
        }

        /* ---------------- 认证 ---------------- */
        case 'u-login': {
          const username = readInput(node, 'u-login-username').trim();
          const password = readInput(node, 'u-login-password');
          if (!username || !password) {
            store.error = '请输入用户名与密码';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          await call('/api/users/login', { method: 'POST', body: { username, password } });
          await finishAuth('登录成功，已切换为账号会话', c);
          return true;
        }

        case 'u-register': {
          const username = readInput(node, 'u-reg-username').trim();
          const password = readInput(node, 'u-reg-password');
          if (!username || !password) {
            store.error = '请输入用户名与密码';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          await call('/api/users/register', { method: 'POST', body: { username, password } });
          await finishAuth('注册成功，已自动登录', c);
          return true;
        }

        /* ---------------- 管理员：搜索 / 分页 ---------------- */
        case 'u-search': {
          store.q = readInput(node, 'u-user-q').trim();
          store.role = readInput(node, 'u-user-role');
          store.status = readInput(node, 'u-user-status');
          store.page = 1;
          await loadList(false);
          doRefresh(c);
          return true;
        }

        case 'u-reset-search': {
          store.q = '';
          store.role = '';
          store.status = '';
          store.page = 1;
          await loadList(false);
          doRefresh(c);
          return true;
        }

        case 'u-page': {
          const target = Number(dataset.page || 0);
          const pages = Math.max(1, Number(store.pages) || 1);
          if (!Number.isFinite(target) || target < 1) { callToast(c, '无效页码'); return true; }
          store.page = Math.min(pages, target);
          await loadList(false);
          doRefresh(c);
          return true;
        }

        /* ---------------- 管理员：用户 CRUD ---------------- */
        case 'u-create-user': {
          const username = readInput(node, 'u-new-username').trim();
          const password = readInput(node, 'u-new-password');
          if (!username || !password) {
            store.error = '请填写用户名与初始密码';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          const role = String(readInput(node, 'u-new-role') || 'member').trim().toLowerCase();
          if (ROLES.indexOf(role) === -1) {
            store.error = '角色非法：只能是 admin / member / viewer';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          const payload = { username, password, role };
          const dept = readInput(node, 'u-new-department').trim();
          const dname = readInput(node, 'u-new-display-name').trim();
          const mail = readInput(node, 'u-new-email').trim();
          if (dept) payload.department = dept;
          if (dname) payload.display_name = dname;
          if (mail) payload.email = mail;
          await call('/api/admin/users', { method: 'POST', body: payload });
          await succeed('已创建用户 ' + username, { list: true, audit: true }, c);
          return true;
        }

        case 'u-edit-user': {
          const uid = String(dataset.uid || '');
          if (!uid) { callToast(c, '缺少用户 ID'); return true; }
          const user = findUser(uid) || { id: uid };
          const payload = pickEditPayload(user);
          if (!payload) {
            if (!store.error) {
              store.notice = '已取消编辑';
              callToast(c, store.notice);
            } else {
              callToast(c, store.error);
            }
            doRefresh(c);
            return true;
          }
          await call('/api/admin/users/' + encodeURIComponent(uid), { method: 'PATCH', body: payload });
          await succeed('用户 ' + (user.username || uid) + ' 已更新', { list: true, audit: true, me: true }, c);
          return true;
        }

        case 'u-toggle-status': {
          const uid = String(dataset.uid || '');
          if (!uid) { callToast(c, '缺少用户 ID'); return true; }
          const user = findUser(uid) || { id: uid };
          const current = String(user.status || 'active');
          const next = current === 'active' ? 'disabled' : 'active';
          const res = await call('/api/admin/users/' + encodeURIComponent(uid) + '/status', {
            method: 'POST',
            body: { status: next },
          });
          const revoked = Number((res && res.revoked_sessions) || 0);
          const suffix = next === 'disabled' && revoked > 0 ? '（已吊销 ' + revoked + ' 个会话）' : '';
          await succeed('用户 ' + (user.username || uid) + ' 已' + (next === 'active' ? '启用' : '停用') + suffix, { list: true, audit: true }, c);
          return true;
        }

        case 'u-reset-password': {
          const uid = String(dataset.uid || '');
          if (!uid) { callToast(c, '缺少用户 ID'); return true; }
          const user = findUser(uid) || { id: uid };
          let next = '';
          try {
            next = window.prompt('为 ' + (user.username || uid) + ' 设置新密码（至少 10 位，含大小写/数字/符号中的两类）', '');
          } catch (e) { next = ''; }
          if (next === null || next === undefined || next === '') {
            callToast(c, '已取消重置密码');
            return true;
          }
          await call('/api/admin/users/' + encodeURIComponent(uid) + '/password', {
            method: 'POST',
            body: { new_password: String(next), force_logout: true },
          });
          await succeed('已重置 ' + (user.username || uid) + ' 的密码并强制下线', { list: true, audit: true }, c);
          return true;
        }

        case 'u-unlock-user': {
          const uid = String(dataset.uid || '');
          if (!uid) { callToast(c, '缺少用户 ID'); return true; }
          const user = findUser(uid) || { id: uid };
          await call('/api/admin/users/' + encodeURIComponent(uid) + '/unlock', { method: 'POST', body: {} });
          await succeed('已解锁 ' + (user.username || uid), { list: true, audit: true }, c);
          return true;
        }

        case 'u-rotate-user-apikey': {
          const uid = String(dataset.uid || '');
          if (!uid) { callToast(c, '缺少用户 ID'); return true; }
          const user = findUser(uid) || { id: uid };
          const res = await call('/api/admin/users/' + encodeURIComponent(uid) + '/api-key/rotate', {
            method: 'POST',
            body: {},
          });
          const key = (res && (res.api_key || res.apiKey)) || '';
          if (!key) {
            store.error = '服务端未返回 API Key 明文，请重试';
            store.notice = '';
            callToast(c, store.error);
            doRefresh(c);
            return true;
          }
          store.apiKeyOnce = key;
          apiKeyLabel = (user.username || uid) + ' 的 API Key';
          await succeed('已为 ' + (user.username || uid) + ' 轮换 API Key（明文仅显示一次）', { list: true, audit: true }, c);
          return true;
        }

        case 'u-delete-user': {
          const uid = String(dataset.uid || '');
          if (!uid) { callToast(c, '缺少用户 ID'); return true; }
          const user = findUser(uid) || { id: uid };
          let ok = false;
          try {
            ok = window.confirm('确认删除用户「' + (user.username || uid) + '」？该操作不可恢复，且其会话将立即失效。');
          } catch (e) { ok = false; }
          if (!ok) { callToast(c, '已取消删除'); return true; }
          await call('/api/admin/users/' + encodeURIComponent(uid), { method: 'DELETE' });
          if (store.me && store.me.id === uid) { store.me = null; }
          await succeed('已删除用户 ' + (user.username || uid), { list: true, audit: true, me: true }, c);
          return true;
        }

        default:
          return false;
      }
    } catch (err) {
      fail(err, c);
      return true;
    }
  }

  /* 编辑用户：以 window.prompt 依次收集字段，角色与状态做白名单校验 */
  function pickEditPayload(user) {
    const u = user || {};
    let role = '';
    try {
      role = window.prompt('角色（admin / member / viewer）', u.role || 'member');
    } catch (e) { role = null; }
    if (role === null || role === undefined) { callToast(null, '已取消编辑'); return null; }
    const normRole = String(role).trim().toLowerCase();
    if (ROLES.indexOf(normRole) === -1) {
      store.error = '角色非法：只能是 admin / member / viewer（已取消保存）';
      store.notice = '';
      return null;
    }

    let dept = '';
    try { dept = window.prompt('部门（≤64 字符）', u.department || ''); } catch (e) { dept = null; }
    if (dept === null || dept === undefined) { return null; }

    let dname = '';
    try { dname = window.prompt('显示名（≤64 字符，可留空）', u.display_name || ''); } catch (e) { dname = null; }
    if (dname === null || dname === undefined) { return null; }

    let mail = '';
    try { mail = window.prompt('邮箱（可留空）', u.email || ''); } catch (e) { mail = null; }
    if (mail === null || mail === undefined) { return null; }

    let status = '';
    try { status = window.prompt('状态（active / disabled）', u.status || 'active'); } catch (e) { status = null; }
    if (status === null || status === undefined) { return null; }
    const normStatus = String(status).trim().toLowerCase();
    if (normStatus !== 'active' && normStatus !== 'disabled') {
      store.error = '状态非法：只能是 active / disabled（已取消保存）';
      store.notice = '';
      return null;
    }

    const payload = { role: normRole, status: normStatus };
    const deptText = String(dept).trim();
    const nameText = String(dname).trim();
    const mailText = String(mail).trim();
    if (deptText) payload.department = deptText;
    if (nameText) payload.display_name = nameText;
    if (mailText) payload.email = mailText;
    return payload;
  }

  /* 登录/注册成功后的统一收尾 */
  async function finishAuth(msg, ctx) {
    store.loaded = false;
    store.error = '';
    store.notice = msg;
    store.apiKeyOnce = '';
    callToast(ctx, msg);
    await ensureLoaded(null, true);
    const refreshed = doRefresh(ctx);
    if (!refreshed && typeof window !== 'undefined' && window.location
      && typeof window.location.reload === 'function') {
      window.location.reload();
    }
  }

  /* --------------------------------------------------------------- 导出面 */

  window.MJ.renderUsersView = renderUsersView;
  /* 便捷别名：契约主入口为 window.MJ.usersView.renderAuthForm */
  window.MJ.renderAuthForm = renderAuthForm;
  window.MJ.usersView = {
    store,
    ensureLoaded,
    handleAction,
    renderAuthForm,
    reset,
    renderUsersView,
  };
})();

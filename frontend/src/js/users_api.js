/* Multi-JAgent — User & RBAC Module View */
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
  const uiMeta = { apiKeyLabel: '我的 API Key' };

  function reset() {
    const pageSize = store.pageSize || 20;
    const fresh = freshStore();
    fresh.pageSize = pageSize;
    Object.keys(store).forEach((k) => { delete store[k]; });
    Object.assign(store, fresh);
    uiMeta.apiKeyLabel = '我的 API Key';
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


  window.MJ._usersInternal = {
    ROLES,
    ROLE_LABEL,
    STATUS_LABEL,
    MODE_LABEL,
    PERM_LABEL,
    store,
    uiMeta,
    reset,
    icon,
    escapeHtml,
    describeError,
    statusOf,
    fmtTime,
    roleLabel,
    statusLabel,
    roleBadgeClass,
    statusBadgeClass,
    isUserLocked,
    apiCall,
    applyMe,
    loadMe,
    loadList,
    loadSessions,
    loadAudit,
    reloadData,
    ensureLoaded,
  };
})();

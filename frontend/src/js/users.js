/* Multi-JAgent — User & RBAC Actions & Public Contract */
(() => {
  'use strict';

  window.MJ = window.MJ || {};
  const U = window.MJ._usersInternal || {};
  const {
    ROLES,
    store,
    uiMeta,
    reset,
    escapeHtml,
    describeError,
    statusOf,
    apiCall,
    applyMe,
    loadList,
    reloadData,
    ensureLoaded,
    renderUsersView,
    renderAuthForm,
  } = U;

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
          uiMeta.apiKeyLabel = '我的 API Key';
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
          uiMeta.apiKeyLabel = (user.username || uid) + ' 的 API Key';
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

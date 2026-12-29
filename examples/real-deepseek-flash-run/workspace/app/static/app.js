/* DeskFlow 前端 —— 原生 ES2020，无构建链、无外部资源、无 CDN。
   契约源：product/contracts.md（§2 接口 / §3 hash 路由与 DOM 锚点）、ui_design/design-system.json。
   安全约定：所有来自 API 或用户的文本在插入 innerHTML 前必须经 escapeHtml / escapeMultiline。 */
(function () {
  'use strict';

  /* ==================== 常量（枚举不得增删，contracts.md §1.6） ==================== */
  var STATUS_LABELS = { 'new': '新建', 'in_progress': '处理中', 'resolved': '已解决', 'closed': '已关闭' };
  var PRIORITY_LABELS = { urgent: '紧急', high: '高', medium: '中', low: '低' };
  var PRIORITY_ORDER = ['urgent', 'high', 'medium', 'low'];
  var CATEGORIES = ['账号与权限', '硬件', '网络与 VPN', '软件与许可', '邮箱与协作', '其他'];
  var STATUS_FILTER = [['open', '未关闭'], ['new', '新建'], ['in_progress', '处理中'], ['resolved', '已解决'], ['closed', '已关闭']];
  var SLA_LABELS = { ok: 'SLA 正常', near: 'SLA 临近', breached: 'SLA 超期', none: 'SLA 不适用' };
  var ROLE_LABELS = { employee: '员工', agent: '支持工程师', manager: '服务台负责人' };
  var EVENT_LABELS = {
    created: '创建工单', claimed: '受理工单', priority_changed: '调整优先级', assigned: '指派受理人',
    unassigned: '取消指派', resolved: '解决工单', closed: '关闭工单', reopened: '重新打开工单', commented: '发表评论'
  };
  var SORT_LABELS = { priority_created: '优先级优先', updated_desc: '最近更新', created_asc: '最早创建', created_desc: '最新创建' };
  var HOME_BY_ROLE = { employee: '#/my-tickets', agent: '#/workbench', manager: '#/overview' };
  var DEFAULT_SORT = { mine: 'updated_desc', all: 'priority_created' };
  var PAGE_SIZE = 20;

  /* ==================== 运行态 ==================== */
  var state = {
    booted: false,
    user: null,
    list: { kind: 'mine', shellKind: null, query: {}, data: null, error: null, seq: 0 },
    detail: { code: null, data: null },
    staff: null,
    dialog: null,
    bannerRetry: null
  };

  /* ==================== 基础工具 ==================== */
  function byId(id) { return document.getElementById(id); }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function escapeMultiline(value) {
    return escapeHtml(value).replace(/\r\n|\r|\n/g, '<br>');
  }

  function isStaff() {
    return !!(state.user && (state.user.role === 'agent' || state.user.role === 'manager'));
  }

  function pad2(n) { return n < 10 ? '0' + n : String(n); }

  function parseDate(iso) {
    if (!iso) return null;
    var d = new Date(iso);
    return isNaN(d.getTime()) ? null : d;
  }

  function formatTime(iso) {
    var d = parseDate(iso);
    if (!d) return '—';
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) +
      ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function formatDuration(seconds) {
    var total = Math.abs(Math.round(Number(seconds) || 0));
    if (total < 60) return total + ' 秒';
    var minutes = Math.floor(total / 60);
    if (minutes < 60) return minutes + ' 分钟';
    var hours = Math.floor(minutes / 60);
    var restMinutes = minutes % 60;
    if (hours < 24) return restMinutes ? hours + ' 小时 ' + restMinutes + ' 分钟' : hours + ' 小时';
    var days = Math.floor(hours / 24);
    var restHours = hours % 24;
    return restHours ? days + ' 天 ' + restHours + ' 小时' : days + ' 天';
  }

  function bytesText(value) { return String(value === null || value === undefined ? 0 : value); }

  /* ==================== 提示与横幅 ==================== */
  var toastTimer = null;
  function showToast(message) {
    var node = byId('toast');
    if (!node) return;
    node.textContent = message;
    node.hidden = false;
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { node.hidden = true; }, 4200);
  }

  function showErrorBanner(message, retry) {
    var banner = byId('error-banner');
    var text = byId('error-banner-text');
    var retryBtn = byId('error-banner-retry');
    if (!banner || !text) return;
    text.textContent = message;
    banner.hidden = false;
    state.bannerRetry = typeof retry === 'function' ? retry : null;
    if (retryBtn) retryBtn.hidden = !state.bannerRetry;
  }

  function hideErrorBanner() {
    var banner = byId('error-banner');
    if (banner) banner.hidden = true;
    state.bannerRetry = null;
  }

  /* ==================== 表单错误辅助（role=alert + aria-describedby） ==================== */
  function fieldError(inputId, message) {
    var input = byId(inputId);
    var err = byId(inputId + '-error');
    if (err) { err.textContent = message; err.hidden = false; }
    if (input) input.setAttribute('aria-invalid', 'true');
  }

  function clearFieldErrors(inputIds, formErrorId) {
    (inputIds || []).forEach(function (id) {
      var input = byId(id);
      var err = byId(id + '-error');
      if (err) { err.textContent = ''; err.hidden = true; }
      if (input) input.removeAttribute('aria-invalid');
    });
    if (formErrorId) {
      var fe = byId(formErrorId);
      if (fe) { fe.textContent = ''; fe.hidden = true; }
    }
  }

  function showFormError(formErrorId, message) {
    var fe = byId(formErrorId);
    if (!fe) return;
    fe.textContent = message;
    fe.hidden = false;
  }

  /* 把后端 error.fields 逐字段落到 aria-live 区域；无映射字段时回落到表单级错误 */
  function applyFieldErrors(error, formErrorId, map) {
    var fields = (error && error.fields) || {};
    var mapped = false;
    Object.keys(map || {}).forEach(function (name) {
      var id = map[name];
      var input = byId(id);
      var err = byId(id + '-error');
      if (err) { err.textContent = ''; err.hidden = true; }
      if (input) input.removeAttribute('aria-invalid');
      if (fields[name]) { fieldError(id, fields[name]); mapped = true; }
    });
    if (!mapped) showFormError(formErrorId, (error && error.message) || '提交失败，请稍后重试');
  }

  function setBusy(node, busy, busyText) {
    if (!node) return;
    if (busy) {
      if (!node.dataset.label) node.dataset.label = node.textContent;
      node.disabled = true;
      node.setAttribute('aria-busy', 'true');
      if (busyText) node.textContent = busyText;
    } else {
      node.disabled = false;
      node.removeAttribute('aria-busy');
      if (node.dataset.label) node.textContent = node.dataset.label;
      else if (busyText) node.textContent = busyText;
    }
  }

  /* ==================== API 层（同源 Cookie 会话） ==================== */
  function api(method, path, body) {
    var options = { method: method, credentials: 'same-origin', headers: { 'Accept': 'application/json' } };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    return fetch(path, options).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        if (text) { try { data = JSON.parse(text); } catch (err) { data = null; } }
        if (response.ok) return { ok: true, status: response.status, data: data };
        var error = (data && data.error) ? data.error : { code: 'ERROR', message: '操作失败，请稍后重试', fields: {} };
        if (response.status === 401 && state.user && path.indexOf('/api/auth/login') !== 0) {
          onSessionExpired();
        }
        return { ok: false, status: response.status, error: error };
      });
    }, function () {
      return { ok: false, status: 0, error: { code: 'NETWORK_ERROR', message: '无法连接服务，请检查网络后重试', fields: {} } };
    });
  }

  function onSessionExpired() {
    state.user = null;
    state.staff = null;
    state.list = { kind: 'mine', shellKind: null, query: {}, data: null, error: null, seq: 0 };
    state.detail = { code: null, data: null };
    applyRoleNav();
    closeDialog(true);
    showToast('会话已失效，请重新登录');
    if (normalizeHash(location.hash) !== '/login') location.hash = '#/login';
    else render();
  }

  /* ==================== 徽标（颜色 + 中文文字 + 符号 三重编码） ==================== */
  function statusBadge(status) {
    return '<span class="badge" data-status="' + escapeHtml(status) + '">' +
      escapeHtml(STATUS_LABELS[status] || status) + '</span>';
  }

  function priorityBadge(priority) {
    return '<span class="badge" data-priority="' + escapeHtml(priority) + '">' +
      escapeHtml(PRIORITY_LABELS[priority] || priority) + '</span>';
  }

  function slaText(sla) {
    var risk = (sla && sla.risk) || 'none';
    var label = SLA_LABELS[risk] || SLA_LABELS.none;
    if (risk === 'none') return label;
    var remaining = sla ? sla.remaining_seconds : null;
    if (remaining === null || remaining === undefined) return label;
    return label + ' · ' + (remaining < 0 ? '已超期 ' + formatDuration(remaining) : '剩余 ' + formatDuration(remaining));
  }

  function slaPill(sla) {
    var risk = (sla && sla.risk) || 'none';
    return '<span class="pill" data-sla="' + escapeHtml(risk) + '">' + escapeHtml(slaText(sla)) + '</span>';
  }

  /* ==================== 路由 ==================== */
  function normalizeHash(hash) { return String(hash || '').replace(/^#/, ''); }

  function parseHash() {
    var raw = normalizeHash(location.hash);
    if (!raw || raw === '/') return { view: 'root', code: null, query: {} };
    var chunks = raw.split('?');
    var path = chunks[0];
    var query = {};
    if (chunks[1]) {
      new URLSearchParams(chunks[1]).forEach(function (value, key) { query[key] = value; });
    }
    if (path === '/login') return { view: 'login', code: null, query: query };
    if (path === '/my-tickets') return { view: 'mine', code: null, query: query };
    if (path === '/workbench') return { view: 'workbench', code: null, query: query };
    if (path === '/overview') return { view: 'overview', code: null, query: query };
    if (path === '/tickets/new') return { view: 'new', code: null, query: query };
    var matched = /^\/tickets\/([^/]+)$/.exec(path);
    if (matched) return { view: 'detail', code: decodeURIComponent(matched[1]), query: query };
    return { view: 'root', code: null, query: query };
  }

  function navigate(hash) {
    if (normalizeHash(location.hash) === normalizeHash(hash)) render();
    else location.hash = hash;
  }

  function backHash() {
    return isStaff() ? '#/workbench' : '#/my-tickets';
  }

  function setActiveNav(kind) {
    var map = { mine: 'nav-my-tickets', 'new': 'nav-new-ticket', workbench: 'nav-workbench', overview: 'nav-overview' };
    Object.keys(map).forEach(function (key) {
      var node = byId(map[key]);
      if (!node) return;
      if (key === kind) node.setAttribute('aria-current', 'page');
      else node.removeAttribute('aria-current');
    });
  }

  function applyRoleNav() {
    var nav = byId('nav');
    if (!nav) return;
    var user = state.user;
    if (!user) { nav.hidden = true; return; }
    nav.hidden = false;
    var staff = isStaff();
    var mine = byId('nav-my-tickets');
    var create = byId('nav-new-ticket');
    var workbench = byId('nav-workbench');
    var overview = byId('nav-overview');
    if (mine) mine.hidden = false;
    if (create) create.hidden = false;
    if (workbench) workbench.hidden = !staff;
    if (overview) overview.hidden = user.role !== 'manager';
    var nameNode = byId('current-user');
    if (nameNode) {
      nameNode.textContent = (user.display_name || user.username) + ' · ' + (ROLE_LABELS[user.role] || user.role);
    }
  }

  /* ==================== 视图挂载 ==================== */
  function mount(html) {
    var view = byId('view');
    if (!view) return;
    view.innerHTML = html;
    view.setAttribute('data-state', 'ready');
    view.setAttribute('aria-busy', 'false');
    var main = byId('main-content');
    if (main && typeof main.focus === 'function') main.focus({ preventScroll: true });
  }

  /* ==================== 登录页 ==================== */
  function renderLogin() {
    hideErrorBanner();
    setActiveNav(null);
    mount('<section class="page">' +
      '<div class="login">' +
      '<div class="login__side">' +
      '<div class="login__brand">' +
      '<span class="brand__mark" aria-hidden="true">DF</span>' +
      '<h1 class="login__title">DeskFlow 内部 IT 服务台</h1>' +
      '<p class="login__tagline">提交、检索与跟进 IT 工单；支持人员在统一工作台按优先级处理并解决工单。</p>' +
      '</div>' +
      '<div class="card">' +
      '<h2 class="section-title">登录</h2>' +
      '<form id="login-form" class="form" novalidate>' +
      '<div class="field"><label for="login-username">用户名</label>' +
      '<input id="login-username" name="username" type="text" autocomplete="username" maxlength="32" aria-describedby="login-username-error">' +
      '<p class="field-error" id="login-username-error" role="alert" hidden></p></div>' +
      '<div class="field"><label for="login-password">密码</label>' +
      '<input id="login-password" name="password" type="password" autocomplete="current-password" maxlength="128" aria-describedby="login-password-error">' +
      '<p class="field-error" id="login-password-error" role="alert" hidden></p></div>' +
      '<p class="form-error" id="login-error" role="alert" hidden></p>' +
      '<div class="form__actions"><button type="submit" id="login-submit" class="btn btn--primary">登录</button></div>' +
      '</form>' +
      '</div>' +
      '</div>' +
      '<div class="login__side">' +
      '<div class="card card--alt">' +
      '<h2 class="section-title">演示账号</h2>' +
      '<p class="hint">点击任一演示账号即可填入用户名与密码，用于本地体验三种角色。</p>' +
      '<div id="demo-accounts" class="demo-accounts" data-state="loading"><p class="state-text">加载中…</p></div>' +
      '</div>' +
      '</div>' +
      '</div>' +
      '</section>');
    loadDemoAccounts();
  }

  function loadDemoAccounts() {
    var host = byId('demo-accounts');
    if (!host) return;
    api('GET', '/api/auth/demo-accounts').then(function (res) {
      var node = byId('demo-accounts');
      if (!node) return;
      if (!res.ok) {
        node.setAttribute('data-state', 'error');
        node.innerHTML = '<p class="state-text">' + escapeHtml((res.error && res.error.message) || '演示账号加载失败') + '</p>' +
          '<button type="button" class="btn btn--ghost btn--sm" data-action="retry-demo">重试</button>';
        return;
      }
      var accounts = (res.data && res.data.accounts) || [];
      if (!accounts.length) {
        node.setAttribute('data-state', 'empty');
        node.innerHTML = '<p class="state-text">暂无演示账号</p>';
        return;
      }
      node.setAttribute('data-state', 'ready');
      node.innerHTML = accounts.map(function (account) {
        var username = escapeHtml(account.username);
        var password = escapeHtml(account.password);
        return '<div class="demo-account">' +
          '<span class="demo-account__meta">' +
          '<span class="demo-account__name">' + escapeHtml(account.display_name || account.username) + '</span>' +
          '<span class="demo-account__cred">' + escapeHtml(ROLE_LABELS[account.role] || account.role) +
          ' · 用户名 ' + username + ' · 口令 ' + password + '</span>' +
          '</span>' +
          '<button type="button" class="btn btn--ghost btn--sm" data-action="fill-login" data-username="' + username +
          '" data-password="' + password + '">填入</button>' +
          '</div>';
      }).join('');
    });
  }

  function fillLogin(node) {
    var usernameEl = byId('login-username');
    var passwordEl = byId('login-password');
    if (!usernameEl || !passwordEl) return;
    usernameEl.value = node.getAttribute('data-username') || '';
    passwordEl.value = node.getAttribute('data-password') || '';
    clearFieldErrors(['login-username', 'login-password'], 'login-error');
    showToast('已填入演示账号，按回车或点击登录');
    passwordEl.focus();
  }

  function onSubmitLogin(ev) {
    ev.preventDefault();
    var usernameEl = byId('login-username');
    var passwordEl = byId('login-password');
    if (!usernameEl || !passwordEl) return;
    var username = usernameEl.value.trim();
    var password = passwordEl.value;
    clearFieldErrors(['login-username', 'login-password'], 'login-error');
    var invalid = false;
    if (!username) { fieldError('login-username', '请输入用户名'); invalid = true; }
    if (!password.trim()) { fieldError('login-password', '请输入密码'); invalid = true; }
    if (invalid) { (username ? passwordEl : usernameEl).focus(); return; }
    var submit = byId('login-submit');
    setBusy(submit, true, '登录中…');
    api('POST', '/api/auth/login', { username: username, password: password }).then(function (res) {
      setBusy(submit, false, '登录');
      if (!res.ok) {
        var error = res.error || {};
        var fields = error.fields || {};
        if (fields.username) fieldError('login-username', fields.username);
        if (fields.password) fieldError('login-password', fields.password);
        if (!fields.username && !fields.password) {
          showFormError('login-error', error.message || '登录失败，请检查用户名与密码');
        }
        return;
      }
      state.user = (res.data && res.data.user) || null;
      state.staff = null;
      state.list = { kind: 'mine', shellKind: null, query: {}, data: null, error: null, seq: 0 };
      applyRoleNav();
      hideErrorBanner();
      showToast('已登录：' + ((state.user && (state.user.display_name || state.user.username)) || username));
      navigate(HOME_BY_ROLE[(state.user && state.user.role) || 'employee'] || '#/my-tickets');
    });
  }

  function onLogout() {
    var done = function () {
      state.user = null;
      state.staff = null;
      state.list = { kind: 'mine', shellKind: null, query: {}, data: null, error: null, seq: 0 };
      state.detail = { code: null, data: null };
      applyRoleNav();
      closeDialog(true);
      if (normalizeHash(location.hash) === '/login') render();
      else location.hash = '#/login';
    };
    api('POST', '/api/auth/logout').then(done, done);
  }

  /* ==================== 列表（我的工单 / 支持工作台 共用） ==================== */
  function optionsHtml(pairs, selected) {
    return pairs.map(function (pair) {
      var value = pair[0];
      var label = pair[1];
      return '<option value="' + escapeHtml(value) + '"' + (value === selected ? ' selected' : '') + '>' +
        escapeHtml(label) + '</option>';
    }).join('');
  }

  function sortPairs(kind) {
    var order = kind === 'mine'
      ? ['updated_desc', 'priority_created', 'created_desc', 'created_asc']
      : ['priority_created', 'updated_desc', 'created_desc', 'created_asc'];
    return order.map(function (key) { return [key, SORT_LABELS[key]]; });
  }

  function fieldWrap(id, label, control, hidden) {
    return '<div class="field"' + (hidden ? ' hidden' : '') + '>' +
      '<label for="' + escapeHtml(id) + '">' + escapeHtml(label) + '</label>' + control + '</div>';
  }

  function filtersHtml(kind, staff) {
    var hideForEmployee = !staff;
    return '<form id="filters" class="filters" role="search" aria-label="筛选工单" novalidate>' +
      fieldWrap('filter-q', '搜索', '<input id="filter-q" name="q" type="search" maxlength="120" placeholder="标题、描述或工单号" autocomplete="off">') +
      fieldWrap('filter-status', '状态', '<select id="filter-status" name="status">' + optionsHtml(STATUS_FILTER, 'open') + '</select>') +
      fieldWrap('filter-category', '分类', '<select id="filter-category" name="category">' +
        optionsHtml([['', '全部分类']].concat(CATEGORIES.map(function (c) { return [c, c]; })), '') + '</select>') +
      fieldWrap('filter-priority', '优先级', '<select id="filter-priority" name="priority">' +
        optionsHtml([['', '全部优先级']].concat(PRIORITY_ORDER.map(function (p) { return [p, PRIORITY_LABELS[p]]; })), '') + '</select>') +
      fieldWrap('filter-assignee', '受理人', '<select id="filter-assignee" name="assignee">' +
        optionsHtml([['', '全部受理人'], ['me', '我受理的'], ['unassigned', '待受理']], '') + '</select>', hideForEmployee) +
      fieldWrap('filter-sla', 'SLA', '<select id="filter-sla" name="sla">' +
        optionsHtml([['', '全部 SLA'], ['near', 'SLA 临近'], ['breached', 'SLA 超期'], ['ok', 'SLA 正常']], '') + '</select>', hideForEmployee) +
      fieldWrap('sort-select', '排序', '<select id="sort-select" name="sort">' + optionsHtml(sortPairs(kind), DEFAULT_SORT[kind === 'mine' ? 'mine' : 'all']) + '</select>') +
      '<div class="filters__actions">' +
      '<button type="submit" class="btn btn--primary btn--sm" id="filter-apply">应用筛选</button>' +
      '<button type="button" class="btn btn--ghost btn--sm" data-action="clear-filters">清空筛选</button>' +
      '</div>' +
      '</form>';
  }

  function listHeadHtml(kind) {
    var cols = kind === 'mine'
      ? ['工单号', '标题', '分类', '优先级', '状态', 'SLA', '受理人', '操作']
      : ['工单号', '标题', '优先级', '状态', 'SLA', '受理人', '操作'];
    return '<div class="list-head list-head--' + kind + '" aria-hidden="true">' +
      cols.map(function (col) { return '<span>' + escapeHtml(col) + '</span>'; }).join('') + '</div>';
  }

  function skeletonHtml(kind) {
    var rows = '';
    for (var i = 0; i < 3; i += 1) {
      rows += '<div class="skeleton-row"><span class="skeleton skeleton--w1"></span>' +
        '<span class="skeleton skeleton--w2"></span><span class="skeleton skeleton--w3"></span></div>';
    }
    return listHeadHtml(kind) + '<p class="state-text" role="status">加载中…</p>' + rows;
  }

  function renderListShell(kind) {
    var isMine = kind === 'mine';
    var staff = isStaff();
    var title = isMine ? '我的工单' : '支持工作台';
    var hint = isMine
      ? '列表只显示你提交的工单（scope=mine），默认展示未关闭工单。'
      : '队列默认只展示未关闭工单（status=open）；排序按状态次序与优先级权重，再按创建时间。';
    var scopeToggle = '';
    if (!isMine && staff) {
      scopeToggle = '<span class="row-actions" role="group" aria-label="队列范围">' +
        '<button type="button" class="btn btn--sm btn--ghost" data-action="scope-all" aria-pressed="true">全部未关闭</button>' +
        '<button type="button" class="btn btn--sm btn--ghost" data-action="scope-mine" aria-pressed="false">我受理的</button>' +
        '</span>';
    }
    var html = '<section class="page">' +
      '<div class="page-head">' +
      '<div>' +
      '<h1>' + escapeHtml(title) + '</h1>' +
      '<div class="page-head__meta"><span id="list-count" class="hint" role="status" aria-live="polite">加载中…</span></div>' +
      '</div>' +
      '<div class="page-head__actions">' +
      (isMine ? '<a class="btn btn--primary btn--sm" href="#/tickets/new">新建工单</a>' : '') +
      scopeToggle +
      '</div>' +
      '</div>' +
      '<p class="hint">' + escapeHtml(hint) + '</p>' +
      filtersHtml(kind, staff) +
      '<div class="list-region" id="list-region" data-state="loading" aria-busy="true">' + skeletonHtml(kind) + '</div>' +
      '</section>';
    mount(html);
  }

  function normalizeListQuery(kind, raw) {
    raw = raw || {};
    var status = ['open', 'new', 'in_progress', 'resolved', 'closed'].indexOf(raw.status) >= 0 ? raw.status : 'open';
    var priority = PRIORITY_ORDER.indexOf(raw.priority) >= 0 ? raw.priority : '';
    var category = CATEGORIES.indexOf(raw.category) >= 0 ? raw.category : '';
    var sla = ['near', 'breached', 'ok'].indexOf(raw.sla) >= 0 ? raw.sla : '';
    var assignee = '';
    if (raw.assignee === 'me' || raw.assignee === 'unassigned' || /^\d+$/.test(String(raw.assignee || ''))) {
      assignee = String(raw.assignee);
    }
    var sort = ['priority_created', 'updated_desc', 'created_asc', 'created_desc'].indexOf(raw.sort) >= 0
      ? raw.sort : DEFAULT_SORT[kind === 'mine' ? 'mine' : 'all'];
    var page = parseInt(raw.page, 10);
    if (!isFinite(page) || page < 1) page = 1;
    var q = String(raw.q || '').slice(0, 120);
    if (kind === 'mine' && !isStaff()) { assignee = ''; sla = ''; }
    return { status: status, priority: priority, category: category, assignee: assignee, sla: sla, q: q, sort: sort, page: page };
  }

  function listHash(kind, query) {
    var base = kind === 'mine' ? '#/my-tickets' : '#/workbench';
    var params = new URLSearchParams();
    if (query.q) params.set('q', query.q);
    if (query.status && query.status !== 'open') params.set('status', query.status);
    if (query.priority) params.set('priority', query.priority);
    if (query.category) params.set('category', query.category);
    if (query.assignee) params.set('assignee', query.assignee);
    if (query.sla) params.set('sla', query.sla);
    if (query.sort && query.sort !== DEFAULT_SORT[kind === 'mine' ? 'mine' : 'all']) params.set('sort', query.sort);
    if (query.page && query.page > 1) params.set('page', String(query.page));
    var qs = params.toString();
    return qs ? base + '?' + qs : base;
  }

  function queryString(kind, query) {
    var params = new URLSearchParams();
    params.set('scope', kind === 'mine' ? 'mine' : 'all');
    params.set('status', query.status || 'open');
    if (query.priority) params.set('priority', query.priority);
    if (query.category) params.set('category', query.category);
    if (kind === 'workbench') {
      if (query.assignee) params.set('assignee', query.assignee);
      if (query.sla) params.set('sla', query.sla);
    }
    if (query.q) params.set('q', query.q);
    params.set('sort', query.sort || DEFAULT_SORT[kind === 'mine' ? 'mine' : 'all']);
    params.set('page', String(query.page || 1));
    params.set('page_size', String(PAGE_SIZE));
    return params.toString();
  }

  function syncFilterInputs(kind, query) {
    var values = {
      'filter-q': query.q || '',
      'filter-status': query.status || 'open',
      'filter-category': query.category || '',
      'filter-priority': query.priority || '',
      'filter-assignee': query.assignee || '',
      'filter-sla': query.sla || '',
      'sort-select': query.sort || DEFAULT_SORT[kind === 'mine' ? 'mine' : 'all']
    };
    Object.keys(values).forEach(function (id) {
      var node = byId(id);
      if (node) node.value = values[id];
    });
    var scopeAll = document.querySelector('[data-action="scope-all"]');
    var scopeMine = document.querySelector('[data-action="scope-mine"]');
    if (scopeAll && scopeMine) {
      var mineScope = query.assignee === 'me';
      scopeAll.setAttribute('aria-pressed', mineScope ? 'false' : 'true');
      scopeMine.setAttribute('aria-pressed', mineScope ? 'true' : 'false');
    }
  }

  function applyListQuery(kind, query) {
    state.list.query = query;
    var hash = listHash(kind, query);
    if (normalizeHash(location.hash) === normalizeHash(hash)) loadList();
    else location.hash = hash;
  }

  function loadList() {
    var kind = state.list.kind;
    var query = state.list.query;
    state.list.seq += 1;
    var seq = state.list.seq;
    var region = byId('list-region');
    var countEl = byId('list-count');
    if (region) {
      region.setAttribute('data-state', 'loading');
      region.setAttribute('aria-busy', 'true');
      region.innerHTML = skeletonHtml(kind);
    }
    if (countEl) countEl.textContent = '加载中…';
    api('GET', '/api/tickets?' + queryString(kind, query)).then(function (res) {
      if (seq !== state.list.seq) return;
      if (state.list.kind !== kind) return;
      if (!res.ok) {
        state.list.error = res.error;
        state.list.data = null;
        renderListError(res.error);
        return;
      }
      state.list.error = null;
      state.list.data = res.data || { items: [], total: 0, page: 1, page_size: PAGE_SIZE };
      renderListData();
    });
  }

  function renderListError(error) {
    var region = byId('list-region');
    var countEl = byId('list-count');
    var message = (error && error.message) || '工单列表加载失败，请重试';
    if (countEl) countEl.textContent = '加载失败';
    if (!region) return;
    region.setAttribute('data-state', 'error');
    region.setAttribute('aria-busy', 'false');
    region.innerHTML = listHeadHtml(state.list.kind) +
      '<div class="state-block state-block--error">' +
      '<p>' + escapeHtml(message) + '</p>' +
      '<button type="button" class="btn btn--primary" data-action="retry-list">重试</button>' +
      '</div>';
  }

  function rowField(label, html, extraClass) {
    return '<div class="ticket-field ' + (extraClass || '') + '"><dt>' + escapeHtml(label) + '</dt><dd>' + html + '</dd></div>';
  }

  function actionButton(action, label, code, cls) {
    return '<button type="button" class="btn btn--sm ' + cls + '" data-action="' + escapeHtml(action) +
      '" data-code="' + escapeHtml(code) + '">' + escapeHtml(label) + '</button>';
  }

  function rowActionsHtml(item, isWorkbench) {
    var parts = [];
    if (isWorkbench && isStaff()) {
      if (item.status === 'new') parts.push(actionButton('claim', '受理', item.code, 'btn--primary'));
      if (item.status !== 'closed') {
        parts.push(actionButton('priority', '优先级', item.code, 'btn--ghost'));
        parts.push(actionButton('assign', '指派', item.code, 'btn--ghost'));
      }
    }
    parts.push('<a class="btn btn--ghost btn--sm" href="#/tickets/' + encodeURIComponent(item.code) +
      '" data-action="open-ticket">查看</a>');
    return '<div class="row-actions">' + parts.join('') + '</div>';
  }

  function ticketRowHtml(item) {
    var kind = state.list.kind;
    var code = escapeHtml(item.code);
    var href = '#/tickets/' + encodeURIComponent(item.code);
    var fields = rowField('工单号', '<span class="mono">' + code + '</span>', 'col-code');
    fields += rowField('标题', '<a class="row-title" href="' + escapeHtml(href) + '" data-action="open-ticket">' +
      escapeHtml(item.title) + '</a>', 'col-title');
    if (kind === 'mine') fields += rowField('分类', escapeHtml(item.category), 'col-category');
    fields += rowField('优先级', priorityBadge(item.priority), 'col-priority');
    fields += rowField('状态', statusBadge(item.status), 'col-status');
    fields += rowField('SLA', slaPill(item.sla), 'col-sla');
    fields += rowField('受理人', escapeHtml(item.assignee ? item.assignee.display_name : '待受理'), 'col-assignee');
    fields += rowField('操作', rowActionsHtml(item, kind === 'workbench'), 'col-actions');
    return '<li class="ticket-row ticket-row--' + kind + '" data-code="' + code + '">' +
      '<dl class="ticket-row__fields">' + fields + '</dl></li>';
  }

  function paginationHtml(data, total) {
    var pageSize = data.page_size || PAGE_SIZE;
    var page = data.page || 1;
    var totalPages = Math.max(1, Math.ceil(total / pageSize));
    return '<nav id="pagination" class="pagination" aria-label="分页">' +
      '<button type="button" id="page-prev" class="btn btn--ghost btn--sm" data-action="page-prev"' +
      (page <= 1 ? ' disabled' : '') + '>上一页</button>' +
      '<span id="page-info" class="hint">第 ' + page + ' / ' + totalPages + ' 页 · 共 ' + total + ' 条</span>' +
      '<button type="button" id="page-next" class="btn btn--ghost btn--sm" data-action="page-next"' +
      (page >= totalPages ? ' disabled' : '') + '>下一页</button>' +
      '</nav>';
  }

  function renderListData() {
    var kind = state.list.kind;
    var data = state.list.data || { items: [], total: 0, page: 1, page_size: PAGE_SIZE };
    var items = data.items || [];
    var total = typeof data.total === 'number' ? data.total : items.length;
    var region = byId('list-region');
    var countEl = byId('list-count');
    if (countEl) countEl.textContent = '共 ' + total + ' 张工单（total）';
    if (!region) return;
    region.setAttribute('aria-busy', 'false');
    if (!items.length) {
      region.setAttribute('data-state', 'empty');
      region.innerHTML = listHeadHtml(kind) +
        '<div class="empty" id="ticket-empty">' +
        '<p>暂无匹配的工单：当前筛选条件下没有找到结果，可调整筛选或清空搜索词。</p>' +
        '<button type="button" class="btn btn--primary" data-action="clear-filters">清空筛选</button>' +
        '</div>';
      return;
    }
    region.setAttribute('data-state', 'ready');
    region.innerHTML = listHeadHtml(kind) +
      '<ul id="ticket-list" class="ticket-list" aria-label="工单列表">' +
      items.map(ticketRowHtml).join('') +
      '</ul>' +
      paginationHtml(data, total);
  }

  function onSubmitFilters(ev) {
    ev.preventDefault();
    var kind = state.list.kind;
    var staff = isStaff();
    var assigneeEl = byId('filter-assignee');
    var slaEl = byId('filter-sla');
    var next = normalizeListQuery(kind, {
      q: byId('filter-q').value,
      status: byId('filter-status').value,
      category: byId('filter-category').value,
      priority: byId('filter-priority').value,
      assignee: staff && assigneeEl ? assigneeEl.value : '',
      sla: staff && slaEl ? slaEl.value : '',
      sort: byId('sort-select').value,
      page: 1
    });
    applyListQuery(kind, next);
  }

  function clearFilters() {
    applyListQuery(state.list.kind, normalizeListQuery(state.list.kind, {}));
  }

  function setScope(assignee) {
    applyListQuery(state.list.kind, Object.assign({}, state.list.query, { assignee: assignee, page: 1 }));
  }

  function gotoPage(delta) {
    var data = state.list.data;
    if (!data) return;
    var totalPages = Math.max(1, Math.ceil((data.total || 0) / (data.page_size || PAGE_SIZE)));
    var next = Math.min(totalPages, Math.max(1, (data.page || 1) + delta));
    if (next === (data.page || 1)) return;
    applyListQuery(state.list.kind, Object.assign({}, state.list.query, { page: next }));
  }

  /* ==================== 新建工单 ==================== */
  function renderNewTicket() {
    setActiveNav('new');
    hideErrorBanner();
    mount('<section class="page">' +
      '<div class="page-head"><div><h1>新建工单</h1>' +
      '<p class="hint">描述你遇到的问题；服务台会按优先级与 SLA 目标（第一次响应 / 解决）跟进。</p></div></div>' +
      '<div class="card">' +
      '<form id="ticket-form" class="form" novalidate>' +
      '<div class="field"><label for="ticket-title">标题</label>' +
      '<input id="ticket-title" name="title" type="text" maxlength="120" autocomplete="off" aria-describedby="ticket-title-error">' +
      '<p class="field-error" id="ticket-title-error" role="alert" hidden></p></div>' +
      '<div class="field"><label for="ticket-description">问题描述（至少 10 个字符）</label>' +
      '<textarea id="ticket-description" name="description" maxlength="4000" rows="6" aria-describedby="ticket-description-error"></textarea>' +
      '<p class="hint">系统不支持附件，请用文字说明现象、时间与影响范围，不要填写口令等敏感信息。</p>' +
      '<p class="field-error" id="ticket-description-error" role="alert" hidden></p></div>' +
      '<div class="field"><label for="ticket-category">分类</label>' +
      '<select id="ticket-category" name="category" aria-describedby="ticket-category-error">' +
      optionsHtml([['', '请选择分类']].concat(CATEGORIES.map(function (c) { return [c, c]; })), '') +
      '</select>' +
      '<p class="field-error" id="ticket-category-error" role="alert" hidden></p></div>' +
      '<div class="field"><label for="ticket-priority">优先级</label>' +
      '<select id="ticket-priority" name="priority" aria-describedby="ticket-priority-error">' +
      optionsHtml(PRIORITY_ORDER.map(function (p) { return [p, PRIORITY_LABELS[p]]; }), 'medium') +
      '</select>' +
      '<p class="hint">紧急（1 小时首次响应 / 4 小时解决）、高（4 / 24）、中（8 / 48）、低（16 / 72）。</p>' +
      '<p class="field-error" id="ticket-priority-error" role="alert" hidden></p></div>' +
      '<p class="form-error" id="ticket-form-error" role="alert" hidden></p>' +
      '<div class="form__actions">' +
      '<button type="submit" id="ticket-submit" class="btn btn--primary">提交工单</button>' +
      '<a class="btn btn--ghost" href="#/my-tickets">取消</a>' +
      '</div>' +
      '</form>' +
      '</div>' +
      '</section>');
  }

  function onSubmitTicket(ev) {
    ev.preventDefault();
    var titleEl = byId('ticket-title');
    var descEl = byId('ticket-description');
    var catEl = byId('ticket-category');
    var priEl = byId('ticket-priority');
    if (!titleEl || !descEl || !catEl || !priEl) return;
    var title = titleEl.value.trim();
    var description = descEl.value.trim();
    var category = catEl.value;
    var priority = priEl.value;
    clearFieldErrors(['ticket-title', 'ticket-description', 'ticket-category', 'ticket-priority'], 'ticket-form-error');
    var invalid = false;
    if (!title) { fieldError('ticket-title', '标题不能为空'); invalid = true; }
    else if (title.length > 120) { fieldError('ticket-title', '标题不能超过 120 个字符'); invalid = true; }
    if (description.length < 10) { fieldError('ticket-description', '问题描述至少 10 个字符'); invalid = true; }
    else if (description.length > 4000) { fieldError('ticket-description', '问题描述不能超过 4000 个字符'); invalid = true; }
    if (CATEGORIES.indexOf(category) < 0) { fieldError('ticket-category', '请选择有效的工单分类'); invalid = true; }
    if (PRIORITY_ORDER.indexOf(priority) < 0) { fieldError('ticket-priority', '请选择有效的优先级'); invalid = true; }
    if (invalid) {
      var firstBad = document.querySelector('#ticket-form [aria-invalid="true"]');
      if (firstBad) firstBad.focus();
      return;
    }
    var submit = byId('ticket-submit');
    setBusy(submit, true, '提交中…');
    api('POST', '/api/tickets', { title: title, description: description, category: category, priority: priority }).then(function (res) {
      setBusy(submit, false, '提交工单');
      if (!res.ok) {
        applyFieldErrors(res.error, 'ticket-form-error', {
          title: 'ticket-title', description: 'ticket-description',
          category: 'ticket-category', priority: 'ticket-priority'
        });
        return;
      }
      var ticket = res.data && res.data.ticket;
      showToast('工单已提交，工单号 ' + (ticket ? ticket.code : ''));
      if (ticket && ticket.code) navigate('#/tickets/' + encodeURIComponent(ticket.code));
      else navigate('#/my-tickets');
    });
  }

  /* ==================== 工单详情 ==================== */
  function detailSkeleton() {
    return '<section class="page" id="ticket-detail" data-state="loading" aria-busy="true">' +
      '<p class="crumbs"><a href="' + escapeHtml(backHash()) + '">← 返回列表</a></p>' +
      '<div class="list-region">' +
      '<p class="state-text" role="status">加载中…</p>' +
      '<div class="skeleton-row"><span class="skeleton skeleton--w1"></span>' +
      '<span class="skeleton skeleton--w2"></span><span class="skeleton skeleton--w3"></span></div>' +
      '<div class="skeleton-row"><span class="skeleton skeleton--block"></span></div>' +
      '</div>' +
      '</section>';
  }

  function loadDetail(code) {
    state.detail.code = code;
    mount(detailSkeleton());
    api('GET', '/api/tickets/' + encodeURIComponent(code)).then(function (res) {
      if (state.detail.code !== code) return;
      if (res.ok) { hideErrorBanner(); renderDetail(res.data || {}); return; }
      if (res.status === 403) {
        renderForbidden('你没有权限查看该工单，工单内容不会展示。', '仅工单提交人与支持团队可以查看工单内容。');
        return;
      }
      renderDetailError(res);
    });
  }

  function renderDetailError(res) {
    var message = (res && res.error && res.error.message) || '工单加载失败，请稍后重试';
    mount('<section class="page" id="ticket-detail" data-state="error">' +
      '<p class="crumbs"><a href="' + escapeHtml(backHash()) + '">← 返回列表</a></p>' +
      '<div class="list-region state-block state-block--error">' +
      '<p>' + escapeHtml(message) + '</p>' +
      '<button type="button" class="btn btn--primary" data-action="retry-detail">重试</button>' +
      '</div>' +
      '</section>');
  }

  function renderForbidden(message, hint) {
    var home = HOME_BY_ROLE[(state.user && state.user.role) || 'employee'] || '#/my-tickets';
    mount('<section class="page" id="forbidden" data-state="ready">' +
      '<div class="card state-block">' +
      '<h1>无权限访问</h1>' +
      '<p>' + escapeHtml(message) + '</p>' +
      (hint ? '<p class="hint">' + escapeHtml(hint) + '</p>' : '') +
      '<a class="btn btn--primary" href="' + escapeHtml(home) + '">返回我的首页</a>' +
      '</div>' +
      '</section>');
  }

  function metaRow(label, value) {
    var text = (value === null || value === undefined || value === '') ? '—' : String(value);
    return '<div><dt>' + escapeHtml(label) + '</dt><dd>' + escapeHtml(text) + '</dd></div>';
  }

  function slaRow(label, value) {
    return '<div class="sla-box__row"><span>' + escapeHtml(label) + '</span><span>' + value + '</span></div>';
  }

  function slaBoxHtml(ticket) {
    var sla = ticket.sla || {};
    var remaining = sla.remaining_seconds;
    var remainingText = (remaining === null || remaining === undefined)
      ? '不适用（已解决或已关闭的工单不计入 SLA）'
      : (remaining < 0 ? '已超期 ' + formatDuration(remaining) : '剩余 ' + formatDuration(remaining));
    return '<div class="sla-box">' +
      slaRow('首次响应截止', escapeHtml(formatTime(sla.response_due))) +
      slaRow('解决截止', escapeHtml(formatTime(sla.resolve_due))) +
      slaRow('当前活跃截止', sla.active_deadline ? escapeHtml(formatTime(sla.active_deadline)) : '不适用') +
      slaRow('剩余时间', escapeHtml(remainingText)) +
      slaRow('SLA 风险', slaPill(sla)) +
      '</div>';
  }

  function detailActionsHtml(ticket, isRequester) {
    var staff = isStaff();
    var parts = [];
    if (staff && ticket.status === 'new') {
      parts.push('<button type="button" id="action-claim" class="btn btn--primary btn--sm" data-action="claim" data-code="' +
        escapeHtml(ticket.code) + '">受理工单</button>');
    }
    if (staff && ticket.status === 'in_progress') {
      parts.push('<button type="button" id="action-resolve" class="btn btn--primary btn--sm" data-action="resolve" data-code="' +
        escapeHtml(ticket.code) + '">解决工单</button>');
    }
    if (staff && ticket.status !== 'closed') {
      parts.push('<button type="button" id="action-priority" class="btn btn--ghost btn--sm" data-action="priority" data-code="' +
        escapeHtml(ticket.code) + '">调整优先级</button>');
      parts.push('<button type="button" id="action-assign" class="btn btn--ghost btn--sm" data-action="assign" data-code="' +
        escapeHtml(ticket.code) + '">指派受理人</button>');
    }
    if (isRequester && ticket.status === 'resolved') {
      parts.push('<button type="button" id="action-close" class="btn btn--primary btn--sm" data-action="close" data-code="' +
        escapeHtml(ticket.code) + '">确认已解决</button>');
      parts.push('<button type="button" id="action-reopen" class="btn btn--ghost btn--sm" data-action="reopen" data-code="' +
        escapeHtml(ticket.code) + '">仍有问题</button>');
    }
    return parts.join('');
  }

  function eventDetailText(ev) {
    var from = ev.from_value;
    var to = ev.to_value;
    if (ev.action === 'priority_changed') {
      var fromLabel = PRIORITY_LABELS[from] || from;
      var toLabel = PRIORITY_LABELS[to] || to;
      if (fromLabel || toLabel) return (fromLabel || '—') + ' → ' + (toLabel || '—');
      return '';
    }
    if (from && to) return String(from) + ' → ' + String(to);
    if (to) return String(to);
    if (from) return String(from);
    return ev.note ? String(ev.note) : '';
  }

  function eventsHtml(events) {
    if (!events.length) return '<li class="state-text">暂无活动记录</li>';
    return events.map(function (ev) {
      var internal = ev.visibility === 'internal';
      var label = EVENT_LABELS[ev.action] || ev.action;
      var detail = eventDetailText(ev);
      return '<li class="timeline__item' + (internal ? ' timeline__item--internal' : '') + '">' +
        '<span class="timeline__time">' + escapeHtml(formatTime(ev.created_at)) + '</span>' +
        '<div class="timeline__body">' +
        '<span class="timeline__actor">' + escapeHtml(ev.actor ? ev.actor.display_name : '系统') + '</span> ' +
        '<span class="timeline__action">' + escapeHtml(label) + '</span>' +
        (internal ? ' <span class="badge badge--internal">内部备注</span>' : '') +
        (detail ? '<div class="timeline__note">' + escapeMultiline(detail) + '</div>' : '') +
        '</div>' +
        '</li>';
    }).join('');
  }

  function commentsHtml(comments) {
    if (!comments.length) return '<p class="state-text">暂无评论，欢迎补充进展。</p>';
    return comments.map(function (comment) {
      var internal = comment.is_internal === true;
      return '<article class="comment' + (internal ? ' comment--internal' : '') + '">' +
        '<div class="comment__head">' +
        '<span class="comment__author">' + escapeHtml(comment.author ? comment.author.display_name : '未知用户') + '</span>' +
        '<span>' + escapeHtml(ROLE_LABELS[comment.author ? comment.author.role : ''] || '') + '</span>' +
        '<span class="mono">' + escapeHtml(formatTime(comment.created_at)) + '</span>' +
        (internal ? '<span class="badge badge--internal">内部备注</span>' : '') +
        '</div>' +
        '<p class="comment__body">' + escapeMultiline(comment.body) + '</p>' +
        '</article>';
    }).join('');
  }

  function commentFormHtml(closed) {
    if (closed) return '<p class="readonly-note">工单已关闭，仅可查看，无法再发表评论。</p>';
    return '<form id="comment-form" class="form" novalidate>' +
      '<div class="field"><label for="comment-body">发表评论</label>' +
      '<textarea id="comment-body" name="body" rows="3" maxlength="2000" aria-describedby="comment-body-error"></textarea>' +
      '<p class="field-error" id="comment-body-error" role="alert" hidden></p></div>' +
      (isStaff() ? '<label class="checkbox" for="comment-internal">' +
        '<input type="checkbox" id="comment-internal" name="is_internal">' +
        '<span>内部备注（仅支持团队可见，提交人不会看到）</span></label>' : '') +
      '<p class="form-error" id="comment-error" role="alert" hidden></p>' +
      '<div class="form__actions">' +
      '<button type="submit" id="comment-submit" class="btn btn--primary">发表评论</button>' +
      '</div>' +
      '</form>';
  }

  function renderDetail(data) {
    var ticket = data.ticket || {};
    var events = data.events || [];
    var comments = data.comments || [];
    var closed = ticket.status === 'closed';
    var isRequester = !!(state.user && ticket.requester && ticket.requester.id === state.user.id);
    var actions = detailActionsHtml(ticket, isRequester);
    var resolution = ticket.resolution_note
      ? '<div class="readonly-note"><strong>解决说明：</strong>' + escapeMultiline(ticket.resolution_note) + '</div>'
      : '';
    var html = '<section class="page" id="ticket-detail" data-state="ready">' +
      '<p class="crumbs"><a href="' + escapeHtml(backHash()) + '">← 返回列表</a></p>' +
      '<div class="detail">' +
      '<div class="detail__head">' +
      '<h1 class="detail__title">' + escapeHtml(ticket.title) + '</h1>' +
      '<div class="badges">' +
      '<span class="mono" id="detail-code">' + escapeHtml(ticket.code) + '</span>' +
      '<span id="detail-status">' + statusBadge(ticket.status) + '</span>' +
      '<span id="detail-priority">' + priorityBadge(ticket.priority) + '</span>' +
      '<span id="detail-sla">' + slaPill(ticket.sla) + '</span>' +
      '<span class="hint" id="detail-assignee">受理人：' +
      escapeHtml(ticket.assignee ? ticket.assignee.display_name : '待受理') + '</span>' +
      '</div>' +
      '</div>' +
      '<div class="detail__grid">' +
      '<div class="card form">' +
      '<h2 class="section-title">问题描述</h2>' +
      '<p class="prose">' + escapeMultiline(ticket.description || '') + '</p>' +
      resolution +
      '<dl class="meta-grid">' +
      metaRow('提交人', ticket.requester ? ticket.requester.display_name : '—') +
      metaRow('分类', ticket.category) +
      metaRow('创建时间', formatTime(ticket.created_at)) +
      metaRow('最近更新', formatTime(ticket.updated_at)) +
      metaRow('首次响应', ticket.first_response_at ? formatTime(ticket.first_response_at) : '尚未响应') +
      metaRow('解决时间', ticket.resolved_at ? formatTime(ticket.resolved_at) : '未解决') +
      metaRow('关闭时间', ticket.closed_at ? formatTime(ticket.closed_at) : '未关闭') +
      '</dl>' +
      '</div>' +
      '<div class="card form">' +
      '<h2 class="section-title">SLA 与状态操作</h2>' +
      slaBoxHtml(ticket) +
      (actions ? '<div class="action-bar" id="detail-actions">' + actions + '</div>' : '') +
      (closed ? '<p class="readonly-note">工单已关闭，仅可查看。</p>' : '') +
      '</div>' +
      '</div>' +
      '<div class="detail__grid2">' +
      '<div class="card form">' +
      '<h2 class="section-title">活动历史</h2>' +
      '<ol class="timeline" id="event-list">' + eventsHtml(events) + '</ol>' +
      '</div>' +
      '<div class="card form">' +
      '<h2 class="section-title">评论交流</h2>' +
      '<div class="comment-list" id="comment-list">' + commentsHtml(comments) + '</div>' +
      commentFormHtml(closed) +
      '</div>' +
      '</div>' +
      '</div>' +
      '</section>';
    mount(html);
    state.detail.data = data;
  }

  function onSubmitComment(ev) {
    ev.preventDefault();
    var code = state.detail.code;
    var bodyEl = byId('comment-body');
    if (!code || !bodyEl) return;
    var body = bodyEl.value.trim();
    var internalEl = byId('comment-internal');
    var isInternal = !!(internalEl && internalEl.checked && isStaff());
    clearFieldErrors(['comment-body'], 'comment-error');
    if (!body) { fieldError('comment-body', '评论内容不能为空'); bodyEl.focus(); return; }
    if (body.length > 2000) { fieldError('comment-body', '评论内容不能超过 2000 个字符'); bodyEl.focus(); return; }
    var submit = byId('comment-submit');
    setBusy(submit, true, '提交中…');
    api('POST', '/api/tickets/' + encodeURIComponent(code) + '/comments', { body: body, is_internal: isInternal })
      .then(function (res) {
        setBusy(submit, false, '发表评论');
        if (!res.ok) {
          if (res.status === 409) {
            var msg = (res.error && res.error.message) || '工单已关闭，无法评论';
            showErrorBanner(msg);
            loadDetail(code);
            return;
          }
          applyFieldErrors(res.error, 'comment-error', { body: 'comment-body' });
          return;
        }
        hideErrorBanner();
        showToast(isInternal ? '内部备注已添加（仅支持团队可见）' : '评论已发表');
        loadDetail(code);
      });
  }

  /* ==================== 概览仪表盘 ==================== */
  function metricCard(metric, label, value, drill, note, tone) {
    var attrs = ' class="metric-card" data-metric="' + escapeHtml(metric) + '" data-drill="' + escapeHtml(drill) + '"';
    if (tone) attrs += ' data-tone="' + escapeHtml(tone) + '"';
    return '<a' + attrs + ' href="' + escapeHtml(drill) + '">' +
      '<span class="metric-card__label">' + escapeHtml(label) + '</span>' +
      '<span class="metric-card__value">' + escapeHtml(bytesText(value)) + '</span>' +
      (note ? '<span class="metric-card__note">' + escapeHtml(note) + '</span>' : '') +
      '<span class="metric-card__cta">查看工单 →</span>' +
      '</a>';
  }

  function staticCard(label, value, note) {
    return '<div class="metric-card">' +
      '<span class="metric-card__label">' + escapeHtml(label) + '</span>' +
      '<span class="metric-card__value">' + escapeHtml(value) + '</span>' +
      (note ? '<span class="metric-card__note">' + escapeHtml(note) + '</span>' : '') +
      '</div>';
  }

  function countOf(bucket, key) {
    var value = bucket && typeof bucket[key] === 'number' ? bucket[key] : 0;
    return value;
  }

  function overviewCardsHtml(metrics) {
    var cards = [];
    cards.push(metricCard('open_total', '未关闭工单', metrics.open_total, '#/workbench?status=open', 'status ≠ closed', ''));
    cards.push(metricCard('closed_total', '已关闭工单', metrics.closed_total, '#/workbench?status=closed', '只读终态', ''));
    cards.push(metricCard('sla_breached', 'SLA 超期', metrics.sla_breached, '#/workbench?status=open&sla=breached', '仅未关闭工单参与', 'danger'));
    cards.push(metricCard('sla_near', 'SLA 临近', metrics.sla_near, '#/workbench?status=open&sla=near', '剩余时间不足 25%', 'warning'));
    ['new', 'in_progress', 'resolved'].forEach(function (status) {
      cards.push(metricCard('by_status.' + status, '状态 · ' + STATUS_LABELS[status],
        countOf(metrics.by_status, status), '#/workbench?status=' + status, '未关闭口径', ''));
    });
    PRIORITY_ORDER.forEach(function (priority) {
      cards.push(metricCard('by_priority.' + priority, '优先级 · ' + PRIORITY_LABELS[priority],
        countOf(metrics.by_priority, priority), '#/workbench?status=open&priority=' + priority, '未关闭口径', ''));
    });
    CATEGORIES.forEach(function (category) {
      cards.push(metricCard('by_category.' + category, '分类 · ' + category,
        countOf(metrics.by_category, category),
        '#/workbench?status=open&category=' + encodeURIComponent(category), '未关闭口径', ''));
    });
    cards.push(staticCard('平均解决时长（小时）', Number(metrics.avg_resolve_hours || 0).toFixed(2),
      '样本 ' + countOf(metrics, 'resolved_sample') + ' 张已解决工单'));
    return '<div class="overview-grid" id="overview-cards">' + cards.join('') + '</div>';
  }

  function dailySectionHtml(daily) {
    var rows = Array.isArray(daily) ? daily : [];
    if (!rows.length) {
      return '<section class="overview-section"><h2 class="section-title">最近 7 天创建与解决</h2>' +
        '<div class="card"><p class="state-text">暂无趋势数据</p></div></section>';
    }
    var max = 1;
    rows.forEach(function (row) {
      max = Math.max(max, Number(row.created) || 0, Number(row.resolved) || 0);
    });
    var cols = rows.map(function (row) {
      var created = Number(row.created) || 0;
      var resolved = Number(row.resolved) || 0;
      var createdHeight = Math.round((created / max) * 100);
      var resolvedHeight = Math.round((resolved / max) * 100);
      var date = String(row.date || '');
      return '<div class="daily-col">' +
        '<span class="daily-bars" role="img" aria-label="' + escapeHtml(date + ' 新建 ' + created + ' 张，解决 ' + resolved + ' 张') + '">' +
        '<span class="daily-bar daily-bar--created" style="height:' + createdHeight + '%"></span>' +
        '<span class="daily-bar daily-bar--resolved" style="height:' + resolvedHeight + '%"></span>' +
        '</span>' +
        '<span class="daily-label">' + escapeHtml(date.slice(5)) + '</span>' +
        '</div>';
    }).join('');
    var table = rows.map(function (row) {
      return '<tr><td>' + escapeHtml(String(row.date || '')) + '</td>' +
        '<td class="num">' + escapeHtml(bytesText(row.created)) + '</td>' +
        '<td class="num">' + escapeHtml(bytesText(row.resolved)) + '</td></tr>';
    }).join('');
    return '<section class="overview-section">' +
      '<h2 class="section-title">最近 7 天创建与解决</h2>' +
      '<div class="card form">' +
      '<div class="legend">' +
      '<span class="legend__item"><span class="legend__swatch daily-bar--created" aria-hidden="true"></span>新建</span>' +
      '<span class="legend__item"><span class="legend__swatch daily-bar--resolved" aria-hidden="true"></span>解决</span>' +
      '</div>' +
      '<div class="daily-chart" id="overview-daily">' + cols + '</div>' +
      '<table class="data-table"><caption class="sr-only">最近 7 天每日新建与解决数量（UTC 日期）</caption>' +
      '<thead><tr><th scope="col">日期</th><th scope="col" class="num">新建</th><th scope="col" class="num">解决</th></tr></thead>' +
      '<tbody>' + table + '</tbody></table>' +
      '</div>' +
      '</section>';
  }

  function renderOverviewShell() {
    mount('<section class="page">' +
      '<div class="page-head">' +
      '<div><h1>队列概览</h1>' +
      '<div class="page-head__meta"><span id="overview-meta" class="hint">加载中…</span></div></div>' +
      '<div class="page-head__actions"><a class="btn btn--ghost btn--sm" href="#/workbench?status=open">打开支持工作台</a></div>' +
      '</div>' +
      '<div class="overview-body" id="overview-body" data-state="loading" aria-busy="true">' +
      '<p class="state-text" role="status">加载中…</p></div>' +
      '</section>');
    loadOverview();
  }

  function loadOverview() {
    var host = byId('overview-body');
    if (host) {
      host.setAttribute('data-state', 'loading');
      host.setAttribute('aria-busy', 'true');
      host.innerHTML = '<p class="state-text" role="status">加载中…</p>';
    }
    api('GET', '/api/metrics/overview?days=7').then(function (res) {
      var body = byId('overview-body');
      if (!body) return;
      if (!res.ok) {
        body.setAttribute('data-state', 'error');
        body.setAttribute('aria-busy', 'false');
        body.innerHTML = '<div class="list-region state-block state-block--error">' +
          '<p>' + escapeHtml((res.error && res.error.message) || '概览加载失败，请重试') + '</p>' +
          '<button type="button" class="btn btn--primary" data-action="retry-overview">重试</button>' +
          '</div>';
        return;
      }
      var metrics = res.data || {};
      var meta = byId('overview-meta');
      if (meta) meta.textContent = '统计口径 status ≠ closed · 生成于 ' + formatTime(metrics.generated_at);
      body.setAttribute('data-state', 'ready');
      body.setAttribute('aria-busy', 'false');
      body.innerHTML = overviewCardsHtml(metrics) + dailySectionHtml(metrics.daily);
    });
  }

  /* ==================== 浮层（role=dialog + aria-modal + 焦点循环） ==================== */
  function closeDialog(skipFocus) {
    if (!state.dialog) return;
    var current = state.dialog;
    state.dialog = null;
    if (current.overlay && current.overlay.parentNode) current.overlay.parentNode.removeChild(current.overlay);
    if (!skipFocus && current.trigger && typeof current.trigger.focus === 'function' && document.contains(current.trigger)) {
      current.trigger.focus();
    }
  }

  function openDialog(opts) {
    closeDialog(true);
    var overlay = document.createElement('div');
    overlay.className = 'overlay';
    overlay.innerHTML = '<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="dialog-title" tabindex="-1">' +
      '<h2 class="dialog__title" id="dialog-title">' + escapeHtml(opts.title) + '</h2>' +
      (opts.description ? '<p class="hint">' + escapeHtml(opts.description) + '</p>' : '') +
      '<form class="form" id="dialog-form" novalidate>' + (opts.bodyHtml || '') +
      '<p class="form-error" id="dialog-error" role="alert" hidden></p>' +
      '</form>' +
      '<div class="dialog__actions">' +
      '<button type="button" class="btn btn--ghost" data-dialog-close>取消</button>' +
      '<button type="submit" form="dialog-form" id="dialog-submit" class="btn ' +
      (opts.tone === 'danger' ? 'btn--accent' : 'btn--primary') + '">' + escapeHtml(opts.submitLabel || '确定') + '</button>' +
      '</div>' +
      '</div>';
    document.body.appendChild(overlay);
    var dialog = overlay.querySelector('[role="dialog"]');
    state.dialog = { overlay: overlay, trigger: opts.trigger || null, dialog: dialog };
    var form = overlay.querySelector('#dialog-form');
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var values = {};
      Array.prototype.forEach.call(form.elements, function (field) {
        if (!field.name) return;
        values[field.name] = field.type === 'checkbox' ? field.checked : field.value;
      });
      var errorEl = overlay.querySelector('#dialog-error');
      errorEl.hidden = true;
      if (opts.validate) {
        var problem = opts.validate(values);
        if (problem) { errorEl.textContent = problem; errorEl.hidden = false; return; }
      }
      var submitBtn = overlay.querySelector('#dialog-submit');
      setBusy(submitBtn, true, '提交中…');
      Promise.resolve(opts.onSubmit(values)).then(function (result) {
        setBusy(submitBtn, false, opts.submitLabel || '确定');
        if (result && result.ok === false) {
          errorEl.textContent = (result.error && result.error.message) || '操作失败，请重试';
          errorEl.hidden = false;
          return;
        }
        closeDialog();
      }, function () {
        setBusy(submitBtn, false, opts.submitLabel || '确定');
        errorEl.textContent = '操作失败，请稍后重试';
        errorEl.hidden = false;
      });
    });
    var focusTarget = overlay.querySelector('input, select, textarea') || overlay.querySelector('#dialog-submit') || dialog;
    if (focusTarget && typeof focusTarget.focus === 'function') focusTarget.focus();
  }

  function onKeyDown(ev) {
    if (!state.dialog) return;
    if (ev.key === 'Escape') {
      ev.preventDefault();
      closeDialog();
      return;
    }
    if (ev.key !== 'Tab') return;
    var dialog = state.dialog.dialog;
    if (!dialog) return;
    var focusable = dialog.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
    var list = Array.prototype.filter.call(focusable, function (node) { return !node.disabled && node.offsetParent !== null; });
    if (!list.length) return;
    var first = list[0];
    var last = list[list.length - 1];
    if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
    else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
  }

  function priorityDialog(code, trigger) {
    openDialog({
      title: '调整优先级',
      description: '修改优先级会按新目标从创建时间重新计算首次响应与解决截止时间。',
      trigger: trigger,
      submitLabel: '保存优先级',
      bodyHtml: '<div class="field"><label for="dialog-priority">优先级</label>' +
        '<select id="dialog-priority" name="priority">' +
        optionsHtml(PRIORITY_ORDER.map(function (p) { return [p, PRIORITY_LABELS[p]]; }), 'medium') +
        '</select></div>',
      onSubmit: function (values) {
        return api('POST', '/api/tickets/' + encodeURIComponent(code) + '/priority', { priority: values.priority })
          .then(function (res) {
            if (!res.ok) return res;
            hideErrorBanner();
            showToast('工单 ' + code + ' 的优先级已更新');
            afterMutation(code);
            return res;
          });
      }
    });
  }

  function assignDialog(code, trigger) {
    var pending = state.staff ? Promise.resolve(state.staff) : api('GET', '/api/users').then(function (res) {
      if (!res.ok) { showErrorBanner((res.error && res.error.message) || '无法加载受理人列表'); return null; }
      state.staff = (res.data && res.data.items) || [];
      return state.staff;
    });
    pending.then(function (staff) {
      if (!staff) return;
      var options = '<option value="">取消指派（回到队列）</option>' + staff.map(function (user) {
        return '<option value="' + escapeHtml(user.id) + '">' +
          escapeHtml(user.display_name + '（' + (ROLE_LABELS[user.role] || user.role) + '）') + '</option>';
      }).join('');
      openDialog({
        title: '指派受理人',
        description: '只能指派给支持工程师或服务台负责人。',
        trigger: trigger,
        submitLabel: '保存指派',
        bodyHtml: '<div class="field"><label for="dialog-assignee">受理人</label>' +
          '<select id="dialog-assignee" name="assignee_id">' + options + '</select></div>',
        onSubmit: function (values) {
          var payload = { assignee_id: values.assignee_id ? parseInt(values.assignee_id, 10) : null };
          return api('POST', '/api/tickets/' + encodeURIComponent(code) + '/assign', payload).then(function (res) {
            if (!res.ok) return res;
            hideErrorBanner();
            showToast(payload.assignee_id ? '工单 ' + code + ' 已指派' : '工单 ' + code + ' 已取消指派');
            afterMutation(code);
            return res;
          });
        }
      });
    });
  }

  function resolveDialog(code, trigger) {
    openDialog({
      title: '解决工单',
      description: '说明解决方式，提交人工单提交人可见。',
      trigger: trigger,
      submitLabel: '解决工单',
      bodyHtml: '<div class="field"><label for="dialog-resolution">解决说明（至少 5 个字符）</label>' +
        '<textarea id="dialog-resolution" name="resolution_note" rows="4" maxlength="2000"></textarea></div>',
      validate: function (values) {
        return values.resolution_note.strip ? '' : (String(values.resolution_note || '').trim().length < 5 ? '解决说明至少 5 个字符' : '');
      },
      onSubmit: function (values) {
        return api('POST', '/api/tickets/' + encodeURIComponent(code) + '/resolve',
          { resolution_note: String(values.resolution_note || '').trim() }).then(function (res) {
          if (!res.ok) return res;
          hideErrorBanner();
          showToast('工单 ' + code + ' 已解决，等待提交人确认');
          afterMutation(code);
          return res;
        });
      }
    });
  }

  function reopenDialog(code, trigger) {
    openDialog({
      title: '重新打开工单',
      description: '请说明问题为何仍未解决；工单会回到处理中并保留原受理人。',
      trigger: trigger,
      submitLabel: '仍有问题，重新打开',
      bodyHtml: '<div class="field"><label for="dialog-reason">重开原因（至少 5 个字符）</label>' +
        '<textarea id="dialog-reason" name="reason" rows="4" maxlength="2000"></textarea></div>',
      validate: function (values) {
        return String(values.reason || '').trim().length < 5 ? '重开原因至少 5 个字符' : '';
      },
      onSubmit: function (values) {
        return api('POST', '/api/tickets/' + encodeURIComponent(code) + '/reopen',
          { reason: String(values.reason || '').trim() }).then(function (res) {
          if (!res.ok) return res;
          hideErrorBanner();
          showToast('工单 ' + code + ' 已重新打开');
          afterMutation(code);
          return res;
        });
      }
    });
  }

  function closeDialogConfirm(code, trigger) {
    openDialog({
      title: '确认已解决并关闭工单',
      description: '关闭后工单为只读终态：不能再评论、改优先级或重新流转。',
      trigger: trigger,
      submitLabel: '确认已解决',
      tone: 'danger',
      bodyHtml: '<p class="hint">如果问题仍未解决，请改用「仍有问题」重新打开工单。</p>',
      onSubmit: function () {
        return api('POST', '/api/tickets/' + encodeURIComponent(code) + '/close').then(function (res) {
          if (!res.ok) return res;
          hideErrorBanner();
          showToast('工单 ' + code + ' 已关闭');
          afterMutation(code);
          return res;
        });
      }
    });
  }

  /* ==================== 状态动作 ==================== */
  function afterMutation(code) {
    var route = parseHash();
    if (route.view === 'detail' && route.code === code) { loadDetail(code); return; }
    if (route.view === 'mine' || route.view === 'workbench') { loadList(); return; }
    if (route.view === 'overview') { loadOverview(); return; }
  }

  function refreshCurrentView() {
    var route = parseHash();
    if (route.view === 'detail' && route.code) { loadDetail(route.code); return; }
    if (route.view === 'mine' || route.view === 'workbench') { loadList(); return; }
    if (route.view === 'overview') { loadOverview(); return; }
    render();
  }

  function doClaim(code, trigger) {
    setBusy(trigger, true, '受理中…');
    api('POST', '/api/tickets/' + encodeURIComponent(code) + '/claim').then(function (res) {
      setBusy(trigger, false, '受理');
      if (!res.ok) {
        var message = (res.error && res.error.message) || '受理失败，请重试';
        showErrorBanner(message, function () { doClaim(code, null); });
        refreshCurrentView();
        return;
      }
      hideErrorBanner();
      showToast('工单 ' + code + ' 已受理');
      afterMutation(code);
    });
  }

  function activeCode(node) {
    if (node && node.getAttribute('data-code')) return node.getAttribute('data-code');
    if (state.detail && state.detail.code) return state.detail.code;
    return '';
  }

  function onDocumentClick(ev) {
    var node = ev.target && ev.target.closest ? ev.target.closest('[data-action], [data-dialog-close]') : null;
    if (!node) return;
    if (node.hasAttribute('data-dialog-close')) { closeDialog(); return; }
    var action = node.getAttribute('data-action');
    if (!action || action === 'open-ticket') return;
    var code = activeCode(node);
    switch (action) {
      case 'claim': doClaim(code, node); break;
      case 'priority': priorityDialog(code, node); break;
      case 'assign': assignDialog(code, node); break;
      case 'resolve': resolveDialog(code, node); break;
      case 'reopen': reopenDialog(code, node); break;
      case 'close': closeDialogConfirm(code, node); break;
      case 'page-prev': gotoPage(-1); break;
      case 'page-next': gotoPage(1); break;
      case 'clear-filters': clearFilters(); break;
      case 'retry-list': loadList(); break;
      case 'retry-overview': loadOverview(); break;
      case 'retry-detail': if (state.detail.code) loadDetail(state.detail.code); break;
      case 'retry-demo': loadDemoAccounts(); break;
      case 'fill-login': fillLogin(node); break;
      case 'scope-all': setScope(''); break;
      case 'scope-mine': setScope('me'); break;
      default: break;
    }
  }

  function onDocumentSubmit(ev) {
    var form = ev.target;
    if (!form || !form.id) return;
    if (form.id === 'login-form') onSubmitLogin(ev);
    else if (form.id === 'filters') onSubmitFilters(ev);
    else if (form.id === 'ticket-form') onSubmitTicket(ev);
    else if (form.id === 'comment-form') onSubmitComment(ev);
  }

  /* ==================== 路由分发 ==================== */
  function render() {
    if (!state.booted) return;
    var route = parseHash();
    if (!state.user) {
      if (route.view === 'login') { renderLogin(); return; }
      if (normalizeHash(location.hash) !== '/login') { location.hash = '#/login'; return; }
      renderLogin();
      return;
    }
    if (route.view === 'login' || route.view === 'root') {
      var home = HOME_BY_ROLE[state.user.role] || '#/my-tickets';
      if (normalizeHash(location.hash) === normalizeHash(home)) render();
      else location.hash = home;
      return;
    }
    hideErrorBanner();
    if (route.view === 'mine' || route.view === 'workbench') {
      if (route.view === 'workbench' && !isStaff()) {
        setActiveNav(null);
        renderForbidden('当前账号没有访问支持工作台的权限。', '支持工作台仅对支持工程师与服务台负责人开放。');
        return;
      }
      var kind = route.view === 'mine' ? 'mine' : 'workbench';
      state.list.kind = kind;
      state.list.query = normalizeListQuery(kind, route.query);
      state.detail = { code: null, data: null };
      if (state.list.shellKind !== kind) { renderListShell(kind); state.list.shellKind = kind; }
      syncFilterInputs(kind, state.list.query);
      setActiveNav(kind);
      loadList();
      return;
    }
    if (route.view === 'new') {
      state.detail = { code: null, data: null };
      renderNewTicket();
      return;
    }
    if (route.view === 'detail') {
      setActiveNav(null);
      loadDetail(route.code);
      return;
    }
    if (route.view === 'overview') {
      if (state.user.role !== 'manager') {
        setActiveNav(null);
        renderForbidden('当前账号没有访问队列概览的权限。', '队列概览仅对服务台负责人开放。');
        return;
      }
      state.detail = { code: null, data: null };
      setActiveNav('overview');
      renderOverviewShell();
      return;
    }
    location.hash = HOME_BY_ROLE[state.user.role] || '#/my-tickets';
  }

  /* ==================== 启动 ==================== */
  function boot() {
    document.addEventListener('click', onDocumentClick);
    document.addEventListener('submit', onDocumentSubmit);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('hashchange', function () { render(); });
    var logout = byId('logout-btn');
    if (logout) logout.addEventListener('click', onLogout);
    var bannerClose = byId('error-banner-close');
    if (bannerClose) bannerClose.addEventListener('click', hideErrorBanner);
    var bannerRetry = byId('error-banner-retry');
    if (bannerRetry) bannerRetry.addEventListener('click', function () {
      var retry = state.bannerRetry;
      hideErrorBanner();
      if (typeof retry === 'function') retry();
      else refreshCurrentView();
    });
    applyRoleNav();
    api('GET', '/api/auth/me').then(function (res) {
      state.booted = true;
      if (res.ok && res.data && res.data.user) {
        state.user = res.data.user;
        applyRoleNav();
        render();
        return;
      }
      state.user = null;
      applyRoleNav();
      if (normalizeHash(location.hash) !== '/login') location.hash = '#/login';
      else render();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();

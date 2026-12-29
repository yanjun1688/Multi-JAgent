/* DeskFlow frontend — dependency-free SPA for the internal IT service desk. */
(() => {
  'use strict';

  const API_ROOT = '/api';
  const CURRENT_USER = '陈予安';

  const PRIORITY_META = {
    urgent: { label: '紧急', rank: 0 },
    high: { label: '高', rank: 1 },
    medium: { label: '中', rank: 2 },
    low: { label: '低', rank: 3 },
  };

  const CATEGORY_META = {
    account: { label: '账号与权限' },
    hardware: { label: '设备与硬件' },
    network: { label: '网络与连接' },
    software: { label: '软件与应用' },
    other: { label: '其他' },
  };

  const STATUS_META = {
    open: { label: '待处理', next: 'in_progress', action: '开始处理', actionIcon: 'arrow-right' },
    in_progress: { label: '处理中', next: 'resolved', action: '标记为已解决', actionIcon: 'check' },
    resolved: { label: '已解决', next: 'open', action: '重新打开工单', actionIcon: 'refresh' },
  };

  const ASSIGNEES = ['待分配', '林哲', '周淼', '许宁'];
  const STATUS_ORDER = ['open', 'in_progress', 'resolved'];
  const PRIORITY_ORDER = ['urgent', 'high', 'medium', 'low'];

  const ICON_PATHS = {
    grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    inbox: '<path d="M4 5.5h16v13H4z"/><path d="M4 14h4l2 3h4l2-3h4"/><path d="M8 9h8"/>',
    ticket: '<path d="M4 8a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v3a2 2 0 0 0 0 4v3a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-3a2 2 0 0 0 0-4V8Z"/><path d="M14.5 9v2M14.5 15v2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    x: '<path d="m6 6 12 12M18 6 6 18"/>',
    'arrow-up-right': '<path d="M7 17 17 7M8 7h9v9"/>',
    'arrow-right': '<path d="M5 12h14M13 6l6 6-6 6"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    check: '<path d="m5 12.5 4.3 4.3L19 7"/>',
    'check-circle': '<circle cx="12" cy="12" r="8.5"/><path d="m8 12.2 2.8 2.8L16.2 9.6"/>',
    'alert-triangle': '<path d="M12 4 3.5 19h17L12 4Z"/><path d="M12 9.5v4.2M12 16.6v.2"/>',
    'alert-circle': '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.8v4.8M12 16.1v.2"/>',
    user: '<circle cx="12" cy="8.2" r="3.5"/><path d="M5 20c.7-3.6 3.4-5.5 7-5.5s6.3 1.9 7 5.5"/>',
    users: '<circle cx="9" cy="8.5" r="3.2"/><path d="M2.8 19c.6-3.1 2.9-4.8 6.2-4.8s5.6 1.7 6.2 4.8"/><path d="M16 5.5a3.1 3.1 0 0 1 0 6M18 14.5c1.8.5 2.9 1.9 3.3 4.5"/>',
    send: '<path d="m21 3-7.1 18-3.4-7.4L3 10.1 21 3Z"/><path d="M10.5 13.6 21 3"/>',
    filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
    shield: '<path d="M12 3 5 6v5.5c0 4.2 2.7 7.2 7 9.5 4.3-2.3 7-5.3 7-9.5V6l-7-3Z"/><path d="m9 12 2.1 2.1L15.2 10"/>',
    sparkles: '<path d="m12 3 1.6 4.6L18 9.2l-4.4 1.6L12 15.4l-1.6-4.6L6 9.2l4.4-1.6L12 3Z"/><path d="m19 15 .7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7.7-2ZM5 15l.7 2 2 .7-2 .7L5 20.4l-.7-2-2-.7 2-.7L5 15Z"/>',
    'chevron-right': '<path d="m9 5 7 7-7 7"/>',
    refresh: '<path d="M20 7v5h-5"/><path d="M19.2 12a7.5 7.5 0 1 0-1.6 6.1"/>',
    message: '<path d="M4 5h16v11H9l-5 4V5Z"/><path d="M8 9h8M8 12h5"/>',
    'circle-dot': '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/>',
  };

  const state = {
    route: { view: 'overview', mine: false },
    stats: null,
    health: null,
    allTickets: [],
    tickets: [],
    loading: true,
    ticketsLoading: false,
    error: null,
    ticketsError: null,
    filters: { status: 'all', priority: 'all', category: 'all', q: '' },
    drawerOpen: false,
    drawerLoading: false,
    drawerBusy: false,
    drawerError: null,
    activeTicketId: null,
    selected: null,
    modalOpen: false,
    submitting: false,
    commentDraft: '',
    searchTimer: null,
    toastTimer: null,
    lastFocus: null,
  };

  function icon(name, size = 18) {
    const paths = ICON_PATHS[name] || ICON_PATHS['circle-dot'];
    return `<svg class="icon icon-${name}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${paths}</svg>`;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => {
      const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
      return map[character];
    });
  }

  function escapeMultiline(value) {
    return escapeHtml(value).replace(/\r?\n/g, '<br>');
  }

  async function api(path, options = {}) {
    const config = { ...options, headers: { 'Content-Type': 'application/json', ...(options.headers || {}) } };
    let response;
    try {
      response = await fetch(`${API_ROOT}${path}`, config);
    } catch (networkError) {
      throw new Error('无法连接到服务，请检查网络或稍后重试');
    }
    let payload = null;
    try {
      payload = await response.json();
    } catch (parseError) {
      payload = null;
    }
    if (!response.ok) {
      let message = '请求未能完成，请稍后重试';
      if (payload && typeof payload.detail === 'string') {
        message = payload.detail;
      } else if (payload && Array.isArray(payload.detail)) {
        message = '提交的内容未通过校验，请检查填写内容';
      } else if (response.status >= 500) {
        message = '服务暂时不可用，请稍后重试';
      }
      throw new Error(message);
    }
    return payload;
  }

  function readRoute() {
    const raw = window.location.hash.replace(/^#\/?/, '');
    const [viewPart, queryPart = ''] = raw.split('?');
    const view = viewPart === 'tickets' ? 'tickets' : 'overview';
    const params = new URLSearchParams(queryPart);
    return { view, mine: view === 'tickets' && params.get('scope') === 'mine' };
  }

  function hasActiveFilters() {
    return (
      state.route.mine ||
      state.filters.status !== 'all' ||
      state.filters.priority !== 'all' ||
      state.filters.category !== 'all' ||
      state.filters.q.trim() !== ''
    );
  }

  function filterQuery() {
    const params = new URLSearchParams();
    if (state.filters.status !== 'all') params.set('status', state.filters.status);
    if (state.filters.priority !== 'all') params.set('priority', state.filters.priority);
    if (state.filters.category !== 'all') params.set('category', state.filters.category);
    if (state.filters.q.trim()) params.set('q', state.filters.q.trim());
    if (state.route.mine) params.set('requester', CURRENT_USER);
    const query = params.toString();
    return query ? `?${query}` : '';
  }

  // ------------------------------------------------------------------ formatting
  function relativeTime(iso) {
    if (!iso) return '—';
    const timestamp = new Date(iso).getTime();
    if (Number.isNaN(timestamp)) return '—';
    const seconds = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
    if (seconds < 60) return '刚刚';
    if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
    if (seconds < 86400 * 7) return `${Math.floor(seconds / 86400)} 天前`;
    return new Intl.DateTimeFormat('zh-CN', { month: 'short', day: 'numeric' }).format(new Date(timestamp));
  }

  function fullTime(iso) {
    if (!iso) return '—';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '—';
    return new Intl.DateTimeFormat('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(date);
  }

  function timeTag(iso, mode = 'relative') {
    const label = mode === 'full' ? fullTime(iso) : relativeTime(iso);
    return `<time datetime="${escapeHtml(iso)}" title="${escapeHtml(fullTime(iso))}">${escapeHtml(label)}</time>`;
  }

  function avatar(name, extraClass = '') {
    const display = !name || name === '待分配' ? '–' : String(name).trim().slice(0, 1);
    let hash = 0;
    for (const character of String(name || '待分配')) hash = (hash + character.codePointAt(0)) % 4;
    return `<span class="avatar avatar-tone-${hash} ${extraClass}" aria-hidden="true">${escapeHtml(display)}</span>`;
  }

  function priorityPill(priority) {
    const meta = PRIORITY_META[priority] || { label: priority };
    return `<span class="pill pill-priority pill-${escapeHtml(priority)}"><span class="pill-dot"></span>${escapeHtml(meta.label)}</span>`;
  }

  function statusPill(status) {
    const meta = STATUS_META[status] || { label: status };
    return `<span class="pill pill-status status-${escapeHtml(status)}"><span class="pill-dot"></span>${escapeHtml(meta.label)}</span>`;
  }

  function categoryChip(category) {
    const meta = CATEGORY_META[category] || { label: category };
    return `<span class="category-chip">${escapeHtml(meta.label)}</span>`;
  }

  function greetingWord() {
    const hour = new Date().getHours();
    if (hour < 6) return '夜深了';
    if (hour < 12) return '早上好';
    if (hour < 18) return '下午好';
    return '晚上好';
  }

  function todayLabel() {
    return new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date());
  }

  function assigneeOptions(current) {
    const options = [...ASSIGNEES];
    if (current && !options.includes(current)) options.push(current);
    return options;
  }

  // --------------------------------------------------------------------- shell
  function renderShell() {
    const root = document.getElementById('app');
    if (!root) return;
    root.innerHTML = `
      <aside class="sidebar" aria-label="主导航">
        <a class="brand" href="#/overview" aria-label="DeskFlow 总览">
          <span class="brand-mark">${icon('ticket', 26)}</span>
          <span class="brand-text"><strong>Desk<span>Flow</span></strong><small>IT SERVICE DESK</small></span>
        </a>
        <div class="side-context">
          <span class="side-context-mark">${icon('shield', 17)}</span>
          <div><small>工作区</small><strong>内部服务台</strong></div>
          <span class="side-context-tag">LIVE</span>
        </div>
        <nav class="side-nav" aria-label="服务台导航">
          <p class="side-label">工作台</p>
          <a class="nav-item" data-nav="overview" href="#/overview">${icon('grid', 19)}<span>总览</span><span class="nav-index">01</span></a>
          <a class="nav-item" data-nav="tickets" href="#/tickets">${icon('inbox', 19)}<span>全部工单</span><span class="nav-index">02</span></a>
          <a class="nav-item" data-nav="mine" href="#/tickets?scope=mine">${icon('user', 19)}<span>我的请求</span><span class="nav-index">03</span></a>
        </nav>
        <div class="side-spacer"></div>
        <div class="side-health">
          <div class="side-health-head"><span>SLA 达标率</span><span class="side-health-live"><i></i>实时</span></div>
          <strong id="side-sla-value">—</strong>
          <p>已解决工单的时效表现</p>
          <div class="side-meter"><span id="side-sla-meter"></span></div>
        </div>
        <div class="side-user">
          <span class="avatar avatar-tone-1">陈</span>
          <div><strong>陈予安</strong><span>行政部 · 服务台用户</span></div>
        </div>
        <p class="side-footnote">DeskFlow <span>v1.0</span></p>
      </aside>
      <div class="main-frame">
        <header class="topbar">
          <div class="topbar-context"><span class="topbar-kicker">WORKSPACE</span><span class="crumb-sep">/</span><span id="topbar-crumb">总览</span></div>
          <div class="topbar-actions">
            <span class="service-status" id="service-status" title="服务健康检查可用"><span class="service-dot"></span>服务在线</span>
            <button class="btn btn-primary btn-top" type="button" data-action="new-ticket">${icon('plus', 18)}<span>新建工单</span></button>
          </div>
        </header>
        <main id="main-content" class="main-content" tabindex="-1"></main>
        <footer class="app-footer">
          <span>DeskFlow · 让每一次求助都有回音</span>
          <span class="app-footer-sync">数据同步于 <span id="sync-time">—</span></span>
        </footer>
      </div>
    `;
  }

  function renderChrome() {
    const activeKey = state.route.view === 'tickets' ? (state.route.mine ? 'mine' : 'tickets') : 'overview';
    document.querySelectorAll('[data-nav]').forEach((element) => {
      element.classList.toggle('active', element.dataset.nav === activeKey);
      if (element.dataset.nav === activeKey) element.setAttribute('aria-current', 'page');
      else element.removeAttribute('aria-current');
    });
    const crumb = document.getElementById('topbar-crumb');
    if (crumb) crumb.textContent = activeKey === 'mine' ? '我的请求' : activeKey === 'tickets' ? '全部工单' : '总览';
    const sla = state.stats ? state.stats.sla_rate : null;
    const slaValue = document.getElementById('side-sla-value');
    if (slaValue) slaValue.textContent = sla === null ? '—' : `${sla}%`;
    const meter = document.getElementById('side-sla-meter');
    if (meter) meter.style.width = `${Math.max(0, Math.min(100, sla ?? 0))}%`;
    const sync = document.getElementById('sync-time');
    if (sync) {
      sync.textContent = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date());
    }
    const health = document.getElementById('service-status');
    if (health) {
      const online = state.health?.status === 'ok';
      health.classList.toggle('offline', !online && !state.loading);
      health.innerHTML = `<span class="service-dot"></span>${online ? '服务在线' : state.loading ? '正在连接' : '服务中断'}`;
    }
    const titles = { overview: 'DeskFlow · 总览', tickets: 'DeskFlow · 全部工单', mine: 'DeskFlow · 我的请求' };
    document.title = titles[activeKey];
  }

  function renderMain() {
    const main = document.getElementById('main-content');
    if (!main) return;
    if (state.loading) {
      main.innerHTML = state.route.view === 'tickets' ? renderTicketsPage(true) : renderOverviewSkeleton();
      return;
    }
    if (state.error && !state.stats) {
      main.innerHTML = `
        <section class="state-panel state-panel-error" role="alert">
          <span class="state-icon">${icon('alert-triangle', 26)}</span>
          <h2>服务台暂时没有回应</h2>
          <p>${escapeHtml(state.error)}</p>
          <button class="btn btn-primary" type="button" data-action="retry-load">${icon('refresh', 17)} 重新加载</button>
        </section>`;
      return;
    }
    main.innerHTML = state.route.view === 'tickets' ? renderTicketsPage(false) : renderOverviewPage();
  }

  // ------------------------------------------------------------------- overview
  function renderOverviewSkeleton() {
    return `
      <section class="page-heading">
        <div><p class="eyebrow"><span></span> SERVING TODAY</p><h1 class="skeleton skeleton-title"></h1><p class="skeleton skeleton-line"></p></div>
        <div class="heading-note">DeskFlow 正在整理今天的服务台动态…</div>
      </section>
      <div class="stat-grid">${[0, 1, 2, 3].map(() => '<div class="stat-card stat-skeleton"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-number"></span><span class="skeleton skeleton-line"></span></div>').join('')}</div>
      <div class="overview-grid"><div class="overview-main"><div class="panel panel-skeleton"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-block"></span><span class="skeleton skeleton-block"></span></div></div><aside class="overview-side"><div class="panel panel-skeleton"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-block"></span></div></aside></div>`;
  }

  function priorityQueueTickets() {
    return state.allTickets
      .filter((ticket) => ticket.status !== 'resolved' && ['urgent', 'high'].includes(ticket.priority))
      .sort((left, right) => {
        const byPriority = (PRIORITY_META[left.priority]?.rank ?? 9) - (PRIORITY_META[right.priority]?.rank ?? 9);
        if (byPriority !== 0) return byPriority;
        return new Date(right.updated_at).getTime() - new Date(left.updated_at).getTime();
      })
      .slice(0, 3);
  }

  function renderPriorityRow(ticket, index) {
    return `
      <button class="priority-row" type="button" data-action="open-ticket" data-id="${escapeHtml(ticket.id)}">
        <span class="priority-rank">${String(index + 1).padStart(2, '0')}</span>
        <span class="priority-copy">
          <span class="priority-meta">${priorityPill(ticket.priority)}<span class="mono-id">#${escapeHtml(ticket.id)}</span></span>
          <strong>${escapeHtml(ticket.title)}</strong>
          <span class="priority-sub">${escapeHtml(ticket.requester)} 提交 · ${ticket.assignee === '待分配' ? '等待分配' : `${escapeHtml(ticket.assignee)} 处理`} · ${timeTag(ticket.updated_at)}</span>
        </span>
        <span class="priority-arrow">${icon('arrow-up-right', 18)}</span>
      </button>`;
  }

  function renderPriorityPanel() {
    const tickets = priorityQueueTickets();
    const body = tickets.length
      ? `<div class="priority-list">${tickets.map(renderPriorityRow).join('')}</div>`
      : `<div class="empty-inline"><span class="state-icon">${icon('check-circle', 24)}</span><div><strong>高优队列已清空</strong><p>目前没有等待响应的紧急或高优先级工单。</p></div></div>`;
    return `
      <section class="panel priority-panel">
        <header class="panel-head">
          <div><p class="eyebrow">PRIORITY QUEUE</p><h2>需要优先关注</h2></div>
          <a class="text-link" href="#/tickets">查看全部 ${icon('arrow-up-right', 15)}</a>
        </header>
        ${body}
      </section>`;
  }

  function renderRecentPanel() {
    const recent = state.allTickets.slice(0, 5);
    const rows = recent.length
      ? recent.map((ticket) => `
          <button class="compact-row" type="button" data-action="open-ticket" data-id="${escapeHtml(ticket.id)}">
            <span class="compact-main">
              <span class="compact-title">${escapeHtml(ticket.title)}</span>
              <span class="compact-meta"><span class="mono-id">#${escapeHtml(ticket.id)}</span> · ${escapeHtml(ticket.requester)} 提交 · ${escapeHtml(CATEGORY_META[ticket.category]?.label || ticket.category)}</span>
            </span>
            <span class="compact-side">${priorityPill(ticket.priority)}${statusPill(ticket.status)}<span class="compact-time">${timeTag(ticket.updated_at)}</span></span>
          </button>`).join('')
      : `<div class="empty-inline"><span class="state-icon">${icon('inbox', 24)}</span><div><strong>还没有工单</strong><p>点击右上角「新建工单」提交第一个请求。</p></div></div>`;
    return `
      <section class="panel recent-panel">
        <header class="panel-head">
          <div><p class="eyebrow">RECENT ACTIVITY</p><h2>最近工单</h2></div>
          <a class="text-link" href="#/tickets">全部工单 ${icon('arrow-right', 15)}</a>
        </header>
        <div class="compact-list">${rows}</div>
      </section>`;
  }

  function renderSignalPanel() {
    const stats = state.stats;
    const total = Math.max(1, stats.total || 0);
    const bars = PRIORITY_ORDER.map((priority) => {
      const count = stats.by_priority?.[priority] || 0;
      const percentage = Math.round((count / total) * 100);
      return `
        <div class="signal-row">
          <span class="signal-label"><i class="signal-dot priority-bg-${priority}"></i>${PRIORITY_META[priority].label}</span>
          <div class="signal-track"><span class="signal-fill priority-bg-${priority}" style="width: ${percentage}%"></span></div>
          <strong>${count}</strong>
        </div>`;
    }).join('');
    const statusTotal = Math.max(1, stats.open + stats.in_progress + stats.resolved);
    return `
      <section class="panel signal-panel">
        <header class="panel-head">
          <div><p class="eyebrow">QUEUE SIGNAL</p><h2>工单构成</h2></div>
          <span class="signal-total">共 ${stats.total} 张</span>
        </header>
        <div class="status-mix" role="img" aria-label="待处理 ${stats.open} 张，处理中 ${stats.in_progress} 张，已解决 ${stats.resolved} 张">
          <span class="mix-open" style="width: ${(stats.open / statusTotal) * 100}%"></span>
          <span class="mix-progress" style="width: ${(stats.in_progress / statusTotal) * 100}%"></span>
          <span class="mix-resolved" style="width: ${(stats.resolved / statusTotal) * 100}%"></span>
        </div>
        <div class="mix-legend">
          <span><i class="signal-dot mix-dot-open"></i>待处理 <strong>${stats.open}</strong></span>
          <span><i class="signal-dot mix-dot-progress"></i>处理中 <strong>${stats.in_progress}</strong></span>
          <span><i class="signal-dot mix-dot-resolved"></i>已解决 <strong>${stats.resolved}</strong></span>
        </div>
        <div class="signal-divider"></div>
        <p class="signal-caption">按优先级分布</p>
        <div class="signal-bars">${bars}</div>
        <p class="signal-foot">紧急工单在待处理与处理中共 <strong>${stats.urgent_open}</strong> 张。</p>
      </section>`;
  }

  function renderNoticePanel() {
    return `
      <aside class="panel notice-panel">
        <div class="notice-top">
          <span class="notice-seal">${icon('sparkles', 20)}</span>
          <div><p class="eyebrow">DESK NOTES</p><h2>值班备忘</h2></div>
        </div>
        <dl class="notice-list">
          <div><dt>今日值班</dt><dd><span class="mini-avatars">${avatar('林哲')}${avatar('周淼')}</span> 林哲 · 周淼</dd></div>
          <div><dt>SLA 口径</dt><dd>紧急 4h · 高 8h<br>中 24h · 低 48h</dd></div>
          <div><dt>服务时间</dt><dd>工作日 09:00 – 18:00</dd></div>
        </dl>
        <p class="notice-quote">“把问题说清楚，<br>就解决了一半。”</p>
      </aside>`;
  }

  function renderOverviewPage() {
    const stats = state.stats;
    const statCards = [
      { key: 'open', label: '待处理', icon: 'inbox', value: stats.open, foot: '等待服务台响应', tone: 'signal' },
      { key: 'progress', label: '处理中', icon: 'clock', value: stats.in_progress, foot: '工程师正在跟进', tone: 'cobalt' },
      { key: 'resolved', label: '已解决', icon: 'check-circle', value: stats.resolved, foot: `今天已解决 ${stats.resolved_today} 张`, tone: 'leaf' },
      { key: 'sla', label: 'SLA 达标率', icon: 'shield', value: `${stats.sla_rate}%`, foot: '按已解决工单的时效口径', tone: 'lime' },
    ];
    return `
      <section class="page-heading overview-heading">
        <div>
          <p class="eyebrow"><span></span>${escapeHtml(todayLabel())} · SERVICE OVERVIEW</p>
          <h1>${greetingWord()}，予安<span class="title-dot">.</span></h1>
          <p class="lead">这里是今天的服务台脉搏。<strong>${stats.open + stats.in_progress}</strong> 张工单仍在流转，其中 <strong>${stats.urgent_open}</strong> 张需要优先回应。</p>
        </div>
        <p class="heading-note">把复杂留给系统，<br>把从容留给团队。</p>
      </section>
      <div class="stat-grid">
        ${statCards.map((card) => `
          <article class="stat-card stat-${card.tone}">
            <div class="stat-top"><span class="stat-label">${card.label}</span><span class="stat-icon">${icon(card.icon, 19)}</span></div>
            <strong class="stat-value">${escapeHtml(card.value)}</strong>
            <p class="stat-foot">${escapeHtml(card.foot)}</p>
          </article>`).join('')}
      </div>
      <div class="overview-grid">
        <div class="overview-main">
          ${renderPriorityPanel()}
          ${renderRecentPanel()}
        </div>
        <aside class="overview-side">
          ${renderSignalPanel()}
          ${renderNoticePanel()}
        </aside>
      </div>`;
  }

  // -------------------------------------------------------------------- tickets
  function renderTicketsPage(initialLoading = false) {
    const mine = state.route.mine;
    const metaText = state.ticketsLoading
      ? '正在刷新结果…'
      : `找到 ${state.tickets.length} 张工单${hasActiveFilters() ? ' · 已应用筛选' : ''}`;
    const statusChips = [{ value: 'all', label: '全部' }, ...STATUS_ORDER.map((value) => ({ value, label: STATUS_META[value].label }))].map((chip) => `
      <button class="segment ${state.filters.status === chip.value ? 'active' : ''}" type="button" data-action="filter-status" data-value="${chip.value}" aria-pressed="${state.filters.status === chip.value}">${chip.label}</button>`).join('');
    const priorityOptions = [{ value: 'all', label: '全部优先级' }, ...PRIORITY_ORDER.map((value) => ({ value, label: PRIORITY_META[value].label }))].map((option) => `<option value="${option.value}" ${state.filters.priority === option.value ? 'selected' : ''}>${option.label}</option>`).join('');
    const categoryOptions = [{ value: 'all', label: '全部分类' }, ...Object.entries(CATEGORY_META).map(([value, meta]) => ({ value, label: meta.label }))].map((option) => `<option value="${option.value}" ${state.filters.category === option.value ? 'selected' : ''}>${option.label}</option>`).join('');
    return `
      <section class="page-heading tickets-heading">
        <div>
          <p class="eyebrow"><span></span>${mine ? 'MY REQUESTS' : 'ALL TICKETS'}</p>
          <h1>${mine ? '我的请求' : '工单管理'}</h1>
          <p class="lead">${mine ? '由你提交的每一张工单，都在这里持续跟进。' : '从提交到解决，每一步都有迹可循。'}</p>
        </div>
        <p class="heading-note">按状态、优先级与最近更新排序，<br>让重要的事情先被看见。</p>
      </section>
      <section class="panel tickets-panel">
        <div class="tickets-toolbar">
          <div class="segmented" role="group" aria-label="按状态筛选">${statusChips}</div>
          <div class="toolbar-tools">
            <label class="search-field" for="ticket-search">
              ${icon('search', 17)}
              <span class="sr-only">搜索工单</span>
              <input id="ticket-search" type="search" placeholder="搜索标题、编号或提交人" maxlength="120" autocomplete="off" value="${escapeHtml(state.filters.q)}" />
            </label>
            <label class="select-field" for="filter-priority">
              <span class="sr-only">按优先级筛选</span>
              <select id="filter-priority">${priorityOptions}</select>
            </label>
            <label class="select-field" for="filter-category">
              <span class="sr-only">按分类筛选</span>
              <select id="filter-category">${categoryOptions}</select>
            </label>
            <button class="btn btn-quiet" type="button" id="clear-filters-btn" data-action="clear-filters" ${hasActiveFilters() ? '' : 'hidden'}>${icon('x', 15)} 清除筛选</button>
          </div>
        </div>
        <div class="tickets-meta">
          <span id="ticket-count">${metaText}</span>
          <span class="meta-note">${icon('filter', 14)} 状态 · 优先级 · 最近更新</span>
        </div>
        <div id="ticket-results">${initialLoading ? renderTicketSkeletonRows() : renderTicketResults()}</div>
      </section>`;
  }

  function renderTicketSkeletonRows() {
    return `<div class="ticket-skeleton" aria-hidden="true">${[0, 1, 2, 3, 4].map(() => '<div class="ticket-skeleton-row"><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-line"></span><span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-pill"></span></div>').join('')}</div>`;
  }

  function renderTicketResults() {
    if (state.ticketsLoading) return renderTicketSkeletonRows();
    if (state.ticketsError) {
      return `
        <div class="state-panel state-panel-inline" role="alert">
          <span class="state-icon">${icon('alert-triangle', 24)}</span>
          <h2>工单列表加载失败</h2>
          <p>${escapeHtml(state.ticketsError)}</p>
          <button class="btn btn-secondary" type="button" data-action="retry-tickets">${icon('refresh', 16)} 重试</button>
        </div>`;
    }
    if (!state.tickets.length) {
      return `
        <div class="state-panel state-panel-inline empty-state">
          <span class="state-icon">${icon('search', 26)}</span>
          <h2>没有找到匹配的工单</h2>
          <p>试试换一个关键词，或者清除当前筛选条件。</p>
          <button class="btn btn-secondary" type="button" data-action="clear-filters">${icon('refresh', 16)} 清除筛选</button>
        </div>`;
    }
    return `
      <div class="table-wrap">
        <table class="ticket-table">
          <caption class="sr-only">DeskFlow 工单列表</caption>
          <thead>
            <tr><th scope="col">编号</th><th scope="col">工单</th><th scope="col" class="col-requester">提交人</th><th scope="col">处理人</th><th scope="col">优先级</th><th scope="col">状态</th><th scope="col" class="col-updated">最近更新</th></tr>
          </thead>
          <tbody>
            ${state.tickets.map((ticket) => `
              <tr class="ticket-row" data-action="open-ticket" data-id="${escapeHtml(ticket.id)}">
                <td class="cell-id"><span class="mono-id">#${escapeHtml(ticket.id)}</span></td>
                <td class="cell-ticket">
                  <button class="ticket-title-button" type="button" data-action="open-ticket" data-id="${escapeHtml(ticket.id)}">${escapeHtml(ticket.title)}</button>
                  <div class="ticket-subline">${categoryChip(ticket.category)}${ticket.comment_count ? `<span class="comment-count">${icon('message', 13)} ${ticket.comment_count}</span>` : ''}</div>
                </td>
                <td class="cell-requester col-requester"><span class="person">${avatar(ticket.requester)}<span>${escapeHtml(ticket.requester)}</span></span></td>
                <td class="cell-assignee"><span class="person ${ticket.assignee === '待分配' ? 'person-unassigned' : ''}">${avatar(ticket.assignee)}<span>${escapeHtml(ticket.assignee)}</span></span></td>
                <td>${priorityPill(ticket.priority)}</td>
                <td>${statusPill(ticket.status)}</td>
                <td class="cell-updated col-updated">${timeTag(ticket.updated_at)}</td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>`;
  }

  function updateTicketResultsArea() {
    const results = document.getElementById('ticket-results');
    if (results) results.innerHTML = renderTicketResults();
    const count = document.getElementById('ticket-count');
    if (count) {
      count.textContent = state.ticketsLoading
        ? '正在刷新结果…'
        : `找到 ${state.tickets.length} 张工单${hasActiveFilters() ? ' · 已应用筛选' : ''}`;
    }
    const clearButton = document.getElementById('clear-filters-btn');
    if (clearButton) clearButton.hidden = !hasActiveFilters();
  }

  // ------------------------------------------------------------------- data I/O
  async function refreshAllData({ quiet = false } = {}) {
    try {
      const [stats, allTickets, health] = await Promise.all([api('/stats'), api('/tickets'), api('/health')]);
      state.stats = stats;
      state.allTickets = allTickets;
      state.health = health;
      state.error = null;
      state.ticketsError = null;
      if (state.route.view === 'tickets') {
        let filtered = allTickets;
        if (hasActiveFilters()) {
          try {
            filtered = await api(`/tickets${filterQuery()}`);
          } catch (filterError) {
            state.ticketsError = filterError.message;
          }
        }
        state.tickets = filtered;
      } else {
        state.tickets = state.allTickets;
      }
      state.loading = false;
      state.ticketsLoading = false;
    } catch (error) {
      state.loading = false;
      state.health = null;
      if (state.stats) {
        if (!quiet) showToast(`数据刷新失败：${error.message}`, 'error');
      } else {
        state.error = error.message;
      }
    }
    renderChrome();
    renderMain();
  }

  async function loadFilteredTickets() {
    state.ticketsLoading = true;
    state.ticketsError = null;
    if (state.route.view === 'tickets') updateTicketResultsArea();
    try {
      const tickets = await api(`/tickets${filterQuery()}`);
      if (state.route.view !== 'tickets') return;
      state.tickets = tickets;
      state.ticketsError = null;
    } catch (error) {
      state.ticketsError = error.message;
    } finally {
      state.ticketsLoading = false;
    }
    if (state.route.view === 'tickets') updateTicketResultsArea();
  }

  function reloadWithFilters() {
    if (state.route.view !== 'tickets') return;
    state.tickets = [];
    state.ticketsError = null;
    state.ticketsLoading = true;
    renderMain();
    loadFilteredTickets();
  }

  function handleRouteChange() {
    state.route = readRoute();
    state.drawerOpen = false;
    state.selected = null;
    state.activeTicketId = null;
    state.drawerError = null;
    state.drawerBusy = false;
    state.modalOpen = false;
    state.commentDraft = '';
    state.searchTimer = null;
    renderChrome();
    if (state.route.view === 'tickets') {
      if (state.loading) {
        renderMain();
      } else {
        state.tickets = [];
        state.ticketsError = null;
        state.ticketsLoading = true;
        renderMain();
        loadFilteredTickets();
      }
    } else {
      renderMain();
    }
    renderOverlays();
    syncScrollLock();
  }

  // ------------------------------------------------------------------- overlays
  function renderOverlays() {
    const root = document.getElementById('modal-root');
    if (!root) return;
    root.innerHTML = `${state.drawerOpen ? renderDrawer() : ''}${state.modalOpen ? renderCreateModal() : ''}`;
  }

  function syncScrollLock() {
    document.body.classList.toggle('overlay-open', state.drawerOpen || state.modalOpen);
  }

  function renderDrawer() {
    if (!state.drawerOpen) return '';
    let content = '';
    if (state.drawerLoading && !state.selected) {
      content = `
        <div class="drawer-loading" aria-hidden="true">
          <span class="skeleton skeleton-line short"></span><span class="skeleton skeleton-title"></span><span class="skeleton skeleton-line"></span><span class="skeleton skeleton-block"></span><span class="skeleton skeleton-block"></span>
        </div>`;
    } else if (state.drawerError) {
      content = `
        <div class="state-panel state-panel-inline state-panel-error" role="alert">
          <span class="state-icon">${icon('alert-triangle', 25)}</span>
          <h2>工单详情加载失败</h2>
          <p>${escapeHtml(state.drawerError)}</p>
          <button class="btn btn-secondary" type="button" data-action="retry-ticket">${icon('refresh', 16)} 重试</button>
        </div>`;
    } else if (state.selected) {
      content = renderDrawerContent(state.selected);
    }
    return `
      <div class="overlay-layer">
        <div class="drawer-backdrop overlay-backdrop" data-action="close-drawer" data-overlay="drawer"></div>
        <aside class="drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title" tabindex="-1">
          <header class="drawer-head">
            <div><p class="eyebrow">TICKET DETAIL</p><span class="drawer-id">${state.selected ? `#${escapeHtml(state.selected.id)}` : '读取中'}</span></div>
            <button class="icon-btn" type="button" data-action="close-drawer" aria-label="关闭工单详情">${icon('x', 20)}</button>
          </header>
          <div class="drawer-body">${content}</div>
        </aside>
      </div>`;
  }

  function renderDrawerContent(ticket) {
    const meta = STATUS_META[ticket.status] || { label: ticket.status, next: null, action: '', actionIcon: 'arrow-right' };
    const comments = ticket.comments || [];
    const currentIndex = STATUS_ORDER.indexOf(ticket.status);
    const steps = [
      { key: 'open', label: '已提交' },
      { key: 'in_progress', label: '处理中' },
      { key: 'resolved', label: '已解决' },
    ];
    const stepsHtml = steps.map((step, index) => {
      const done = index < currentIndex || ticket.status === 'resolved';
      const current = index === currentIndex;
      return `
        <div class="progress-step ${done ? 'done' : ''} ${current ? 'current' : ''}">
          <span class="progress-marker">${done ? icon('check', 13) : index + 1}</span>
          <span>${step.label}</span>
        </div>`;
    }).join('<span class="progress-line"></span>');
    const commentsHtml = comments.length
      ? comments.map((comment) => `
          <article class="comment-item">
            ${avatar(comment.author)}
            <div class="comment-main">
              <div class="comment-head"><strong>${escapeHtml(comment.author)}</strong><span>${timeTag(comment.created_at)}</span></div>
              <p>${escapeMultiline(comment.body)}</p>
            </div>
          </article>`).join('')
      : `<p class="comment-empty">还没有评论，补充第一条进展吧。</p>`;
    const busy = state.drawerBusy;
    const assigneeList = assigneeOptions(ticket.assignee).map((name) => `<option value="${escapeHtml(name)}" ${ticket.assignee === name ? 'selected' : ''}>${escapeHtml(name)}</option>`).join('');
    const actionLabel = busy ? '正在更新…' : meta.action;
    const actionButtonClass = ticket.status === 'resolved' ? 'btn btn-secondary btn-block' : 'btn btn-primary btn-block';
    return `
      <div class="drawer-title-row">${priorityPill(ticket.priority)}${statusPill(ticket.status)}<span class="drawer-category">${escapeHtml(CATEGORY_META[ticket.category]?.label || ticket.category)}</span></div>
      <h2 id="drawer-title" class="drawer-title">${escapeHtml(ticket.title)}</h2>
      <p class="drawer-desc">${escapeMultiline(ticket.description)}</p>
      <dl class="detail-grid">
        <div><dt>提交人</dt><dd><span class="person">${avatar(ticket.requester)}<span>${escapeHtml(ticket.requester)}</span></span></dd></div>
        <div><dt>处理人</dt><dd><label class="sr-only" for="drawer-assignee">变更处理人</label><select id="drawer-assignee" class="assignee-select" ${busy ? 'disabled' : ''}>${assigneeList}</select></dd></div>
        <div><dt>提交时间</dt><dd>${timeTag(ticket.created_at, 'full')}</dd></div>
        <div><dt>最近更新</dt><dd>${timeTag(ticket.updated_at)}</dd></div>
      </dl>
      <section class="drawer-section">
        <h3>处理进度</h3>
        <div class="progress-steps">${stepsHtml}</div>
        <button class="${actionButtonClass}" type="button" data-action="advance-status" data-next="${escapeHtml(meta.next || '')}" ${busy || !meta.next ? 'disabled' : ''}>${icon(meta.actionIcon, 17)} ${escapeHtml(actionLabel)}</button>
      </section>
      <section class="drawer-section comments-section">
        <div class="section-title"><h3>评论与进展 <span class="count-badge">${comments.length}</span></h3><span class="section-hint">同步给所有关注者</span></div>
        <div class="comment-list">${commentsHtml}</div>
        <form id="comment-form" class="comment-form" novalidate>
          <label class="sr-only" for="comment-body">添加评论</label>
          <textarea id="comment-body" name="body" rows="3" maxlength="500" placeholder="记录进展、补充信息，或告诉同事下一步需要什么…">${escapeHtml(state.commentDraft)}</textarea>
          <div class="comment-foot">
            <span class="comment-as">${avatar(CURRENT_USER)} 以 ${escapeHtml(CURRENT_USER)} 的身份回复</span>
            <button class="btn btn-dark btn-small" type="submit" id="comment-submit">${icon('send', 15)} 发送回复</button>
          </div>
          <p class="field-error" id="comment-error" role="alert"></p>
        </form>
      </section>`;
  }

  function renderCreateModal() {
    const priorityOptions = PRIORITY_ORDER.map((priority) => `
      <label class="priority-option priority-option-${priority}">
        <input type="radio" name="priority" value="${priority}" ${priority === 'medium' ? 'checked' : ''} />
        <span>${PRIORITY_META[priority].label}</span>
      </label>`).join('');
    const categoryOptions = Object.entries(CATEGORY_META).map(([value, meta]) => `<option value="${value}" ${value === 'other' ? 'selected' : ''}>${escapeHtml(meta.label)}</option>`).join('');
    return `
      <div class="overlay-layer overlay-modal-layer">
        <div class="modal-backdrop overlay-backdrop" data-action="close-modal" data-overlay="modal"></div>
        <section class="modal" role="dialog" aria-modal="true" aria-labelledby="new-ticket-title">
          <header class="modal-head">
            <div><p class="eyebrow">NEW REQUEST</p><h2 id="new-ticket-title">新建工单</h2></div>
            <button class="icon-btn" type="button" data-action="close-modal" aria-label="关闭新建工单窗口">${icon('x', 20)}</button>
          </header>
          <p class="modal-intro">把问题说清楚，服务台就能更快接住它。</p>
          <form id="create-ticket-form" class="ticket-form" novalidate>
            <div class="field field-full">
              <label for="create-title">工单标题 <span class="required">*</span></label>
              <input id="create-title" name="title" type="text" maxlength="80" autocomplete="off" placeholder="例如：财务共享盘无法访问" aria-describedby="error-title" />
              <p class="field-error" id="error-title" role="alert"></p>
            </div>
            <div class="field field-full">
              <label for="create-description">问题描述 <span class="required">*</span></label>
              <textarea id="create-description" name="description" rows="4" maxlength="1000" placeholder="发生了什么？你尝试过哪些操作？对工作有什么影响？" aria-describedby="error-description"></textarea>
              <div class="field-hint"><span>至少 10 个字符，描述越具体，定位越快。</span><span id="description-counter">0 / 1000</span></div>
              <p class="field-error" id="error-description" role="alert"></p>
            </div>
            <div class="field">
              <label for="create-category">问题分类</label>
              <select id="create-category" name="category">${categoryOptions}</select>
            </div>
            <div class="field">
              <label for="create-requester">联系人 <span class="required">*</span></label>
              <input id="create-requester" name="requester" type="text" maxlength="30" autocomplete="name" value="${escapeHtml(CURRENT_USER)}" aria-describedby="error-requester" />
              <p class="field-error" id="error-requester" role="alert"></p>
            </div>
            <fieldset class="field field-full priority-field">
              <legend>紧急程度</legend>
              <div class="priority-options">${priorityOptions}</div>
              <p class="field-hint">紧急工单的响应时效目标为 4 小时，请按真实影响选择。</p>
            </fieldset>
            <p class="field-error form-error" id="form-error" role="alert"></p>
            <div class="modal-actions">
              <button class="btn btn-ghost" type="button" data-action="close-modal" ${state.submitting ? 'disabled' : ''}>取消</button>
              <button class="btn btn-primary" type="submit" id="create-submit" ${state.submitting ? 'disabled' : ''}>${state.submitting ? '<span class="spinner" aria-hidden="true"></span> 正在提交…' : `${icon('send', 16)} 提交工单`}</button>
            </div>
          </form>
        </section>
      </div>`;
  }

  // ------------------------------------------------------------------ actions
  function showToast(message, tone = 'success') {
    const region = document.getElementById('toast-region');
    if (!region) return;
    region.innerHTML = `<div class="toast toast-${tone}">${icon(tone === 'error' ? 'alert-circle' : 'check-circle', 18)}<span></span></div>`;
    const text = region.querySelector('.toast span');
    if (text) text.textContent = message;
    const toast = region.querySelector('.toast');
    requestAnimationFrame(() => toast?.classList.add('show'));
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      toast?.classList.remove('show');
      window.setTimeout(() => {
        if (region.firstElementChild === toast) region.innerHTML = '';
      }, 220);
    }, 3200);
  }

  function openCreateModal() {
    state.lastFocus = document.activeElement;
    state.modalOpen = true;
    state.submitting = false;
    renderOverlays();
    syncScrollLock();
    window.requestAnimationFrame(() => document.getElementById('create-title')?.focus());
  }

  function closeCreateModal() {
    if (state.submitting) return;
    state.modalOpen = false;
    renderOverlays();
    syncScrollLock();
    if (state.lastFocus && typeof state.lastFocus.focus === 'function' && state.lastFocus.isConnected) {
      state.lastFocus.focus();
    }
  }

  async function openTicket(ticketId) {
    state.lastFocus = document.activeElement;
    state.drawerOpen = true;
    state.activeTicketId = ticketId;
    state.selected = null;
    state.drawerError = null;
    state.drawerLoading = true;
    state.drawerBusy = false;
    state.commentDraft = '';
    renderOverlays();
    syncScrollLock();
    window.requestAnimationFrame(() => document.querySelector('.drawer [data-action="close-drawer"]')?.focus());
    try {
      const detail = await api(`/tickets/${encodeURIComponent(ticketId)}`);
      if (!state.drawerOpen || state.activeTicketId !== ticketId) return;
      state.selected = detail;
      state.drawerLoading = false;
      state.drawerError = null;
      renderOverlays();
    } catch (error) {
      if (state.activeTicketId !== ticketId) return;
      state.drawerLoading = false;
      state.drawerError = error.message;
      renderOverlays();
    }
  }

  function closeTicket() {
    state.drawerOpen = false;
    state.selected = null;
    state.activeTicketId = null;
    state.drawerError = null;
    state.drawerBusy = false;
    state.commentDraft = '';
    renderOverlays();
    syncScrollLock();
    if (state.lastFocus && typeof state.lastFocus.focus === 'function' && state.lastFocus.isConnected) {
      state.lastFocus.focus();
    } else {
      document.getElementById('main-content')?.focus();
    }
  }

  function setFieldError(fieldName, message) {
    const error = document.getElementById(`error-${fieldName}`);
    if (error) error.textContent = message || '';
    const control = document.getElementById(`create-${fieldName}`);
    if (control) {
      if (message) control.setAttribute('aria-invalid', 'true');
      else control.removeAttribute('aria-invalid');
    }
  }

  function validateCreate(payload) {
    const errors = {};
    if (payload.title.length < 4) errors.title = '标题至少需要 4 个字符';
    else if (payload.title.length > 80) errors.title = '标题不能超过 80 个字符';
    if (payload.description.length < 10) errors.description = '请至少用 10 个字符描述问题';
    else if (payload.description.length > 1000) errors.description = '问题描述不能超过 1000 个字符';
    if (payload.requester.length < 2) errors.requester = '请填写联系人姓名（至少 2 个字符）';
    return errors;
  }

  async function createTicket() {
    if (state.submitting) return;
    const form = document.getElementById('create-ticket-form');
    if (!form) return;
    const formData = new FormData(form);
    const payload = {
      title: String(formData.get('title') || '').trim(),
      description: String(formData.get('description') || '').trim(),
      requester: String(formData.get('requester') || '').trim(),
      priority: String(formData.get('priority') || 'medium'),
      category: String(formData.get('category') || 'other'),
      assignee: '待分配',
    };
    const errors = validateCreate(payload);
    ['title', 'description', 'requester'].forEach((field) => setFieldError(field, errors[field] || ''));
    const formError = document.getElementById('form-error');
    if (formError) formError.textContent = '';
    const firstError = Object.keys(errors)[0];
    if (firstError) {
      document.getElementById(`create-${firstError}`)?.focus();
      return;
    }
    state.submitting = true;
    const submitButton = document.getElementById('create-submit');
    if (submitButton) {
      submitButton.disabled = true;
      submitButton.innerHTML = '<span class="spinner" aria-hidden="true"></span> 正在提交…';
    }
    try {
      const created = await api('/tickets', { method: 'POST', body: JSON.stringify(payload) });
      state.submitting = false;
      state.modalOpen = false;
      renderOverlays();
      syncScrollLock();
      await refreshAllData({ quiet: true });
      openTicket(created.id);
      showToast(`工单 #${created.id} 已创建，服务台会尽快响应`);
    } catch (error) {
      state.submitting = false;
      if (submitButton) {
        submitButton.disabled = false;
        submitButton.innerHTML = `${icon('send', 16)} 提交工单`;
      }
      if (formError) formError.textContent = error.message;
      showToast(`创建失败：${error.message}`, 'error');
    }
  }

  async function advanceStatus(nextStatus) {
    if (!state.selected || !nextStatus || state.drawerBusy) return;
    state.drawerBusy = true;
    renderOverlays();
    const ticketId = state.selected.id;
    try {
      const updated = await api(`/tickets/${encodeURIComponent(ticketId)}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: nextStatus }),
      });
      state.selected = updated;
      state.drawerBusy = false;
      await refreshAllData({ quiet: true });
      if (state.drawerOpen) renderOverlays();
      showToast(`工单 #${ticketId} 已更新为「${STATUS_META[nextStatus]?.label || nextStatus}」`);
    } catch (error) {
      state.drawerBusy = false;
      if (state.drawerOpen) renderOverlays();
      showToast(`更新失败：${error.message}`, 'error');
    }
  }

  async function updateAssignee(assignee) {
    if (!state.selected || state.drawerBusy || assignee === state.selected.assignee) return;
    state.drawerBusy = true;
    renderOverlays();
    const ticketId = state.selected.id;
    try {
      const updated = await api(`/tickets/${encodeURIComponent(ticketId)}`, {
        method: 'PATCH',
        body: JSON.stringify({ assignee }),
      });
      state.selected = updated;
      state.drawerBusy = false;
      await refreshAllData({ quiet: true });
      if (state.drawerOpen) renderOverlays();
      showToast(`处理人已更新为 ${assignee}`);
    } catch (error) {
      state.drawerBusy = false;
      if (state.drawerOpen) renderOverlays();
      showToast(`更新失败：${error.message}`, 'error');
    }
  }

  async function addComment() {
    const form = document.getElementById('comment-form');
    if (!form || !state.selected || state.drawerBusy) return;
    const textarea = document.getElementById('comment-body');
    const body = String(textarea?.value || '').trim();
    const errorElement = document.getElementById('comment-error');
    if (!body) {
      if (errorElement) errorElement.textContent = '请先写下评论内容';
      textarea?.focus();
      return;
    }
    if (body.length > 500) {
      if (errorElement) errorElement.textContent = '评论不能超过 500 个字符';
      textarea?.focus();
      return;
    }
    state.drawerBusy = true;
    const submit = document.getElementById('comment-submit');
    if (submit) {
      submit.disabled = true;
      submit.innerHTML = '<span class="spinner" aria-hidden="true"></span> 发送中…';
    }
    const ticketId = state.selected.id;
    try {
      await api(`/tickets/${encodeURIComponent(ticketId)}/comments`, {
        method: 'POST',
        body: JSON.stringify({ author: CURRENT_USER, body }),
      });
      state.commentDraft = '';
      state.drawerBusy = false;
      const updated = await api(`/tickets/${encodeURIComponent(ticketId)}`);
      state.selected = updated;
      await refreshAllData({ quiet: true });
      if (state.drawerOpen) {
        renderOverlays();
        const drawerBody = document.querySelector('.drawer-body');
        if (drawerBody) drawerBody.scrollTop = drawerBody.scrollHeight;
      }
      showToast('回复已发布');
    } catch (error) {
      state.drawerBusy = false;
      if (submit) {
        submit.disabled = false;
        submit.innerHTML = `${icon('send', 15)} 发送回复`;
      }
      if (errorElement) errorElement.textContent = error.message;
      showToast(`评论发送失败：${error.message}`, 'error');
    }
  }

  // -------------------------------------------------------------------- events
  function handleClick(event) {
    const actionElement = event.target.closest('[data-action]');
    if (!actionElement) return;
    const action = actionElement.dataset.action;
    if (action === 'open-ticket') {
      event.preventDefault();
      openTicket(actionElement.dataset.id);
    } else if (action === 'new-ticket') {
      openCreateModal();
    } else if (action === 'close-modal') {
      event.preventDefault();
      closeCreateModal();
    } else if (action === 'close-drawer') {
      event.preventDefault();
      closeTicket();
    } else if (action === 'advance-status') {
      advanceStatus(actionElement.dataset.next || '');
    } else if (action === 'filter-status') {
      state.filters.status = actionElement.dataset.value || 'all';
      reloadWithFilters();
    } else if (action === 'clear-filters') {
      state.filters = { status: 'all', priority: 'all', category: 'all', q: '' };
      if (state.route.mine) window.location.hash = '#/tickets';
      else reloadWithFilters();
    } else if (action === 'retry-load') {
      state.loading = true;
      state.error = null;
      renderMain();
      refreshAllData();
    } else if (action === 'retry-tickets') {
      loadFilteredTickets();
    } else if (action === 'retry-ticket') {
      if (state.activeTicketId) openTicket(state.activeTicketId);
    }
  }

  function handleInput(event) {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.id === 'ticket-search') {
      state.filters.q = target.value;
      window.clearTimeout(state.searchTimer);
      state.searchTimer = window.setTimeout(() => {
        if (state.route.view === 'tickets') loadFilteredTickets();
      }, 240);
    } else if (target.id === 'comment-body') {
      state.commentDraft = target.value;
      const error = document.getElementById('comment-error');
      if (error && target.value.trim()) error.textContent = '';
    } else if (target.id === 'create-description') {
      const counter = document.getElementById('description-counter');
      if (counter) counter.textContent = `${target.value.length} / 1000`;
    }
  }

  function handleChange(event) {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.id === 'filter-priority') {
      state.filters.priority = target.value;
      reloadWithFilters();
    } else if (target.id === 'filter-category') {
      state.filters.category = target.value;
      reloadWithFilters();
    } else if (target.id === 'drawer-assignee') {
      updateAssignee(target.value);
    }
  }

  function handleSubmit(event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.id === 'create-ticket-form') {
      event.preventDefault();
      createTicket();
    } else if (form.id === 'comment-form') {
      event.preventDefault();
      addComment();
    }
  }

  function handleKeydown(event) {
    if (event.key !== 'Escape') return;
    if (state.modalOpen) {
      event.preventDefault();
      closeCreateModal();
    } else if (state.drawerOpen) {
      event.preventDefault();
      closeTicket();
    }
  }

  function bindEvents() {
    document.addEventListener('click', handleClick);
    document.addEventListener('input', handleInput);
    document.addEventListener('change', handleChange);
    document.addEventListener('submit', handleSubmit);
    document.addEventListener('keydown', handleKeydown);
    window.addEventListener('hashchange', handleRouteChange);
  }

  async function boot() {
    state.route = readRoute();
    bindEvents();
    renderShell();
    renderChrome();
    renderMain();
    await refreshAllData();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();

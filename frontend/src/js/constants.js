/* Multi-JAgent — Shared Constants, Icons & Formatters */
(() => {
  'use strict';
  window.MJ = window.MJ || {};

  const PERSONAS = [
    { id: 'nova', name: 'Nova', role: '产品拆解', badge: 'PM', types: ['explorer', 'general'] },
    { id: 'atlas', name: 'Atlas', role: '系统架构', badge: 'AR', types: ['architect'] },
    { id: 'cipher', name: 'Cipher', role: '核心开发', badge: '10X', types: ['coder'] },
    { id: 'vanguard', name: 'Vanguard', role: '测试安全', badge: 'QA', types: ['reviewer'] },
    { id: 'titan', name: 'Titan', role: '运维部署', badge: 'OP', types: ['devops'] },
  ];

  const STATUS_LABEL = {
    queued: '排队中',
    running: '执行中',
    awaiting_plan: '待批准计划',
    completed: '已完成',
    failed: '失败',
    interrupted: '已中断',
    cancelled: '已熔断',
  };

  // Sprint 1：任务账本状态标签（GET /api/runs/{id}/tasks 的 status 枚举）
  const TASK_STATUS_LABEL = {
    pending: '待办',
    in_progress: '进行中',
    done: '已完成',
    blocked: '阻塞',
  };

  // Sprint 1：三态策略引擎判定标签（policy_decision 事件的 decision 字段）
  const POLICY_DECISION_LABEL = {
    allow: '放行',
    ask: '需审批',
    deny: '拦截',
  };

  const EVENT_LABELS = {
    run_created: '创建任务',
    run_resumed: '恢复运行',
    run_followup_queued: '追问排队',
    run_followup_started: '继续追问',
    run_cancel_requested: '请求熔断',
    run_cancelled: '已熔断',
    context_compacted: '上下文压缩',
    main_agent_started: '主脑启动',
    subagent_defined: '定义专家',
    subagent_spawned: '派发子代理',
    subagent_message_sent: '主→子指令',
    subagent_replied: '子→主汇报',
    subagent_failed: '执行异常',
    subagent_cancelled: '已取消',
    tool_call: '工具调用',
    permission_changed: '权限变更',
    workspace_changed: '工作区切换',
    circuit_breaker: '失败熔断',
    approval_required: '请求审批',
    approval_resolved: '审批完成',
    checkpoint_rolled_back: '文件回滚',
    worktree_merged: 'Worktree 合并',
    subagent_resumed: '子代理恢复',
    run_failed: '运行失败',
    run_completed: '交付完成',
    plan_submitted: '计划待批',
    plan_approved: '批准计划',
    plan_revision_requested: '修改计划',
    steering_received: '实时纠偏',
    steering_applied: '纠偏生效',
    doom_loop_triggered: '空转熔断',
    policy_decision: '策略判定',
    completion_gate_blocked: '完成门禁拦截',
  };

  const PACE_MODES = [
    { id: 'fast', label: '极速', desc: '单代理直办 · 最多 16 轮 · 省钱高效' },
    { id: 'standard', label: '标准', desc: '最多 6 个子代理 · 主 32 轮 / 子 24 轮 · 均衡可控' },
    { id: 'deep', label: '深度', desc: '最多 12 个子代理 · 主 50 轮 / 子 36 轮 · 深度闭环' },
  ];

  const PERMISSION_MODES = [
    { id: 'read_only', label: '仅可查看', desc: '只读分析工作区，禁止修改文件与执行命令', icon: 'shieldCheck' },
    { id: 'workspace_write', label: '工作区内修改', desc: '允许在当前工作区内读写代码与运行测试', icon: 'shieldEdit' },
    { id: 'full_access', label: '完全权限', desc: '允许读写本地任意路径与执行 Shell 命令', icon: 'shieldAlert' },
  ];

  const ICONS = {
    cpu: '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M9.5 3v4M14.5 3v4M9.5 17v4M14.5 17v4M3 9.5h4M3 14.5h4M17 9.5h4M17 14.5h4"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    folder: '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/>',
    file: '<path d="M6 3h8l4 4v14H6V3Z"/><path d="M14 3v5h4M9 13h6M9 17h4"/>',
    code: '<path d="m8 7-4 5 4 5M16 7l4 5-4 5M13.5 5l-3 14"/>',
    activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    box: '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/>',
    download: '<path d="M12 4v11M7.5 11.5 12 16l4.5-4.5M5 20h14"/>',
    send: '<path d="M12 19V5M5 12l7-7 7 7"/>',
    copy: '<rect x="8" y="8" width="11" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h2"/>',
    x: '<path d="m6 6 12 12M18 6 6 18"/>',
    rotate: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    octagon: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    terminal: '<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>',
    shieldCheck: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
    shieldEdit: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M12 8v4M12 16h.01"/>',
    shieldAlert: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><line x1="12" y1="8" x2="12" y2="13"/><line x1="12" y1="16" x2="12.01" y2="16"/>',
    chevronUp: '<path d="m18 15-6-6-6 6"/>',
    chevronRight: '<path d="m9 18 6-6-6-6"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    sidebar: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
    refresh: '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>',
    trash: '<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>',
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    paperclip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    receipt: '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z"/><path d="M8 7h8M8 11h8M8 15h5"/>',
    bookmark: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
    sliders: '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="2" y1="14" x2="6" y2="14"/><line x1="10" y1="8" x2="14" y2="8"/><line x1="18" y1="16" x2="22" y2="16"/>',
  };


  const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '');
  const KBD_SEARCH = IS_MAC ? '⌘K' : 'Ctrl+K';


  function icon(name, size = 15) {
    const paths = ICONS[name] || ICONS.cpu;
    return `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  }


  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));
  }

  function formatNumber(n) {
    return new Intl.NumberFormat('zh-CN').format(Number(n) || 0);
  }

  function formatCompactTokens(n) {
    const num = Number(n) || 0;
    if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
    if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
    return String(num);
  }

  function formatBytes(bytes) {
    const b = Number(bytes) || 0;
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / (1024 * 1024)).toFixed(2)} MB`;
  }

  function shortTime(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso);
      return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    } catch (e) {
      return '';
    }
  }

  function formatDurationRun(run) {
    if (!run || !run.created_at) return '--';
    const start = Date.parse(run.started_at || run.created_at);
    const end = run.finished_at ? Date.parse(run.finished_at) : Date.now();
    if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '--';
    const sec = Math.max(0, Math.round((end - start) / 1000));
    if (sec < 60) return `${sec}s`;
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}m ${s}s`;
  }

  function workspaceFolderName(wsPath) {
    if (!wsPath) return '本地空间';
    const parts = String(wsPath).replace(/\\/g, '/').split('/').filter(Boolean);
    if (parts.length >= 2 && parts[parts.length - 1] === 'workspace') {
      return parts[parts.length - 2].slice(0, 18);
    }
    return parts[parts.length - 1] || '本地空间';
  }

  function isActive(run) {
    return Boolean(run && (run.status === 'running' || run.status === 'queued'));
  }


  window.MJ.constants = {
    PERSONAS,
    STATUS_LABEL,
    TASK_STATUS_LABEL,
    POLICY_DECISION_LABEL,
    EVENT_LABELS,
    PERMISSION_MODES,
    PACE_MODES,
    ICONS,
    IS_MAC,
    KBD_SEARCH,
    icon,
    escapeHtml,
    formatNumber,
    formatCompactTokens,
    formatBytes,
    shortTime,
    formatDurationRun,
    workspaceFolderName,
    isActive,
  };
})();

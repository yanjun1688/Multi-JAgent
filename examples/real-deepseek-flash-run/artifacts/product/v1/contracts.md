# DeskFlow 功能与接口契约

版本 1.0.0　｜　契约源：`requirements/requirements.json`（REQ-001~009 / AC-001~020 / BR-01~08 / NFR-001~007）
约束力：本文件是 ui_design / frontend / backend / qa 的共同契约。**不得增删状态、优先级、分类枚举**；与服务端实现冲突时以本文件 + requirements.json 为准。

## 1. 领域实体

时间格式：全部时间戳为 **UTC ISO-8601 秒精度**，形如 `2026-01-31T08:00:00Z`（固定宽度，可字符串比较）。存储、API 传输均用此格式；本地化展示是前端职责。ID 均为正整数。

### 1.1 users
| 字段 | 类型 | 约束 / 默认 | 说明 |
| --- | --- | --- | --- |
| id | INTEGER | PK AUTOINCREMENT | |
| username | TEXT | UNIQUE NOT NULL，3–32，`[a-z0-9_.-]` | 登录名，小写 |
| password_hash | TEXT | NOT NULL | `pbkdf2_sha256$<iters>$<salt_hex>$<hash_hex>`，iters=120000，`hashlib.pbkdf2_hmac`，不存明文 |
| display_name | TEXT | NOT NULL，1–40 | 中文显示名 |
| role | TEXT | NOT NULL，枚举 `employee` / `agent` / `manager` | 角色 |
| team | TEXT | NULL | 部门，可空 |
| created_at | TEXT | NOT NULL | UTC ISO |

### 1.2 tickets
| 字段 | 类型 | 约束 / 默认 | 说明 |
| --- | --- | --- | --- |
| id | INTEGER | PK AUTOINCREMENT | |
| code | TEXT | UNIQUE NOT NULL | `DF-` + 6 位零填充 id，如 `DF-000012`；插入后回填 |
| title | TEXT | NOT NULL，1–120 字符 | |
| description | TEXT | NOT NULL，10–4000 字符 | 纯文本，无附件 |
| category | TEXT | NOT NULL，枚举见 §1.6 | |
| priority | TEXT | NOT NULL，枚举 `low`/`medium`/`high`/`urgent`，默认 `medium` | |
| status | TEXT | NOT NULL，枚举 `new`/`in_progress`/`resolved`/`closed`，默认 `new` | |
| requester_id | INTEGER | NOT NULL FK users.id | 提交人 = 创建时的登录用户 |
| assignee_id | INTEGER | NULL FK users.id | 受理人，仅可为 agent/manager |
| created_at / updated_at | TEXT | NOT NULL | updated_at 在任何字段/状态/评论写入时刷新 |
| first_response_at | TEXT | NULL | 首次 `new→in_progress` 时刻 |
| resolved_at / closed_at | TEXT | NULL | 解决 / 关闭时刻 |
| resolution_note | TEXT | NULL，≥5 字符 | 解决说明，对提交人可见 |
| sla_response_due / sla_resolve_due | TEXT | NOT NULL | `created_at + 目标小时` |

索引：`code`(unique)、`status`、`requester_id`、`assignee_id`、`priority`、`created_at`。

### 1.3 comments
`id` PK；`ticket_id` FK NOT NULL；`author_id` FK NOT NULL；`body` TEXT NOT NULL（1–2000 字符，服务端 strip 后校验）；`is_internal` INTEGER NOT NULL DEFAULT 0（0/1）；`created_at`。索引 `(ticket_id, created_at)`。

### 1.4 ticket_events（只增不改不删）
`id` PK；`ticket_id` FK；`actor_id` FK；`action` NOT NULL ∈ `created` / `claimed` / `priority_changed` / `assigned` / `unassigned` / `resolved` / `closed` / `reopened` / `commented`；`from_value` TEXT NULL；`to_value` TEXT NULL；`note` TEXT NULL；`visibility` TEXT NOT NULL DEFAULT `public` ∈ `public` / `internal`；`created_at`。索引 `(ticket_id, created_at)`。
- 内部备注产生的 `commented` 事件必须 `visibility='internal'`，`note` 留空（不落地备注正文，避免二次泄露）。

### 1.5 sessions
`token` TEXT PK（`secrets.token_urlsafe(32)`）；`user_id` FK；`created_at`；`expires_at`（默认 +7 天）。Cookie 名 `deskflow_session`，属性 `HttpOnly; SameSite=Lax; Path=/`（本地 http 下不加 Secure）。

### 1.6 枚举与显示标签
| 枚举 | 值 → 中文标签 |
| --- | --- |
| status | new→新建，in_progress→处理中，resolved→已解决，closed→已关闭 |
| priority | urgent→紧急(4)，high→高(3)，medium→中(2)，low→低(1)（括号为排序权重） |
| category | `账号与权限`、`硬件`、`网络与 VPN`、`软件与许可`、`邮箱与协作`、`其他`（6 项，API 直接收发中文字面量） |

SLA 目标（首次响应 / 解决）：urgent 1h/4h，high 4h/24h，medium 8h/48h，low 16h/72h。

### 1.7 派生统计口径（唯一实现处：服务层 `sla.py`；前后端不得自行重算）
- 窗口 `window = due - created_at = 目标小时 × 3600` 秒。
- `active_deadline`：`status='new'` → `sla_response_due`；`status in (in_progress)` → `sla_resolve_due`；`status in (resolved, closed)` → `null`（`risk='none'`，不参与任何 SLA 计数）。
- `remaining_seconds = round(active_deadline - now)`；`remaining_ratio = remaining_seconds / window`（保留 4 位）。
- `risk`：`remaining_seconds < 0` → `breached`；`remaining_ratio < 0.25` → `near`；否则 `ok`；`active_deadline` 为空 → `none`。
- 截止时间重算：**修改优先级时，按新目标从 `created_at` 重新计算两个 due**（已 resolved/closed 的工单同样重算，但不影响其 `risk='none'`）。
- `avg_resolve_hours`：对 `resolved_at IS NOT NULL` 的工单（resolved + closed）取 `(resolved_at - created_at)/3600` 的算术平均，保留 2 位；样本为 0 时返回 `0.0` 且 `resolved_sample=0`。
- 最近 7 天（`days` 默认 7，范围 1–30，含今天）按 **UTC 日期** 分桶：`created` 按 `created_at`，`resolved` 按 `resolved_at`，桶按日期升序、长度恒为 `days`，无数据补 0。

## 2. HTTP API 契约

前缀 `/api`。请求体与响应体均为 `application/json; charset=utf-8`。所有成功响应 2xx，错误响应体统一为：

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "标题不能为空", "fields": { "title": "标题不能为空" } } }
```
`message` 必须为中文且可操作；`fields` 仅在字段级校验错误时出现（可为 `{}`）。

| 方法 | 路径 | 权限 | 请求 | 成功响应 | 主要错误 |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/health` | 公开 | — | 200 `{"status":"ok","version":"1.0.0","time":"<UTC ISO>"}` | — |
| POST | `/api/auth/login` | 公开 | `{username, password}` | 200 `{user:{id,username,display_name,role,team}}` + Set-Cookie | 401 `INVALID_CREDENTIALS`；400 `VALIDATION_ERROR` |
| POST | `/api/auth/logout` | 登录用户 | — | 200 `{"ok":true}`，清除 Cookie 并删 session 行 | 401 `UNAUTHENTICATED` |
| GET | `/api/auth/me` | 登录用户 | — | 200 `{user:{...}}` | 401 `UNAUTHENTICATED` |
| GET | `/api/auth/demo-accounts` | 公开（仅演示） | — | 200 `{accounts:[{username,password,display_name,role}]}` | — |
| POST | `/api/tickets` | 任何登录用户 | `{title, description, category, priority}` | 201 `{ticket:{...}}` | 400 `VALIDATION_ERROR`（含 fields）；401 |
| GET | `/api/tickets` | 登录用户（employee 强制 `scope=mine`） | 见 §2.2 | 200 `{items:[TicketListItem], total, page, page_size}` | 400 `VALIDATION_ERROR`；401；403（employee 请求 `scope=all` 不报错，静默降级为 mine） |
| GET | `/api/tickets/{code}` | 提交人 或 agent/manager | — | 200 `{ticket:TicketDetail, events:[Event], comments:[Comment]}` | 403 `FORBIDDEN`（不泄露任何工单内容）；404 `NOT_FOUND` |
| POST | `/api/tickets/{code}/claim` | agent / manager | — | 200 `{ticket}` | 409 `ALREADY_CLAIMED`；409 `INVALID_TRANSITION`（非 new 且无受理人）；403；404 |
| POST | `/api/tickets/{code}/priority` | agent / manager | `{priority}` | 200 `{ticket}` | 400 `VALIDATION_ERROR`；409 `TICKET_CLOSED`；403 |
| POST | `/api/tickets/{code}/assign` | agent / manager | `{assignee_id: int\|null}` | 200 `{ticket}` | 400 `VALIDATION_ERROR`（非 agent/manager 用户或用户不存在）；409 `TICKET_CLOSED`；403 |
| POST | `/api/tickets/{code}/resolve` | agent / manager | `{resolution_note}`（≥5） | 200 `{ticket}` | 400 `VALIDATION_ERROR`；409 `INVALID_TRANSITION`（status≠in_progress）；403 |
| POST | `/api/tickets/{code}/close` | 仅提交人 | — | 200 `{ticket}` | 409 `INVALID_TRANSITION`（status≠resolved）；403 `FORBIDDEN` |
| POST | `/api/tickets/{code}/reopen` | 仅提交人 | `{reason}`（≥5） | 200 `{ticket}`（status→in_progress，assignee 不变） | 400 `VALIDATION_ERROR`；409 `INVALID_TRANSITION`（status≠resolved）；403 |
| GET | `/api/tickets/{code}/comments` | 同详情访问权 | — | 200 `{items:[Comment]}`（`created_at` 升序，按角色过滤） | 403；404 |
| POST | `/api/tickets/{code}/comments` | 有详情访问权 | `{body, is_internal?}` | 201 `{comment}` | 400 `VALIDATION_ERROR`（空白/超长）；403 `INTERNAL_NOTE_FORBIDDEN`（员工传 `is_internal=true`）；409 `TICKET_CLOSED` |
| GET | `/api/tickets/{code}/events` | 同详情访问权 | — | 200 `{items:[Event]}`（升序，employee 只见 `visibility='public'`） | 403；404 |
| GET | `/api/metrics/overview` | 仅 manager | `days`（默认 7） | 200 见 §2.5 | 403 `FORBIDDEN`；401 |
| GET | `/api/users` | agent / manager | `role`（缺省返回 agent+manager） | 200 `{items:[{id,username,display_name,role,team}]}` | 403 |
| GET | `/` | 公开 | — | 200 `text/html`（`app/static/index.html`） | — |
| GET | `/static/{path}` | 公开 | — | 200 静态文件 | 404 |
| GET | `/openapi.json` | 公开 | — | 200，paths 必须含 `/api/health` | — |

### 2.1 响应对象形状
- `TicketListItem`：`{id, code, title, category, priority, status, requester:{id,display_name}, assignee:{id,display_name}|null, created_at, updated_at, resolved_at|null, sla:{resolve_due, active_deadline|null, remaining_seconds|null, remaining_ratio|null, risk}}`。**列表项不含 description/comments/resolution_note**。
- `TicketDetail` = `TicketListItem` + `{description, resolution_note|null, first_response_at|null, closed_at|null, sla.response_due, sla.resolve_due, sla.breached_response: bool, sla.breached_resolve: bool}`。
- `Comment`：`{id, ticket_id, author:{id,display_name,role}, body, is_internal: bool, created_at}`。
- `Event`：`{id, ticket_id, action, actor:{id,display_name,role}, from_value|null, to_value|null, note|null, visibility, created_at}`。
- 所有对象中 `id` 为整数、布尔为 JSON `true/false`；**任何响应、日志、错误信息不得包含 `password_hash` 或明文口令**（`/api/auth/demo-accounts` 的演示口令除外，仅演示账号）。

### 2.2 `GET /api/tickets` 查询参数（概览下钻共用此参数集，禁止另起别名）
| 参数 | 取值 | 语义 |
| --- | --- | --- |
| scope | `mine` \| `all`（默认：employee→`mine`，agent/manager→`all`） | `mine` ⇒ `requester_id = 当前用户` |
| status | `open` \| `new` \| `in_progress` \| `resolved` \| `closed`（默认 `open`，`scope=mine` 时同样默认 `open`） | `open` ⇒ `status != 'closed'`（含 resolved） |
| priority | `low`\|`medium`\|`high`\|`urgent` | 等值 |
| category | 6 项中文字面量之一 | 等值 |
| assignee | `me` \| `unassigned` \| `<user_id>` | 受理人筛选 |
| sla | `near` \| `breached` \| `ok` | 仅对 `risk` 非 `none` 的工单生效（即隐含排除 resolved/closed） |
| q | ≤120 字符 | 在 `title`、`description`、`code` 上做大小写不敏感子串匹配（OR） |
| sort | `priority_created`（默认，scope=all）\| `updated_desc`（默认，scope=mine）\| `created_asc` \| `created_desc` | `priority_created` = 状态序(new,in_progress)→0、resolved→1、closed→2 升序，再 priority 权重降序，再 `created_at` 升序 |
| page | ≥1，默认 1 | 越界返回空 `items` 但 `total` 正确 |
| page_size | 1–100，默认 20 | >100 截断为 100；<1 或非整数 ⇒ 400 |

非法枚举值 ⇒ 400 `VALIDATION_ERROR`（`fields` 指明参数名）；未知参数忽略。`total` = 应用全部筛选后、分页前的总数；**AC-004 的“界面计数”与 AC-016 的“列表条数”都取 `total`**。

### 2.3 校验规则（服务端强制重校验；失败 400 + `fields`）
| 字段 | 规则 | 提示示例 |
| --- | --- | --- |
| title | strip 后 1–120 字符 | 标题不能为空 / 标题不能超过 120 个字符 |
| description | strip 后 10–4000 字符 | 问题描述至少 10 个字符 |
| category | 必须为 6 项枚举之一 | 请选择有效的工单分类 |
| priority | 必须为 4 项枚举之一 | 请选择有效的优先级 |
| comment.body | strip 后 1–2000 字符 | 评论内容不能为空 |
| resolution_note / reopen.reason | strip 后 ≥5 字符 | 解决说明至少 5 个字符 |
| assignee_id | 必须为存在的 agent/manager 用户 | 指派的受理人不存在或不可受理工单 |

### 2.4 状态机（服务层白名单，绕行禁止）
| 起点 | 触发 | 终点 | 附加效果 |
| --- | --- | --- | --- |
| — | `POST /api/tickets` | new | `first_response_at` 为空，写 `created` 事件 |
| new | `claim`（agent/manager） | in_progress | `assignee_id = 当前用户`；`first_response_at = now`（仅首次）；写 `claimed` 事件。已有受理人 ⇒ 409 `ALREADY_CLAIMED` 且不覆盖原受理人 |
| any（除 closed） | `priority` / `assign` | 不变 | 重算 SLA due；写 `priority_changed`（from→to 优先级）/ `assigned`/`unassigned` 事件 |
| in_progress | `resolve`（agent/manager） | resolved | `resolved_at = now`，`resolution_note` 落库；写 `resolved` 事件（`note` 存说明文本，`visibility='public'`） |
| resolved | `close`（仅提交人） | closed | `closed_at = now`；写 `closed` 事件 |
| resolved | `reopen`（仅提交人） | in_progress | 保留原 `assignee_id`（为空则回队列）；清空 `resolved_at`/`resolution_note`；写 `reopened` 事件（`note` = 原因） |
| closed | 任何状态/字段/评论写入 | — | 409 `TICKET_CLOSED`，不改数据 |
| 其他非法流转 | — | — | 409 `INVALID_TRANSITION` |

`closed` 为只读终态：不可评论、不可改优先级、不可指派、不可再流转。状态变更与事件写入必须在**同一事务**内完成。

### 2.5 `GET /api/metrics/overview` 响应
```json
{ "generated_at": "<UTC ISO>", "scope": "open",
  "open_total": 12, "closed_total": 5,
  "by_status": {"new":4,"in_progress":5,"resolved":3},
  "by_priority": {"low":2,"medium":4,"high":4,"urgent":2},
  "by_category": {"账号与权限":3,"硬件":2,"网络与 VPN":2,"软件与许可":2,"邮箱与协作":2,"其他":1},
  "sla_breached": 2, "sla_near": 3,
  "avg_resolve_hours": 6.35, "resolved_sample": 4,
  "daily": [{"date":"2026-01-25","created":2,"resolved":1}, "…共 days 项…"],
  "drill": {
    "open_total": "/api/tickets?scope=all&status=open",
    "closed_total": "/api/tickets?scope=all&status=closed",
    "by_status.new": "/api/tickets?scope=all&status=new",
    "by_priority.high": "/api/tickets?scope=all&status=open&priority=high",
    "by_category.硬件": "/api/tickets?scope=all&status=open&category=%E7%A1%AC%E4%BB%B6",
    "sla_breached": "/api/tickets?scope=all&status=open&sla=breached",
    "sla_near": "/api/tickets?scope=all&status=open&sla=near" } }
```
口径约定：`open_total`、`by_status`（仅 new/in_progress/resolved 三键，恒存在）、`by_priority`（恒 4 键）、`by_category`（恒 6 键）、`sla_breached`、`sla_near` 全部基于 `status != 'closed'`；`closed_total` 单独给出。**必须复用 `GET /api/tickets` 的同一筛选函数**实现，使 `drill[键]` 返回的 `total` 严格等于对应指标值（AC-016）。

## 3. 前端契约

### 3.1 路由（hash 路由，无构建链，单文件 `app/static/app.js`）
| hash | 页面 | 可见角色 | 备注 |
| --- | --- | --- | --- |
| `#/login` | 登录页 | 公开 | 展示演示账号列表；登录成功跳角色首页 |
| `#/my-tickets` | 我的工单 | 全部 | 固定 `scope=mine`；搜索/筛选/分页 |
| `#/tickets/new` | 新建工单 | 全部 | 4 字段表单 |
| `#/tickets/{code}` | 工单详情 | 有访问权 | 403/404 显示错误态 |
| `#/workbench` | 支持工作台 | agent / manager | 支持 hash 查询串，如 `#/workbench?status=open&priority=high&sla=near` |
| `#/overview` | 概览仪表盘 | manager | 卡片 `data-metric` 点击跳到 `#/workbench?…` |
| `#/` 或未知 | — | — | 按角色重定向：employee→`#/my-tickets`，agent→`#/workbench`，manager→`#/overview`；未登录一律 `#/login` |

employee 访问 `#/workbench` / `#/overview`：**不渲染操作入口**，直接显示中文无权限提示（`#forbidden` 区块），不循环重定向。

### 3.2 关键 DOM 标记（实现必须保留这些 id，QA/冒烟依赖）
- 全局：`#app`（根容器，必备）、`#nav`、`#nav-my-tickets`、`#nav-new-ticket`、`#nav-workbench`、`#nav-overview`、`#logout-btn`、`#toast`（`role="status" aria-live="polite"`）、`#error-banner`（`role="alert" aria-live="assertive"`）。
- 登录：`#login-form`、`#login-username`、`#login-password`、`#login-submit`、`#login-error`、`#demo-accounts`。
- 列表（我的工单 / 工作台共用组件）：`#filters`、`#filter-q`、`#filter-status`、`#filter-category`、`#filter-priority`、`#filter-assignee`、`#filter-sla`、`#sort-select`、`#list-count`（显示 `total`）、`#ticket-list`、`#ticket-empty`、`#pagination`、`#page-prev`、`#page-next`、`#page-info`。
- 行/卡片：`<li class="ticket-row" data-code="DF-000012">`，内含 `data-role` 化的操作按钮：`data-action="claim"`、`data-action="priority"`、`data-action="assign"`、`data-action="open-ticket"`；状态与优先级用 `<span class="badge" data-status="new">新建</span>` / `data-priority="high"`（**必须含中文文字，不得仅用颜色**）。
- 新建工单：`#ticket-form`、`#ticket-title`、`#ticket-description`、`#ticket-category`、`#ticket-priority`、`#ticket-submit`、`#ticket-form-error`。
- 详情：`#ticket-detail`、`#detail-code`、`#detail-status`、`#detail-priority`、`#detail-sla`、`#detail-assignee`、`#event-list`、`#comment-list`、`#comment-form`、`#comment-body`、`#comment-internal`（仅 agent/manager 渲染）、`#comment-submit`、`#comment-error`、`#action-claim`、`#action-resolve`、`#action-close`、`#action-reopen`、`#action-priority`、`#action-assign`、`#forbidden`。
- 概览：`#overview-cards`，每张卡片带 `data-metric="open_total|closed_total|by_status.new|by_priority.high|by_category.硬件|sla_breached|sla_near"` 与 `data-drill="<hash 链接>"`（可直接点击 `<a>`），`#overview-daily`。

### 3.3 状态与交互
- 数据区统一用 `data-state="loading|ready|empty|error"`；加载显示 `加载中…`，空态必须为中文（如 `当前筛选条件下没有匹配的工单，可调整筛选或清空搜索词`），错误态显示接口中文 `message` + 重试按钮。
- 表单提交：前端先做与 §2.3 一致的长度校验就地提示，4xx 时把 `error.fields` 逐字段填入 `aria-live` 区域，**不创建工单**。成功后跳转 `#/tickets/{code}` 并 toast `工单已提交，工单号 DF-000012`。
- 状态/字段操作成功后用返回的 ticket 就地更新 DOM，再刷新列表；失败用 `message` 展示（如 409 `该工单已被 li.wei 受理`）。
- 窄屏（≤640px）：`.ticket-table thead` 隐藏，`.ticket-row` 折行为卡片；`body` 不得出现横向滚动（NFR-006，375px 校验）。
- 键盘：登录、提交工单、评论、状态操作均可 Tab+Enter 完成；`:focus-visible` 有可见轮廓；所有控件有可见 `<label for>`。
- 顶部导航按角色渲染（employee 不渲染 `#nav-workbench` / `#nav-overview`；agent 不渲染 `#nav-overview`）。

### 3.4 安全与离线
- 所有来自 API 或用户输入的文本在插入 HTML 前必须经 `escapeHtml()`（至少转义 `& < > " '`）或改用 `textContent`；**禁止把未转义字符串拼进 `innerHTML`**。详情标题、描述、评论、活动说明、错误信息、用户名都在此列。
- 仅使用 `app/static/styles.css` 与 `app/static/app.js` 两个本地资源，**无 CDN、无外链字体/脚本、无 XHR 到跨域地址**；页面在无网络环境下仍可打开（数据来自同源 API）。
- `index.html` 必须含 `<div id="app"></div>` 并引用 `/static/styles.css` 与 `/static/app.js`。
- 会话失效（401）时清空本地视图并跳 `#/login`；不在 localStorage 保存口令。

## 4. 可测试性约定
- `app/main.py` 暴露 `create_app(db_path=None, *, seed=True) -> FastAPI` 与模块级 `app = create_app()`。
- 数据库路径优先级：显式 `db_path` 参数 > 环境变量 `DESKFLOW_DB` > `<workspace>/data/deskflow.db`；父目录不存在时自动创建。
- `seed=True` 写入 BR-08 演示数据（≥1 employee、2 agent、1 manager）；`seed=False` 只建表不写数据（QA 精确构造 SLA 场景用）。同库重复调用 `create_app` 必须幂等，不重复插种子。
- `StaticFiles` 挂载 `/static` → `app/static`；`GET /` 返回 `app/static/index.html`（`FileResponse`）。
- 测试命令：工作区根目录 `python -m pytest tests -q`；每个用例 `create_app(tmp_path / "x.db", seed=False)` 隔离，禁止共享库文件、禁止依赖上一个用例的数据。
- 依赖最小集：标准库 + `fastapi` + `uvicorn` + `pytest`（TestClient 需 `httpx`）。
- 必测硬断言清单：AC-002（400 字段级）、AC-007（403 且响应体不含标题/描述/评论正文）、AC-009（409 不覆盖受理人）、AC-012（employee 详情与评论响应体不含内部备注文本）、AC-014（closed 只读 → 409）、AC-016（overview 各指标 == 对应 `drill` URL 的 `total`）、AC-019（自动建库 + `/api/health`）、AC-020（同一 db 文件重建 app 后数据一致）。

## 5. 部署契约
- 启动：工作区根目录 `python -m uvicorn app.main:app`（平台通过 `deploy_local` 启动，应用代码内不得自行起服务或写 pid）。
- 启动后自检：`GET /api/health` → 200 且 JSON 含 `"status":"ok"`；`GET /` → 200 且 HTML 含 `id="app"`；`GET /openapi.json` → 200 且包含 `/api/health`。
- 存储：唯一持久化文件为 SQLite（默认 `<workspace>/data/deskflow.db`），首次启动自动建目录、建表、写种子；不依赖外部数据库、云服务、邮件或 IM。
- 单进程部署即可；如需可用 `PRAGMA journal_mode=WAL`，但不得引入额外的写锁假设。
- 冒烟项：登录三个演示账号 → 提交工单 → 工作台受理/改优先级 → 解决 → 员工关闭 → 概览下钻计数一致；375px 宽度无横向滚动；键盘可达。

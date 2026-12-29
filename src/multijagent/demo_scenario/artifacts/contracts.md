# DeskFlow 功能与接口契约 v1.0

> 产品经理起草，前端、后端、测试共同遵循。若实现需要偏离本契约，必须先更新本文件并在交接中说明。

## 1. 交付边界与运行契约

| 约定 | 值 |
| --- | --- |
| 后端入口 | `app/main.py`，暴露 `create_app(db_path=None, *, seed=True)` 与模块级 `app = create_app()` |
| 启动方式 | 工作区根目录执行 `python -m uvicorn app.main:app --host 127.0.0.1 --port <port>` |
| 数据文件 | 环境变量 `DESKFLOW_DB`；未设置时默认 `<workspace>/data/deskflow.db`；测试通过 `create_app(tmp_path/"x.db")` 隔离 |
| 健康检查 | `GET /api/health` → HTTP 200，JSON 中 `status = "ok"`、`service = "deskflow"`、`version = "1.0.0"` |
| 前端位置 | `app/static/index.html`、`app/static/styles.css`、`app/static/app.js`，后端同源托管：`/` 返回 HTML，`/static/*` 返回静态文件 |
| 接口文档 | `/openapi.json`、`/api/docs`（Swagger UI）；`/redoc` 关闭 |
| 自动化测试 | `tests/` 下 pytest 文件；工作区根目录执行 `python -m pytest tests -q` |
| 依赖 | fastapi、uvicorn、pydantic、httpx、pytest；无前端构建链、无外部运行时服务 |

## 2. 领域模型

### 2.1 Ticket

| 字段 | 类型 | 约束 / 说明 |
| --- | --- | --- |
| `id` | string | 主键，格式 `TK-\d{4,}`；种子 `TK-1033` ~ `TK-1042`；新单为当前最大数字 + 1 |
| `title` | string | 4–80 字符，去除首尾空白后校验 |
| `description` | string | 10–1000 字符，去除首尾空白后校验 |
| `priority` | enum | `low`、`medium`、`high`、`urgent`；中文标签 低/中/高/紧急 |
| `category` | enum | `account`、`hardware`、`network`、`software`、`other`；标签 账号与权限/设备与硬件/网络与连接/软件与应用/其他 |
| `status` | enum | `open`、`in_progress`、`resolved`；标签 待处理/处理中/已解决 |
| `requester` | string | 2–30 字符，默认 `陈予安` |
| `assignee` | string | 2–30 字符，默认 `待分配`；常用选项：待分配、林哲、周淼、许宁 |
| `created_at` | string | UTC ISO-8601，带 `Z` |
| `updated_at` | string | 任意写操作（含评论）后更新为当前 UTC 时间 |
| `resolved_at` | string \| null | 首次进入 `resolved` 时写入；离开 `resolved` 时清空；仅改优先级/处理人不清空 |
| `comment_count` | integer | 输出字段，评论总数 |
| `comments` | Comment[] | 仅详情接口与创建接口返回；列表接口不含评论正文 |

### 2.2 Comment

`id`（自增整数）、`ticket_id`、`author`（2–30 字符，默认 陈予安）、`body`（1–500 字符，去空白）、`created_at`（UTC ISO-8601）。详情中按 `id` 升序，即创建时间顺序。

### 2.3 Stats

| 字段 | 说明 |
| --- | --- |
| `total` | 全部工单数 |
| `open` / `in_progress` / `resolved` | 各状态数量 |
| `resolved_today` | `resolved_at` 的 UTC 日期等于当前 UTC 日期的已解决工单数 |
| `urgent_open` | `priority = urgent` 且 `status != resolved` 的工单数 |
| `sla_rate` | 已解决工单中 `resolved_at - created_at <= SLA_HOURS[priority]` 的占比 × 100，保留 1 位小数；无已解决工单时为 `100.0` |
| `by_priority` | 四个优先级键均存在，未出现为 0 |
| `by_category` | 五个分类键均存在，未出现为 0 |

**SLA_HOURS**：`urgent=4`、`high=8`、`medium=24`、`low=48`（自然小时）。

## 3. HTTP API 契约

所有请求与响应均为 JSON（`Content-Type: application/json`）；请求模型 `extra="forbid"`，未知字段返回 422。错误使用 FastAPI 默认结构：404 `{"detail":"工单不存在"}`，422 `{"detail":[...]}`。

| 方法 | 路径 | 请求 | 成功响应 |
| --- | --- | --- | --- |
| GET | `/api/health` | — | 200 `{status, service, version, time}` |
| GET | `/api/tickets` | 查询参数均可选：`status`、`priority`、`category`、`requester`、`q`（≤120） | 200 `TicketOut[]` |
| POST | `/api/tickets` | `{title, description, priority?, category?, requester?, assignee?}` | 201 `TicketDetail` |
| GET | `/api/tickets/{ticket_id}` | — | 200 `TicketDetail`；不存在 404 |
| PATCH | `/api/tickets/{ticket_id}` | 任意非空子集 `{status?, priority?, assignee?}` | 200 `TicketDetail`；空对象/全 null 422；不存在 404 |
| POST | `/api/tickets/{ticket_id}/comments` | `{body, author?}` | 201 `CommentOut`；不存在 404 |
| GET | `/api/stats` | — | 200 `StatsOut` |

### 3.1 列表查询规则

- 过滤条件之间为 AND；`requester` 为精确匹配（用于「我的请求」）。
- `q` 去空白后为空则忽略；非空时对 `title`、`description`、`id`、`requester`、`assignee` 做大小写不敏感的包含匹配（SQLite `LIKE` 对 ASCII 不敏感）。`%`、`_`、`\` 必须先转义，再使用 `ESCAPE '\'`，保证是字面匹配。
- 排序固定为：状态 `open(0) → in_progress(1) → resolved(2)`；同状态按优先级 `urgent(0) → high(1) → medium(2) → low(3)`；再按 `updated_at DESC, id DESC`。
- 默认页大小即全量（MVP 无分页）；`limit` 不属于契约。

### 3.2 请求字段校验

| 字段 | 规则 |
| --- | --- |
| `title` | 必填，4–80 字符（去空白后） |
| `description` | 必填，10–1000 字符 |
| `priority` | 创建默认 `medium`；仅四个枚举值 |
| `category` | 创建默认 `other`；仅五个枚举值 |
| `requester` | 2–30 字符，默认 `陈予安` |
| `assignee` | 2–30 字符，默认 `待分配` |
| PATCH | 至少一个字段非 null；`status`/`priority` 仅枚举值；`assignee` 2–30 字符 |
| 评论 `body` | 1–500 字符；`author` 2–30 字符，默认 陈予安 |

### 3.3 示例

```http
POST /api/tickets
Content-Type: application/json

{
  "title": "新工单：设计素材库无法上传",
  "description": "上传 PSD 文件时一直停在 0%，小于 1MB 的文件也一样，影响项目交付。",
  "priority": "high",
  "category": "software",
  "requester": "陈予安"
}
```

响应 201（节选）：

```json
{
  "id": "TK-1043",
  "title": "新工单：设计素材库无法上传",
  "priority": "high",
  "category": "software",
  "status": "open",
  "requester": "陈予安",
  "assignee": "待分配",
  "resolved_at": null,
  "comment_count": 0,
  "comments": []
}
```

## 4. 状态机

```text
open ──开始处理──▶ in_progress ──标记已解决──▶ resolved
 ▲                                             │
 └──────────────── 重新打开 ───────────────────┘
```

- 第一次进入 `resolved`：`resolved_at = now`。
- `resolved → open` 或 `resolved → in_progress`：`resolved_at = null`。
- 处于 `resolved` 时仅修改 `priority` / `assignee`：`resolved_at` 保持不变。
- 任何 PATCH/评论都更新 `updated_at = now`。
- 服务端不阻止任意状态互转（例如 open → resolved 允许）；前端主按钮按上述标准路径提供。

## 5. 前端行为与 DOM 契约

### 5.1 路由与数据加载

- Hash 路由：`#/overview`（默认）、`#/tickets`、`#/tickets?scope=mine`；`hashchange` 时切换视图、关闭浮层并重新加载列表。
- 启动时并行请求 `GET /api/stats`、`GET /api/tickets`、`GET /api/health`；进入列表或筛选变化时请求 `GET /api/tickets` + 查询参数。搜索输入 240ms 防抖，筛选与切换视图立即请求。
- 「我的请求」发送 `requester=陈予安`；搜索框当前值、下拉值与状态分段通过 `filterQuery()` 生成 URLSearchParams。
- 空状态：无匹配工单时显示说明与「清除筛选」；加载时显示骨架行；请求失败时显示错误与重试按钮；创建/状态更新/评论等写操作失败的提示不得导致已填内容丢失。

### 5.2 关键可测试标记

| 区域 | 必须存在的标记 / 行为 |
| --- | --- |
| 外壳 | `#app[data-app="deskflow"]`、`.skip-link[href="#main-content"]`、`#main-content`、`#toast-region[aria-live="polite"]` |
| 导航 | `[data-nav="overview"]`、`[data-nav="tickets"]`、`[data-nav="mine"]`；活动项 `.active` + `aria-current="page"` |
| 新建按钮 | `[data-action="new-ticket"]`，打开带 `#new-ticket-title` 的模态框 |
| 新建表单 | `#create-ticket-form`；字段 `#create-title`、`#create-description`、`#create-category`、`#create-requester`；单选 `name="priority"`；`#create-submit`；错误容器 `#error-title`、`#error-description`、`#error-requester`、`#form-error` |
| 详情抽屉 | `.drawer[role="dialog"][aria-modal="true"]`，标题 `#drawer-title`，关闭按钮 `[data-action="close-drawer"]` |
| 详情操作 | 状态推进 `[data-action="advance-status"]` + `data-next`；处理人 `#drawer-assignee`；评论表单 `#comment-form`、`#comment-body`、`#comment-submit` |
| 列表 | `#ticket-results`、`#ticket-count`、`#ticket-search`、`#filter-priority`、`#filter-category`、`#clear-filters-btn`；状态分段按钮 `[data-action="filter-status"]`；行/标题 `[data-action="open-ticket"][data-id]` |
| 总览 | 四个 `.stat-card`（待处理/处理中/已解决/SLA 达标率）、`.priority-row` 最多 3 条、`.compact-row` 最多 5 条、`.signal-row` 4 条 |
| 键盘/语义 | 对话框 `role="dialog"`、`aria-modal="true"`；Escape 关闭弹窗（优先）或抽屉；关闭后尽可能把焦点还给触发元素；可见 `:focus-visible` 样式 |

### 5.3 安全与离线

- 任何来自 API 或用户输入的文本插入 `innerHTML` / 属性前必须经 `escapeHtml`；多行文本用 `escapeMultiline`（先转义再替换换行）。不得用 `innerHTML` 插入未转义的内容。
- 不引用外部脚本、样式、字体、图片或 CDN；图标全部以内联 SVG 方式定义在 `app.js` 的 `ICON_PATHS`。
- 静态资源：`<link rel="stylesheet" href="/static/styles.css">`、`<script src="/static/app.js" defer></script>`、`<div id="app">`。

## 6. 视觉实现契约（来自 UI 设计）

- 关键令牌见 `design-system.json`：`brand=#16352F`、`canvas=#F2F0E9`、`surface=#FFFDF8`、`accent=#D7F274`、`ink=#17251F`、`danger=#B84C3A` 等；CSS 以 `--forest/--canvas/--surface/--lime/--ink` 等自定义属性落地。
- 字体栈只用系统字体：正文 `Segoe UI Variable / Microsoft YaHei`，展示数字 `Georgia / Palatino` 系，编号与 eyebrow 用 `Consolas / Cascadia Mono` 系。
- 断点：≤1280px 总览单列、隐藏提交人列；≤1080px 侧栏变顶栏；≤860px 指标卡两列、工具栏纵排、隐藏更新时间列；≤620px 表单单列、弹窗贴底、侧栏导航换行。
- 动效：骨架 shimmer、抽屉 slideIn、弹窗 modalIn、toast 淡入；`prefers-reduced-motion: reduce` 时全部缩短到 0.01ms。

## 7. 测试契约

- `tests/test_api.py`：契约校验、筛选/搜索（含通配符转义）、创建、状态机、转交、评论、统计、OpenAPI；使用 `tmp_path` 隔离数据库。
- `tests/test_ui.py`：首页与静态资源、关键 JS/CSS 契约、无障碍标记、离线自包含、404 JSON。
- `tests/test_acceptance.py`：按 REQ/AC 组织的端到端业务场景（含重启持久化）。
- 运行：工作区根目录 `python -m pytest tests -q`；QA 必须实际执行并产出 `test-results.json` 与 `test-report.md`。
- 前端语法检查：`node --check app/static/app.js`（若执行环境提供 Node）；后端语法检查：`python -m compileall -q app`。

## 8. 部署契约

- 运维交付：`Dockerfile`、`docker-compose.yml`、`.dockerignore`、`.github/workflows/ci.yml`、`deploy/runbook.md`、`deploy/smoke_test.py`、`README.md`。
- 容器将 `8765:8000` 映射到宿主，数据卷挂载 `/data`，设置 `DESKFLOW_DB=/data/deskflow.db`；进程以非 root 用户运行并提供 HEALTHCHECK。
- 本地部署由平台 `deploy_local` 工具执行：以 `python -m uvicorn app.main:app --host 127.0.0.1 --port <port>` 启动，`DESKFLOW_DB` 指向运行目录，轮询 `/api/health`，并验证首页、OpenAPI 与健康检查。

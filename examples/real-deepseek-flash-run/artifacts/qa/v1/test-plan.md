# DeskFlow 内部 IT 服务台 · 测试计划（QA 阶段）

## 1. 目标与范围

把 `requirements.json` 的 AC-001~AC-020、`product/contracts.md` §1–§5 的接口/口径契约，转成可重复执行的自动化测试，并给出可信的运行结果。测试只读应用代码，不改 app/ 与部署配置；所有断言以 `contracts.md` 为唯一契约源。

- 覆盖：健康与入口契约、认证与三角色权限、工单创建/校验/详情/列表（筛选·搜索·排序·分页）、状态机（受理·改优先级·指派·解决·关闭·重开）、评论与内部备注可见性、SLA 计算与风险分级、概览指标与下钻一致性、SQLite 持久化与重启幂等、前端静态外壳与可访问性/响应式/无外链要求。
- 不覆盖（范围内明确留给人工/运维冒烟）：真实浏览器渲染截图比对、375px 像素级视觉复核、真实并发压测（NFR-002 的 P95 目标由运维冒烟抽样）、邮件/附件/知识库等范围外功能（requirements.json `out_of_scope`）。
- 不验证实现细节：不 assert SQL 文本、不 assert 内部函数调用次数，只 assert 可观察的 HTTP 行为、响应体字段与静态文件内容。

## 2. 层次与用例分布

| 文件 | 层次 | 关注点 | 用例数 |
| --- | --- | --- | --- |
| `tests/conftest.py` | 设施 | 每例独立 SQLite（`tmp_path`）、角色客户端工厂、SLA 回填工具、统一取值助手 | 0 |
| `tests/test_api.py` | 接口/服务层 | 健康·OpenAPI·认证、创建与字段校验（AC-002）、列表筛选/搜索/排序/分页/非法参数、403 不泄露（AC-007）、409 受理冲突（AC-009）、内部备注过滤（AC-012）、closed 只读（AC-014）、SLA 三态（AC-015）、凭据不回显 | 21 |
| `tests/test_ui.py` | 静态/契约面 | HTML 外壳与锚点、静态资源 Content-Type、无 CDN/外链、escapeHtml 与无 eval、dialog/aria-modal/Escape、focus-visible、媒体查询、reduced-motion、前端调用的端点均真实存在于 `/openapi.json` | 8 |
| `tests/test_acceptance.py` | 端到端场景 | 以 AC 编号命名的主流程与边界：提单→受理→解决→关闭→重开、越权与只读、指标下钻、重启保留 | 15 |

合计 44 个用例（`python -m pytest tests -q`）。真实通过/失败/错误/跳过数量与耗时以 `run_tests` 生成的 `test-results.json`、`test-report.md`、`test-output.txt` 为准，本文档不复制机器结果。

## 3. 环境与入口

- 服务入口：工作区根目录 `python -m uvicorn app.main:app`；`create_app(db_path=None, *, seed=True)`，`DESKFLOW_DB` 覆盖默认 `<workspace>/data/deskflow.db`。
- 测试入口：工作区根目录 `python -m pytest tests -q`，`TestClient` 驱动（无需起 uvicorn 进程）。
- 隔离策略（RISK-06）：每个用例通过 `db_file` fixture 拿到 `tmp_path / "deskflow_test.db"`，`create_app(db_file)` 建库；不读取上一条用例留下的库，不写工作区 `data/`。
- 账号：`seed=True` 的 5 个演示账号（`zhang.min`/`zhao.lei` 员工、`li.wei`/`wang.fang` 工程师、`chen.jing` 负责人，口令 `deskflow123`，来自 `app.core.DEMO_ACCOUNTS`），口令不硬编码在断言字面量之外。
- SLA 场景构造：不等待真实时间。用 `backdate_ticket()` 直接把 `created_at`、`sla_response_due`、`sla_resolve_due` 回填到过去（UTC ISO 秒精度），按 `SLA_TARGET_HOURS` 精确造出 ok / near（剩余 <25%）/ breached（剩余 <0）三态。

## 4. AC → 用例追踪

| AC | 场景要点 | 主要落点 |
| --- | --- | --- |
| AC-001 | 提交生成唯一可读工单号、状态 new、"我的工单"与工作台均可见、详情含创建时间与提交人 | `test_acceptance.py::test_ac_001_submit_ticket_appears_in_my_list_and_workbench`；`test_api.py` 创建类用例 |
| AC-002 | 标题空/描述过短等 → 400 + 字段级中文错误，且不产生工单 | `test_api.py` 校验用例（`error.fields` 含 `title`/`description`）；`test_acceptance.py::test_ac_002_*` |
| AC-003 | "我的工单"只含本人工单 | `test_api.py` 列表作用域；`test_acceptance.py::test_ac_003_*` |
| AC-004 | 关键字命中标题/描述/工单号，列表条数与 `total` 一致 | `test_api.py` 搜索用例；`test_acceptance.py::test_ac_004_*` |
| AC-005 | 空结果为合法空态（200、`items=[]`、`total=0`），不报错 | `test_api.py` 空结果用例；`test_ui.py` 空态锚点 `ticket-empty` |
| AC-006 | 详情含字段齐备、活动历史、评论按时间升序 | `test_api.py` 详情结构用例；`test_acceptance.py` 主流程 |
| AC-007 | 非提交人员工 → 403，响应体不含标题/描述/评论 | `test_api.py` 越权用例（逐条断言标题/描述/评论标记不出现） |
| AC-008 | 工作台默认未关闭、可按优先级/状态/受理人/SLA 筛选、优先级优先排序 | `test_api.py` 筛选排序用例；`test_acceptance.py::test_ac_008_*` |
| AC-009 | 受理 → in_progress + 受理人 = 当前工程师 + 受理事件；再次受理 409 且不覆盖受理人 | `test_api.py` 受理冲突；`test_acceptance.py::test_ac_009_*` |
| AC-010 | 改优先级/指派立即生效并写活动历史，按新条件筛选结果随之变化 | `test_api.py` 优先级与指派用例；`test_acceptance.py::test_ac_010_*` |
| AC-011 | 评论 1–2000 字符成功并写事件；空白评论被拒 | `test_api.py` 评论校验；`test_acceptance.py` 评论场景 |
| AC-012 | 员工详情/评论接口响应体不含内部备注文本；工程师可见 `is_internal=true`；员工传 `is_internal=true` 被拒 | `test_api.py` 内部备注用例；`test_acceptance.py::test_ac_012_*` |
| AC-013 | 解决需 in_progress + 说明 ≥5 字符；否则 400/409 | `test_api.py` 解决用例；`test_acceptance.py` 主流程 |
| AC-014 | 提交人 close → closed；reopen 需原因回 in_progress；closed 只读（评论/优先级/指派 409） | `test_api.py` 只读用例；`test_acceptance.py::test_ac_014_*` |
| AC-015 | 概览含未关闭总数、状态/优先级/分类分布、SLA 超期数、临近数、平均解决耗时、近 7 天日增/日解决 | `test_api.py` 概览用例（含 near/breached 精确断言）；`test_acceptance.py::test_ac_015_*` |
| AC-016 | 概览各指标 == 对应下钻参数在 `/api/tickets` 的 `total` | `test_api.py` 与 `test_acceptance.py::test_ac_016_*`（逐指标比对） |
| AC-017 | 演示账号可登录、错误口令 401、未登录 401、刷新保持会话（复用同一 Cookie） | `test_api.py` 认证用例 |
| AC-018 | 员工越权（他人详情/受理/解决/概览）→ 403 | `test_api.py` 角色矩阵；`test_acceptance.py::test_ac_018_*` |
| AC-019 | 新路径自动建库建档 + 种子；`/api/health` 200 且含 `status=ok`；`seed=False` 不写账号 | `test_acceptance.py::test_ac_019_*`；`test_api.py` 健康用例 |
| AC-020 | 同一 DB 路径重建 app 后数据/时间戳一致，种子不重复 | `test_acceptance.py::test_ac_020_*`（重启 `create_app` 同路径） |

## 5. 重点边界设计

1. **SLA 三态**：按 `SLA_TARGET_HOURS`（urgent 1h/4h、high 4h/24h、medium 8h/48h、low 16h/72h）回填；`new` 看 `sla_response_due`、`in_progress` 看 `sla_resolve_due`；`resolved`/`closed` 的 `risk=none` 且不计入 SLA 统计（改优先级按 `created_at` 重算两个截止时间后再次断言）。
2. **状态机白名单**：`resolve` 对 `new` 工单、`claim` 对 `resolved/closed`、`reopen` 对非 `resolved` 均返回 400/409；`closed` 后任意写操作 409 且 `code` 属 `{TICKET_CLOSED, INVALID_TRANSITION}`（单一口径以 `contracts.md` §2.4 为准）。
3. **分页与上限**：默认 `page_size=20`；`page_size>100` 截断为 100；`page` 越界返回空 `items` 但 `total` 仍为分页前计数；`page`/`page_size` 非正整数 → 400 + `fields`。
4. **非法查询参数**：`status/priority/category/assignee/sla/sort` 任一非法 → 一次 400 + `fields` 键名与参数同名；未知参数忽略；员工传 `scope=all` 静默降级为 `mine`。
5. **请求体**：空体、非对象体、多余字段、空字符串、超长字段均 400 `VALIDATION_ERROR` 且 `fields` 有中文消息。
6. **不泄露**：403/404 响应体不含被保护工单的 `title`/`description`/评论正文；`/api/users`、`/api/auth/me`、详情响应不含 `password_hash`、`pbkdf2`。
7. **内部性**：内部备注与 `visibility='internal'` 事件在 SQL 查询层过滤，员工取到的 `comments`/`events` 中不出现对应 `id` 与正文。
8. **口径一致**：概览 `drill` 中的每个查询串直接回放给 `/api/tickets`，`total` 必须等于对应指标值（AC-016）；`by_status` 只含 `new/in_progress/resolved`，`closed` 单列 `closed_total`。
9. **幂等种子**：`create_app(path)` 连续两次后 `users` 仍为 5 行；`create_app(path, seed=False)` 后 `users` 为 0 行且 `/api/auth/demo-accounts` 不再提供账号（或登录 401，二者按实现保守断言）。
10. **前端静态契约**：`index.html` 的 `#app`/`#main-content`/`#toast-region`/4 个 `#nav-*` 与 `role=alert|status`；`styles.css` 的 `:focus-visible`、`prefers-reduced-motion`、`max-width:640px`、`overflow-wrap`/`min-width:0`、`[data-status]/[data-priority]/[data-sla]` 三重编码；`app.js` 的 `escapeHtml`、无 `eval(`/`new Function(`、`aria-modal`/`Escape` 焦点循环；三者均无 `http(s)://` 外链资源。

## 6. 进入 / 退出准则

- 进入：`app/main.py` 可导入且暴露 `create_app` 与 `app`；`app/static/*` 三件套存在；`requirements.txt` 依赖可安装。
- 退出（本阶段）：`python -m pytest tests -q` 全绿（0 failed / 0 error），无 skipped 掩盖的 AC；`test-results.json` / `test-report.md` / `test-output.txt` 由 `run_tests` 自动生成；无未关闭的 P0/P1 缺陷。
- 不退出条件：任一 AC 硬断言失败即视为实现违反契约，不得改测试迁就实现。

## 7. 缺陷分级与返工路由

| 级别 | 定义 | 处理 |
| --- | --- | --- |
| P0 | 入口不可用、越权泄露（AC-007/AC-012）、状态机被绕过、数据不持久、硬断言失败 | 立即 `finish_stage(status="blocked")`，`defects.target` 指向 `backend`/`frontend` 并附失败测试名与报错 |
| P1 | 契约字段缺失/口径不一致（AC-016）、错误体结构偏差、可访问性或 375px 规则缺失 | 同上，退回责任角色；不得弱化断言 |
| P2 | 文案、排序细节、非契约装饰性差异 | 记入 `handoff` 与运维冒烟项，不阻塞门禁 |

统一错误体 `{"error":{"code","message","fields"}}` 的结构偏差 → `backend`；`app/static` 锚点、转义、对话框可访问性、媒体查询缺失 → `frontend`；要求矛盾或无解 → `requirements`/`product`；375px/部署冒烟失败 → `devops`。

## 8. 交付物

- 测试资产：`tests/conftest.py`、`tests/test_api.py`、`tests/test_ui.py`、`tests/test_acceptance.py`。
- 文档产物：本文件 `test-plan.md`。
- 机器结果（由 `run_tests` 自动生成，QA 不手写）：`test-results.json`、`test-report.md`、`test-output.txt`。
- 交接：`finish_stage` 的 summary/handoff 写明真实通过/失败/错误/跳过数与耗时，并提醒 DevOps 执行 `deploy_local` 真实部署与冒烟。

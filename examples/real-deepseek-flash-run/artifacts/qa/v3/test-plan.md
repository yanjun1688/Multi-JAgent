# DeskFlow 内部 IT 服务台 · 测试计划（QA 阶段）

## 1. 目标与范围

把 `requirements.json` 的 AC-001~AC-020 与 `product/contracts.md` §1–§5 的接口/口径契约转成可重复执行的自动化测试，并给出可信结果。QA 只写 `tests/` 与本文档，不改 `app/`、不改部署配置、不为通过而弱化断言。

- 覆盖：健康与入口契约、认证与三角色权限、工单创建/字段校验/详情/列表（筛选·搜索·排序·分页）、状态机（受理·改优先级·指派·解决·关闭·重开）、评论与内部备注可见性、SLA 计算与风险分级、概览指标与下钻一致性、SQLite 建库与重启幂等、前端静态外壳与可访问性/响应式/无外链。
- 不覆盖（留给运维冒烟）：真实浏览器像素级视觉比对、375px 实际渲染复核、并发压测（NFR-002 的 P95 抽样）、明确范围外能力（邮件/IM/附件/知识库/导出/实时推送）。
- 不验证实现细节：不 assert SQL 文本、不断言内部函数调用次数，只断言可观察的 HTTP 行为、响应体字段与静态文件内容。

## 2. 层次与用例分布（共 47 例）

| 文件 | 层次 | 关注点 | 用例数 |
| --- | --- | --- | --- |
| `tests/conftest.py` | 设施 | 每例独立 SQLite（`tmp_path`）、角色客户端工厂 `clients()`、`backdate_ticket()`、`ok/login/user_of/ticket_of/items_of/users_of` 取值助手 | 0 |
| `tests/test_api.py` | 接口/服务层 | 健康·OpenAPI、401 与登录/登出/Cookie、口令哈希不回显、创建默认值与字段校验、分页与 `page_size` 截断、筛选/搜索/排序、非法参数 400、员工 scope 强制、详情结构、403 不泄露、受理冲突 409、改优先级重算 SLA、指派校验、解决校验、评论与事件、内部备注过滤、close/reopen 权限、closed 只读 | 20 |
| `tests/test_ui.py` | 静态/契约面 | 首页外壳与角色导航默认隐藏、静态资源 Content-Type 与缺失 404、无 CDN/外链、`escapeHtml` 与无 `eval`、dialog/aria-modal/Escape 与 closed 只读文案、`:focus-visible`/媒体查询/reduced-motion、状态与优先级「文字非仅颜色」、前端端点与 hash 路由在 `/openapi.json` 真实存在 | 8 |
| `tests/test_acceptance.py` | 端到端场景 | 按 AC 编号命名的业务场景（AC-001~AC-018 各 1 例，AC-019/AC-020 合并 1 例）：提单→受理→解决→关闭→重开、越权与只读、SLA 数据集与指标下钻、重启保留与种子幂等 | 19 |

运行入口：工作区根目录 `python -m pytest tests -q`。真实通过/失败/错误/跳过数量与耗时以 `run_tests` 生成的 `test-results.json`、`test-report.md`、`test-output.txt` 为准，本文档不复制机器结果。

## 3. 环境与入口

- 服务入口 `python -m uvicorn app.main:app`；`create_app(db_path=None, *, seed=True)`；`DESKFLOW_DB` 覆盖默认 `<workspace>/data/deskflow.db`。
- 测试用 `TestClient(create_app(db_file))`，不起真实进程；`db_file = tmp_path / "deskflow_test.db"`（每例独立，见 `db_file` fixture）。
- 演示账号（`seed=True`，口令 `deskflow123`）：`zhang.min`/`zhao.lei`（员工）、`li.wei`/`wang.fang`（工程师）、`chen.jing`（负责人）。
- SLA 场景构造：不等待真实时间。`backdate_ticket()` 直接回填 `created_at` + `sla_response_due` + `sla_resolve_due`（UTC ISO 秒精度），按 `app.core.SLA_TARGET_HOURS` 精确造出 ok / near（剩余 <25%）/ breached（剩余 <0）。

## 4. AC → 用例追踪（实际用例名）

| AC | 场景要点 | 用例（文件::函数） |
| --- | --- | --- |
| AC-001 | 提交生成 `DF-` 前缀工单号、status=new、我的工单与工作台均可见、详情含创建时间与活动历史 | `test_acceptance::test_ac_001_employee_submits_ticket`、`test_api::test_create_ticket_defaults_and_audit_event` |
| AC-002 | 空白/超长标题、过短描述、非法 category/priority → 400 + `VALIDATION_ERROR` + 中文字段错误，且不产生工单 | `test_acceptance::test_ac_002_title_and_description_validation`、`test_api::test_create_ticket_field_validation_returns_400` |
| AC-003 | 「我的工单」只含本人工单 | `test_acceptance::test_ac_003_my_tickets_only_contains_own`、`test_api::test_employee_scope_is_forced_to_mine` |
| AC-004 | 关键字命中标题/描述/工单号；`total` 与条数一致 | `test_acceptance::test_ac_004_keyword_search_and_filters`、`test_api::test_list_filters_search_and_priority_sort` |
| AC-005 | 无命中为合法空态（200、`items=[]`、`total=0`） | `test_acceptance::test_ac_005_empty_state_returns_empty_list` |
| AC-006 | 详情字段齐备、`sla` 含两个截止与 `remaining_seconds`、活动历史升序、评论升序 | `test_acceptance::test_ac_006_ticket_detail_exposes_progress`、`test_api::test_ticket_detail_shape_and_list_item_projection` |
| AC-007 | 非提交人员工 → 403，响应体不含标题/描述/评论 | `test_acceptance::test_ac_007_other_employee_gets_403_without_content_leak`、`test_api::test_detail_forbidden_for_other_employee_without_leakage` |
| AC-008 | 工作台默认未关闭、优先级/状态/受理人/SLA 筛选、默认排序（优先级→创建时间） | `test_acceptance::test_ac_008_workbench_queue_filters_and_default_sort`、`test_api::test_list_defaults_pagination_and_page_size_clamp`、`test_api::test_list_invalid_query_params_return_400_with_fields` |
| AC-009 | 受理 → in_progress + assignee + `first_response_at` + 事件；二次受理 409 且不覆盖受理人 | `test_acceptance::test_ac_009_claim_ticket_and_conflict`、`test_api::test_claim_sets_state_and_conflict_keeps_assignee` |
| AC-010 | 改优先级按新目标重算两个截止时间、指派生效，筛选与活动历史随之变化 | `test_acceptance::test_ac_010_priority_and_assign_change_visible_in_workbench`、`test_api::test_priority_change_is_staff_only_and_recalculates_sla`、`test_api::test_assign_validates_target_and_updates_workbench_filter` |
| AC-011 | 评论 1–2000 字符成功、空白/超长被拒；写入 `action=commented` 事件（作者+时间戳） | `test_acceptance::test_ac_011_comment_appears_with_author_and_event`、`test_api::test_comment_validation_and_audit_history` |
| AC-012 | 员工响应体不含内部备注正文与 `visibility=internal` 事件；agent/manager 可见；员工不能发内部备注 | `test_acceptance::test_ac_012_internal_note_visibility`、`test_api::test_internal_note_is_hidden_from_employee` |
| AC-013 | 解决需 in_progress；说明 <5 字符 400 + `fields.resolution_note`；resolved 后 SLA risk=none | `test_acceptance::test_ac_013_resolve_requires_note_and_sets_resolved`、`test_api::test_resolve_requires_in_progress_and_note_length` |
| AC-014 | 仅提交人可 close/reopen；reopen 需 ≥5 字符原因回 in_progress 并清 `resolved_at`；closed 后写操作一律 409 | `test_acceptance::test_ac_014_requester_closes_or_reopens_and_closed_is_readonly`、`test_api::test_close_and_reopen_are_requester_only`、`test_api::test_closed_ticket_is_read_only` |
| AC-015 | 已知数据集上精确断言未关闭总数、状态/优先级/分类分布、SLA 超期=2、临近=1、平均解决耗时、近 7 天序列 | `test_acceptance::test_ac_015_overview_metrics_on_known_dataset` |
| AC-016 | 概览指标值 == 对应下钻 `/api/tickets?...` 的 `total`（`drill` 逐键回放校验） | `test_acceptance::test_ac_016_metric_drill_matches_workbench_total` |
| AC-017 | 5 个演示账号、错误口令 401、缺字段 400、未登录 401、Cookie 会话与登出失效 | `test_acceptance::test_ac_017_demo_accounts_session_cookie_and_logout`、`test_api::test_login_demo_accounts_session_cookie_and_logout`、`test_api::test_unauthenticated_access_returns_401_with_error_body` |
| AC-018 | 员工调用受理/改优先级/指派/解决 → 403 且不含业务数据；员工访问概览 403 | `test_acceptance::test_ac_018_role_violations_return_403` |
| AC-019 | 新路径自动建目录/建表/写种子；`/api/health` 200 含 `status=ok`；`seed=False` 不写账号 | `test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data`、`test_api::test_health_and_openapi_expose_contract_paths` |
| AC-020 | 同一 DB 路径重建 `create_app` 后工单/评论/事件仍在，种子不重复（users 仍 5 行） | `test_acceptance::test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data` |
| NFR-003/005/006/007 | 无 CDN、转义入口、状态非仅颜色、焦点可见、媒体查询、reduced-motion | `test_ui` 8 个用例、`test_api::test_passwords_are_hashed_and_never_echoed` |

## 5. 重点边界设计

1. **SLA 三态**：new 看 `sla_response_due`、in_progress 看 `sla_resolve_due`、resolved/closed → `risk=none` 且不进 SLA 计数；改优先级后按 `created_at` 重算两截止时间并二次断言。
2. **状态机**：`resolve` 对 new、`reopen` 对非 resolved、`claim` 对非 new 均 400/409；closed 后任意写操作 409 且 `code ∈ {TICKET_CLOSED, INVALID_TRANSITION}`，且不新增评论/事件（前后快照比对）。
3. **分页与上限**：默认 `page_size=20`；`>100` 截断为 100 而非报错；越界 `page` 返回空 `items` 但 `total` 仍为过滤后总数；非正整数 → 400 + `fields`。
4. **非法查询参数**：`status/priority/category/assignee/sla/sort` 非法值 → 一次 400，`fields` 键名与参数同名；员工传 `scope=all` 静默降级为 `mine`。
5. **请求体**：空体、非对象、多余字段、空串、超长字段 → 400 `VALIDATION_ERROR` + 中文字段提示。
6. **不泄露**：403/404 响应体不含被保护工单的 title/description/评论正文；`/api/users`、`/api/auth/me`、详情响应不含 `password_hash`/`pbkdf2`/明文口令。
7. **内部性**：`visibility=internal` 事件与 `is_internal=1` 评论在查询层按角色过滤，员工侧连 `id`/正文都取不到。
8. **口径一致**：`drill` 每个查询串回放给 `/api/tickets`，`total` 必须等于对应指标；`by_status` 只含 new/in_progress/resolved，closed 单列 `closed_total`。
9. **幂等种子**：同路径 `create_app` 连续两次 users 仍 5 行；`seed=False` 只建表不写账号（其余用例因此可精确构造数据集）。
10. **前端静态契约**：`#app`/`#main-content`/`#toast-region`/角色导航默认 hidden；`:focus-visible`、`prefers-reduced-motion`、`max-width:640px`、`[data-status|data-priority|data-sla]`；`escapeHtml`、无 `eval(`/`new Function(`、`aria-modal`/`Escape`；三者无 `http(s)://` 外链资源；app.js 中出现的端点与 hash 路由均在真实 API/契约中可解析。

## 6. 进入 / 退出准则

- 进入：`app/main.py` 可导入并暴露 `create_app` 与模块级 `app`；`app/static/{index.html,styles.css,app.js}` 存在；`requirements.txt` 依赖可安装。
- 退出：`python -m pytest tests -q` 全绿（0 failed / 0 error / 0 skipped）；机器结果三件套由 `run_tests` 自动生成；无未关闭的 P0/P1 缺陷。
- 不退出条件：任一 AC 硬断言失败即视为实现违反契约，退回责任角色，不改测试迁就实现。

## 7. 缺陷分级与返工路由

| 级别 | 定义 | 处理 |
| --- | --- | --- |
| P0 | 入口不可用、越权或内部备注泄露（AC-007/AC-012）、状态机被绕过、数据不持久 | `finish_stage(status="blocked")`，`defects.target=backend/frontend` 并附失败测试名与关键报错 |
| P1 | 契约字段缺失/口径不一致（AC-016）、错误体结构偏差、可访问性或响应式规则缺失 | 同上退回；不得弱化断言 |
| P2 | 文案、排序细节、非契约装饰性差异、已裁定的非阻断偏差 | 记入 `handoff` 与运维冒烟项，不阻塞门禁 |

路由：错误体 `{"error":{"code","message","fields"}}` 结构与状态码 → `backend`；`app/static` 锚点/转义/对话框可访问性/媒体查询 → `frontend`；要求矛盾 → `requirements`/`product`；375px 或部署冒烟 → `devops`。

## 8. 已知偏差与裁定（不阻塞门禁）

1. **`GET /api/users` 对员工返回 200**：`contracts.md` §2 标注该端点「agent/manager」，实测已登录员工亦可读取（含 5 个种子账号的非敏感字段）。按操作者裁定保留现状（前端需用它渲染指派下拉），测试改为硬断言「任何角色都拿不到 `password_hash`/明文口令」，并在 AC-018 保留员工越权 403 的全部硬断言（受理/改优先级/指派/解决/概览）。→ 记为 P2，交由 backend 在下个迭代决定是否收紧为 403 并同步前端。
2. **登录凭据错误返回 401**（`INVALID_CREDENTIALS`），缺字段返回 400；与契约错误码表一致，测试按此断言。
3. **AC-011 事件断言口径**：只要求 `action=commented` 事件存在且带作者与时间戳，不强制事件内嵌评论正文（`contracts.md` §1.4 内部备注事件留空，实现口径统一）。
4. **AC-019/AC-020 合并为单用例**：两 AC 共享「同库重启」动作，合并后避免机械重复，断言分别覆盖建库+种子与重启保留+种子不重复。

## 9. 交付物

- 测试资产：`tests/conftest.py`、`tests/test_api.py`、`tests/test_ui.py`、`tests/test_acceptance.py`（共 47 例）。
- 文档产物：本文件 `test-plan.md`。
- 机器结果（`run_tests` 自动生成，QA 不手写）：`test-results.json`、`test-report.md`、`test-output.txt`。
- 交接：`finish_stage` 写明真实通过/失败/错误/跳过数与耗时，并提醒 DevOps 用 `deploy_local` 做真实部署与 375px/键盘冒烟。

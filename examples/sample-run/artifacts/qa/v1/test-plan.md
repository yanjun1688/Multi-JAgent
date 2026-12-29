# DeskFlow 测试计划 v1.0

> 测试工程师（Multi-JAgent · QA） · 依据：`requirements.json`、`backlog.json`、`contracts.md`、`ui-spec.md` 与前后端交付物

## 1. 测试目标与范围

验证 DeskFlow MVP 满足 AC-001 ~ AC-008 与接口/页面契约：工单读取、组合筛选、创建校验、详情查看、状态流转、转交、评论、统计与 SLA、持久化，以及前端静态可访问性、响应式与离线自包含。通过标准是 **自动化测试全部通过、无阻塞缺陷、交付证据完整**。

**范围内**：`/api/*` 行为与错误码；SQLite 持久化；静态页面与静态资源契约；业务验收场景；部署前健康与冒烟由运维阶段复核。

**不在本轮**：真实多用户并发压测、浏览器端视觉回归、安全渗透、第三方身份/通知/附件集成（均在需求中排除或属于后续迭代）。前端交互通过静态契约测试与 UI 走查验证，浏览器兼容目标为现代 Chromium/Firefox/Safari/Edge。

## 2. 测试策略与层次

| 层次 | 文件 | 关注点 | 用例数 |
| --- | --- | --- | --- |
| API 契约与边界 | `tests/test_api.py` | 健康、排序、组合筛选、搜索转义、创建与 422 校验、状态机、转交、评论、统计、OpenAPI | 30 |
| 前端静态契约 | `tests/test_ui.py` | 外壳与资源、真实 API 调用、安全转义、对话框语义、焦点/动效/响应式 CSS、无外链、404 JSON | 8 |
| 业务验收场景 | `tests/test_acceptance.py` | AC-001 ~ AC-008 的端到端流程，包括重启应用后的持久化 | 8 |
| **合计** | | | **46** |

所有测试通过 `create_app(db_path=tmp_path/...)` 使用独立临时数据库，互不污染；测试数据以 `tmp_path` 与 `TestClient` 隔离。AC 用例按验收标准原文命名 `test_ac_00X_*`，便于追溯。

## 3. 环境与入口

- Python 3.11+；依赖 fastapi、uvicorn、pydantic、httpx、pytest（见 `requirements.txt`）。
- 工作区根目录运行：`python -m pytest tests -q`（执行时当前目录即工作区，`app` 包可直接导入）。
- 辅助静态检查：`python -m compileall -q app`；如存在 Node，执行 `node --check app/static/app.js`。
- 测试不访问网络：唯一可能的网络是 `TestClient` 的内存传输；前端资源检查确保无外链。

## 4. 需求—用例追踪

| 验收 | 对应自动化测试（节选） | 说明 |
| --- | --- | --- |
| AC-001 总览指标 | `test_stats_counts_sla_and_distributions`、`test_seeded_tickets_are_sorted_active_first`、`test_ac_001_overview_metrics_reflect_current_queue` | 初始 10/3/3/4/2、SLA 75.0；界面指标卡一致性由静态契约与 UI 走查复核 |
| AC-002 检索筛选 | `test_filter_by_status_priority_category_and_requester`（6 组参数）、`test_search_matches_title_description_id_and_requester`、`test_search_treats_like_wildcards_as_literal_characters`、`test_ac_002_*` | 组合条件、四类搜索字段、大小写、`%`/`_` 字面量、空结果 |
| AC-003 创建校验 | `test_create_ticket_defaults_and_persistence`、`test_create_ticket_validation`（11 组非法输入）、`test_ac_003_*` | 默认值、空白剥离、编号递增、高优插入位置 |
| AC-004 详情与流转 | `test_ticket_lifecycle_sets_and_clears_resolved_at`、`test_patch_assignee_priority_and_reject_empty_or_unknown`、`test_ac_004_*` | 三次状态变化、`resolved_at` 语义、空更新 422、404 |
| AC-005 评论协作 | `test_comments_are_persisted_counted_and_timestamped`、`test_ac_005_*` | 序号、计数、时间、空白/超长 422、重启后仍在 |
| AC-006 SLA | `test_stats_counts_sla_and_distributions`、`test_stats_follow_a_new_ticket_through_to_resolution`、`test_ac_006_*` | 75.0 → 新增并解决紧急单 → 80.0；分布之和；今日解决 |
| AC-007 可访问/离线 | `test_ui.py` 全部 8 项、`test_ac_007_*` | html lang、skip-link、dialog/aria-modal/Escape、focus-visible、媒体查询、reduced motion、无 CDN/外链 |
| AC-008 持久化/部署 | `test_ac_008_*`、`test_openapi_and_swagger_docs_are_available`、`test_health_contract` | 重启不重复种子、数据保留；健康检查/文档；容器构建与真实部署由 DevOps 阶段复核 |

## 5. 重点测试设计

### 5.1 等价类与边界（创建工单）

- 标题：合法 4、80；非法空/空白、1–3 字、81 字。
- 描述：合法 10、1000；非法空白、1–9 字、1001 字。
- 优先级/分类/状态：每个合法枚举值；非法 `critical`/`unknown`/`closed` 返回 422。
- 额外字段 `extra_field` 被 `extra="forbid"` 拒绝；联系人 1 字与空白处理人 422。
- 合法创建后总数 +1、编号 `TK-1043`；再次创建为 `TK-1044`；无副作用失败（总数保持 10）。

### 5.2 状态机与统计不变量

- 新建 → 开始处理（`resolved_at` 为空）→ 标记已解决（写入）→ 仅改优先级（保持不变）→ 重新打开（清空）。
- 从 `resolved` 改回 `in_progress` 同样应清空 `resolved_at`（实现逻辑覆盖）。
- 评论后 `comment_count` 等于详情评论数且 `updated_at >= 操作前`。
- 任意时刻 `by_priority` 与 `by_category` 各值之和等于 `total`；`open + in_progress + resolved == total`；`0 <= resolved_today <= resolved`；`urgent_open` 等于紧急且未解决数。
- SLA 在大量工单下保持一位小数；无已解决工单返回 100.0（空库时统计接口返回零值，前端显示 100.0%）。

### 5.3 搜索与安全

- `LIKE` 中 `%`、`_`、`\` 转义：`q=%` 与 `q=_` 不得返回全部记录；大小写（`vpn` 匹配 `VPN`）不敏感；关键词覆盖标题、描述、编号、提交人、处理人。
- 动态文本渲染统一转义：静态测试断言 `escapeHtml(ticket.title)`、`escapeMultiline(ticket.description)`、`escapeMultiline(comment.body)` 等调用存在；所有 HTML 属性值经转义。
- 无外链 `<script src="http...">` / `<link href="http...">`；JS 中无 `http://`、`https://` 字符串；CSS 仅内联 data URI SVG。

### 5.4 前端与可访问性契约

- HTML：`lang="zh-CN"`、skip-link、`#app[data-app="deskflow"]`、toast `aria-live`、`noscript` 提示。
- JS：`role="dialog"`、`aria-modal="true"`、Escape 分支、hash 路由、真实 API 端点 `/tickets`、`/stats`、`/comments`、`/health`；`fetch(`${API_ROOT}${path}`)`。
- CSS：`:focus-visible`、`.sr-only`、`prefers-reduced-motion`、1080px 与 620px 断点、最小宽度与 `overflow-x:auto`；品牌令牌 `--forest`、`--lime` 存在。
- 静态资源 Content-Type 正确、体积非空；`/api/tickets/TK-0000` 返回 JSON 404。

### 5.5 持久化

- 使用同一数据库路径重新 `create_app`：新建工单和状态修改仍在，总数为 11（不是 21），种子未重复；统计随之保持。评论的跨重启保留在 `test_ac_005_*` 中验证。

## 6. 进入与退出准则

**进入**：前端与后端代码已交付；契约文档无未决歧义；工作区测试文件齐备。

**退出（全部满足）**：

1. `python -m pytest tests -q` 退出码 0，46 项通过、0 失败、0 错误、0 跳过；实际运行输出与 JUnit 结果一致。
2. `python -m compileall -q app` 成功；`node --check app/static/app.js` 成功（环境提供 Node 时）。
3. 无 P0/P1 未关闭缺陷；已知限制（无认证、SQLite 单实例、自然小时 SLA）已记录并被接受。
4. 测试报告含环境、命令、耗时、通过数、失败数及留档路径；由 DevOps 阶段再执行真实进程健康与冒烟检查。

## 7. 缺陷分级与返工路由

| 等级 | 定义 | 示例 | 默认责任角色 |
| --- | --- | --- | --- |
| P0 阻断 | 核心路径不可用、数据错误/丢失、安全漏洞 | 无法启动、创建 500、重启丢失数据、SLA 算错 | 后端 / 对应实现角色 |
| P1 严重 | 主要功能偏离契约但可绕过 | 筛选条件不生效、状态流转错误、明显 XSS | 后端 / 前端 |
| P2 一般 | 边界、提示、体验问题 | 文案、格式、次要响应式 | 前端 / 后端 |
| P3 建议 | 优化建议，不阻塞 | 视觉微调 | 记录后续 |

- 测试失败时 QA 不得修改应用代码来让测试变绿，也不得弱化测试断言；应通过 `finish_stage(status="blocked", defects=[...])` 指明 `target`（`frontend`/`backend`）与可复现证据。
- 编排器会作废责任阶段及其下游并带缺陷上下文返工，然后重新运行测试；返工次数超过预算则阻塞交付。后端测试（API/验收/统计/持久化）失败通常路由至 `backend`；UI 静态契约/可访问性/样式失败路由至 `frontend`。
- 测试自身的笔误、缺少用例或环境问题属于 QA 责任，在本阶段内修正后重跑。

## 8. 交付物

- 自动化测试：`tests/test_api.py`、`tests/test_ui.py`、`tests/test_acceptance.py`。
- 本计划：`test-plan.md`。
- 实际运行生成：`test-results.json`（机器可读，含用例名称/状态/耗时/失败信息）、`test-report.md`（可读摘要）、`test-output.txt`（原始输出）。后三者由平台 `run_tests` 工具基于真实 pytest/JUnit 执行生成，不由 QA 手写或改写。

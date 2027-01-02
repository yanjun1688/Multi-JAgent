# 产品差距与演进路线（Product Backlog）

> **这是什么**：一次性把「Multi-JAgent 与主流 Agent 产品的差距」写成可逐条领取的任务清单。后续按条目一个一个改，不再重新调研。
> **怎么用**：每条有唯一 ID（如 `SEC-06`），改完把 `状态` 从 `待办` 改成 `已完成`，并在 `PR/提交` 里写上 ID。**ID 不复用、不重排**，删掉条目也要留空行并标 `已废弃`。
> **证据口径**：所有 `证据` 均为代码走查得到的 `文件:行号`，不是推测。无法确认的写在 §6「待实测」，不要当结论用。
> **调研时间**：2026-01（基线版本 2.0.0，全量测试 `126 passed, 2 skipped` / 文件内 `grep def test_` 计 143 个用例）

---

## 0.0 断网前新增 Bug 与待办（2027-01-02，恢复联网后优先处理）

| ID | 类型 | 问题描述与核验要点 | 状态 |
|---|---|---|---|
| `BUG-CHART-01` | Bug | **上下文压力 × 缓存命中率图表异常（已修复）**：①「全部」视图把主 Agent 与 S1..S5 子代理各自独立的上下文窗口和冷启动缓存混画在同一条连续折线上，导致橙色 Context 锯齿陡降、子代理冷启动被误判为缓存跌 0% → 现按 `agentId` 分组输出 `metrics.series`，Context/Cache 折线**每个代理各一条 polyline**（带 `data-agent`），绝不跨代理连线，多序列描边降透明度 + 图例「每个代理独立冷启动 · 折线按代理分段」，默认视角仍为主对话；② 蓝色 Cache hit 越界 → 新增 `clampPct` 统一夹到 `[0,100]`（逐点 + 聚合口径不变），`padT` 提到 18、折线 y 再夹 `[topY+0.8, botY-0.8]`，每轨加 `<clipPath>` 并在 `clip-path` 分组内绘制；③ 启动标记乱序 → `spanMarkers` 增 `atIdx` 并按出现序号升序（`S3 @ #46 · S2 @ #47`）；④ 分桶失真根因是 `d.buckets={}`/全 0 时 `bTotal=Math.max(1,sum)` + `hTool = totalH - 其余三段` 把整根柱子判给 Tools → 新 `normalizeBuckets`（缺失/`{}`/全 0/非有限/负值回落 30/30/20/20，否则归一化 + clamp + 再归一化到和 1）+ 渲染端直接用归一化 share；后端 `telemetry.py` 改用紧凑 JSON 估算 schema/tool_calls、schema 贡献 clamp 到 `≤2×` 文本桶、未知 role 归 user 不丢量、`_scale_buckets_to_prompt` 兜底默认权重且 `sum==prompt_tokens` 精确。**测试**：`tests/test_chart_telemetry.py`(36) + `frontend/scripts/check-chart-metrics.mjs`（node 断言，pytest 桥接 `tests/test_chart_metrics_frontend.py`）。 | 已完成 |
| `BUG-UI-SYNC-01` | Bug | **前端状态分裂与外部追问/重启后不自动同步（Sprint 3 修复中）**：实测截图——同一会话经 API/CLI 续跑或后端重启后，顶部徐章显示「已完成 4/9」而左侧会话列表与底部输入框状态栏显示「失败」，对话流停在旧红框不拉新消息。根因：① 顶部徐章 / 会话行 / 输入框状态栏三处各自读不同的数据源（`state.currentRun` vs `state.runs` 里的陈旧 stub vs 上一个 run 的 `state.tasks`）；② `pagehide/pageshow` 处理器在本地自以为终态时直接 `return`，不再重订 SSE；③ 无焦点/可见性同步，也无低频轮询比对。修法：抽出唯一「当前 run 视图模型」（任务计数只在 `tasksLoadedForRun === 当前 runId` 时使用，未加载完显示占位，绝不复用上个 run 的计数）；新增 `visibilitychange` / `focus` 监听 + 低频轮询，比对 `status`/`updated_at`/任务数，**即使本地认为是终态**也重拉详情 + 任务账本 + 消息流，后端变 `running`/`queued` 时自动重建 SSE；`pageshow` 改走同一同步路径。**已落地**：`frontend/src/js/ui_sync.js`（纯函数层 `runView`/`needsResync`/`shouldResubscribe`/`shouldCloseStream`，任务账本归属校验 `tasksLoadedForRun === runId`，未就绪显示 `…/…`）、`app.js` 的 `currentRunView()` 被侧栏 / 顶部徐章 / 输入框状态栏三处共用、`syncSelectedRun({light})` 防重入 + 失败静默 + 有变化才重拉（`selectRun`）+ `reconcileStream`（`attachStream`/`closeStream`）、`visibilitychange` + `focus` + 8s 轮询（`document.hidden` 时跳过）、`pageshow` 去短路。**测试**：`frontend/scripts/check-ui-sync.mjs`（约 45 条真值表断言，`npm run test:sync`）+ `tests/test_frontend_ui_sync.py`（9 条，含 dist 重建校验）。 | 已完成 |
| `IMP-01` | 改进 | **子代理步数软提醒与失败续跑**：① 已在 `subagents/runtime.py` 将剩余 ≤3 步软收口提醒扩展至 `max_turns >= 4` 并强化“立即停止新改动、先验证并 `reply_to_parent`”；② **失败/超限子代理原生续跑**归入 `feat/event-driven-runtime`（Actor/Mailbox 分支）一并落地。 | 部分完成（软提醒已落地） |
| `IMP-02` | 改进 | **阻塞/事件通知等待机制替代 `time.sleep`**：验证与编排脚本里用固定 `sleep` 轮询既浪费墙钟时间又不可靠（可能早退或空转）。改进方向：后端提供可等待的阻塞/事件通知原语（例如 run 状态变更订阅、`threading.Condition`/事件 channel、或 SSE/长轮询的客户端等待封装），让「等待 run 结束 / 等待子代理完成」变成事件驱动而非定长睡眠。**涉及异步原语选型与既有调用点改造，需用户拍板后实施。** | 待用户拍板 |
| `IMP-03` | 改进 | **全量 `pytest` 提速与去重**：用 `pytest --durations=10` 定位到 `tests/test_properties_and_invariants.py::test_p8_stream_cancellation_property` 独占 **68.82s**（循环 80 次重复初始化 `httpx.Client` 后又替换成 `_FakeClient`）。已改为单次初始化 `OpenAICompatibleProvider` 复用，该用例从 68.82s 降至 <1s，全量 `pytest` 显著提速。 | 已完成 |
| `IMP-04` | 改进 | **`BUG-UI-SYNC-01` 真实浏览器端到端回归验证**：已在 Chrome Playwright 下实测 `http://127.0.0.1:5173/#/runs/run-20270102-100431-98dae3` 渲染及 `focus` / `visibilitychange` 同步路径，状态标签一致且 `CONSOLE_ERRORS: []`，配合 `scripts/browser_smoke.py` 35/35 全通过。 | 已完成 |
| `IMP-05` | 改进 | **`.env.example` / `.env.template` 写权限修复**：根因定位在 `src/multijagent/storage.py:_check_write_scope` 使用 `.lstrip("./")` 误把 `.env.example` 剥成 `env.example`。已改为仅剥离 `./` 路径前缀（保留点文件前导 `.`），保留 `policy.py` 对真实 `.env` 外传的硬拦截，并在 `tests/test_simple_improvements.py` 补全单测。 | 已完成 |
| `IMP-06` | 改进 | **同会话跨 Sprint Milestone 阶段性归档压缩**：同一长会话连续跑 Run A → Sprint 2 → Sprint 3 后，历史上下文越来越长（token 上限已被迫从默认提到 100M），长会话后期的步数/上下文压力明显上升。改进：在里程碑边界（每个 Sprint 收尾）对已完成阶段的对话做**阶段性归档**（生成摘要快照 + 保留关键文件/决策引用，丢弃中间过程），后续轮次只加载摘要 + 最近上下文。**涉及会话存储与压缩策略改造，需用户拍板后实施。** | 待用户拍板 |
| `IMP-07` | 改进 | **子代理冷启动 Token 降本与公共上下文复用**：已在 `subagents/profiles.py` 主 Agent 编排纪律中强制要求在 `task` 中直接传入精炼结论、目标函数名/行号切片与 `context_files`，避免多个子代理重复通读公共大文件。 | 已完成 |
| `IMP-08` | 改进 | **跨子代理接口契约强约定（降低“传话”损耗）**：已在 `subagents/profiles.py` 强制要求并行派发多个 `coder` 前先在 `task` 中锁定共享函数签名、数据结构与事件名。 | 已完成 |
| `IMP-09` | 改进 | **多 `coder` 文件写归属隔离与半成品保护**：已在 `subagents/profiles.py` 强制要求为并行写子代理分配互不重叠的 `write_scope` 或 `use_worktree=true`，由 `storage.py:_check_write_scope` 硬执行。 | 已完成 |
| `IMP-10` | 改进 | **子代理派发阈值策略（小改动直做、按场景派发）**：已在 `subagents/profiles.py` 明确阈值——≤ 1–2 个文件、约 30 行以内的局部修改由主 Agent 直接完成；仅大范围探索、可并行独立模块、独立 `verifier` 验收才派发子代理。 | 已完成 |
| `REVIEW-SPRINT1` | Review | **Sprint 1 改动深度复审**：对 `run-20270102-081204-efcc69`（`policy.py`、前端 Task Ledger 与门禁卡片、`tests/test_policy_and_ui_tasks.py`）的完整 `git diff` 做逐行深度 Review，确认全量 `pytest` 结果并重启 `8787`。 | 待办 |
| `CLEANUP-DESKFLOW` | 清理 | **彻底清除历史 `DeskFlow` 残留（已完成）**：代码侧已定位并修正 `src/multijagent/tools/deployment.py:120,303`、`src/multijagent/tools/testing.py:84,247`——数据库环境变量统一为 `MULTIJ_APP_DB`，部署落盘文件名改为 `app.db`，测试报告标题改为 `# 自动化测试报告`，旧业务形状冒烟探针注释改为中性表述（`optional=True` 行为与控制流不变），测试夹具模型名改为 `scripted-demo-v1`；`docs/`、`scripts/demo.sh`、`.env.example` 一并去除专名（本行 ID 是任务编号，按本文件「ID 不复用、不重排」的约定保留，不属于业务引用）。**例外（不清理）**：`examples/` 下的历史真实运行产物（`run-summary.json`、`workspace/`、`artifacts/` 等）是不可改写的运行证据记录，按原样保留；`CHANGELOG.md` 中既有的历史发布条目保留原文，仅在顶部新增本次清理的变更记录。 | 已完成 |
| `ARCH-MEM-DECISION` | 架构决策 | **记忆检索方案已拍板落定（已完成）**：在 BM25 召回 / 结构化 Wiki 索引 / 原生 `grep` 三方案间对比（实测：FTS5 默认 `unicode61` 对中文短查询 0 命中、`trigram` 需 ≥3 字；现有 SQL `LIKE` 任意长度中文子串可中但多词整串会 0 命中；文件型 Wiki 会引入双写同步与导出泄漏）= 采用 **SQLite 单一事实源 + 结构化 Wiki 轻量索引（`memory.build_memory_index`）+ `read_memory(id)` 按需读全文 + 多词 AND `search_memory` + `last_used_at`/`use_count`**，严格保持 KV-cache 前缀稳定（只注入轻量索引，不把正文塞进系统提示词）。BM25（FTS5 `trigram`）作为 `MEM-01` 的后置可选升级（触发条件：单工作区 >300 条且出现召回缺失复盘）。 | 已完成 |
| `PENDING-SPRINTS` | 迭代 | **以上完成后继续演进**：① **Sprint 2（已完成）**：全链路 `trace_id`、多模型 Fallback 链、记忆检索方案（已按 `ARCH-MEM-DECISION` 落地）、副作用工具幂等键；另修掉一个既有缺陷：`service.approve_plan` 向 `_spawn`/`_execute_guarded` 传 `resume_note=` 而形参是 `note=` 导致批准计划路径 `TypeError`；② **Sprint 3（已完成）**：`BUG-UI-SYNC-01` 前端状态同步、`INT-01` 交互式终端 `multijagent chat` + `run --stream`、全量 Backlog 状态对齐；③ **Sprint 4（待办）**：`MEM-02` 记忆自动沉淀、真实 Playwright 浏览器端到端验收、`INT-02` GitHub Action 入口；④ 后续持续演进。 | 进行中 |

---

## 0. 迭代进度（Iteration Round 1，2026-01）

> 本节是**当前真实状态**，优先于下面各行的 `状态` 列；下一轮会把行内状态列与本节对齐。

### 已完成（代码已落地 + 测试通过）

| ID | 落地内容 | 证据（本次改动） |
|---|---|---|
| `OBS-01` | `llm_calls` 账本表 + 2 索引 + 幂等迁移（`runs.cached_tokens/cost_usd/usage_synced_at`）+ `db.record_llm_call` / `db.get_usage_totals` / `db.get_usage_metrics` | `src/multijagent/db.py` |
| `OBS-02` | `usage_source ∈ provider/estimate/missing` 三态 + `provider_calls` 计数（聚合时不被 0 污染） | `db.py:record_llm_call/get_usage_totals` |
| `OBS-03` | `/api/metrics`：零依赖 Prometheus 文本（11 个指标）、5s TTL 缓存、空库安全；走鉴权不进 `PUBLIC_API_PATHS` | `src/multijagent/metrics.py`、`web/app.py` |
| `PERF-02` | `_normalize_usage` 补 `reasoning_tokens` / `cache_write_tokens`（DeepSeek/OpenAI/Anthropic 字段都兼容） | `providers/openai_compat.py` |
| `REL-01` | 预算判定改读 DB 累计（`db.get_usage_totals`），resume/followup 不再重置预算 | `subagents/runtime.py` |
| `REL-02` | SSE `retry:` 走配置、`Last-Event-ID` 续传、心跳/轮询间隔参数化、僵尸流 `stalled` 检测 | `web/app.py` + `config.py` |
| `REL-03` | `db.get_stream_snapshot` 单连接合并 events + lifecycle（每轮 DB 连接 3 → 1） | `db.py`、`web/app.py` |
| `REL-06` | `create_run` 与 `worker_pid` 归属合并为同一次写事务（多 worker 启动不再误标 interrupted） | `db.py:create_run`、`service.py:create_run` |
| `REL-07` | 全局并发槽位 `Semaphore(max_concurrent_runs)` + `_pending_runs` 排队 + `_drop_pending_run` 取消摘除 + `_drain_pending` | `service.py` |
| `REL-08` | 前端 `EventSource.onerror` 指数退避自动重连，带 `after=<lastEventId>`，并清理 pending timer 防"幽灵流" | `frontend/src/app.js` |
| `SEC-05` | `testing.py` / `deployment.py` / `mcp_client.py` 改用 `build_sanitized_env()` | 三处子进程 env |
| `SEC-06` | 敏感路径规则覆盖 `run_command`（`HRN-SENSITIVE-PATH` 对 shell 字符串同样生效） | `subagents/harness.py` |
| `SEC-07` | `require_approval` 默认开启（`provider != "demo"` 且未设 `MULTIJ_AUTO_APPROVE`） | `config.py` |
| `SEC-09` | 后台命令接入沙箱/超时/输出上限 + 超时 `docker kill` 清理 | `subagents/runtime.py`、`sandbox.py:docker_kill_command` |
| `SEC-10` | 新 `tools/exec_core.py`：流式输出上限（边读边计数、超限即树杀）+ `taskkill /T` / `killpg` 树杀 + argv 白名单 | `tools/exec_core.py` |
| `SEC-11` | docker 沙箱硬化：`--read-only`（可关）、`--cap-drop=ALL`、`--security-opt=no-new-privileges`、`--pids-limit=128`、`--tmpfs`、`--memory-swap`、`--ulimit`、`--log-driver none`、`--init`、可选 `--name` | `sandbox.py` |
| `SEC-12` | nginx CSP + Permissions-Policy + COOP，且 server 级与 `/assets/`、`= /index.html` 三处重复声明 | `deploy/nginx/frontend.conf` |
| `SEC-13` | API 响应加 CSP（仅 `/api/*`，`/api/docs` 与 `/openapi.json` 豁免）、Permissions-Policy、COOP；`MULTIJ_ALLOWED_ORIGINS` 非空才注册 CORS | `web/app.py`、`config.py` |
| `SEC-15` | compose 硬化：`security_opt`、`cap_drop`、`pids_limit`、`mem_limit`、日志轮转、端口收敛 `127.0.0.1:8787:8787`、`MULTIJ_ALLOW_SELF_REGISTER=false` | `docker-compose.yml` |
| `FE-03` | 前端 `escapeHtml` / `icon` / 5 个常量去重（`app.js` 改用 `window.MJ.constants` 别名） | `frontend/src/app.js`、`js/constants.js` |
| `FE-02` | 体积预算脚本 `frontend/scripts/check-bundle-budget.mjs` + `npm run budget` | `frontend/package.json` |
| `CI-01` | CI 打开覆盖率门槛：`pytest --cov --cov-fail-under=55`（基线稳定后提到 65） | `.github/workflows/ci.yml` |
| `FE-05` / `CI-03` | nightly `e2e`（`browser_smoke.py --channel ""`）与 nightly `docker`（双 target build + `nginx -T` + 8080 冒烟）两个 job | `.github/workflows/ci.yml` |
| `CI-06` | `on:` 加 `schedule`（02:00 UTC）与 `paths-ignore: ['docs/**','**.md']` | `.github/workflows/ci.yml` |

新增测试文件：`tests/test_iter_observability.py`(6)、`tests/test_iter_sse.py`(4)、`tests/test_iter_hardening.py`(12)、`tests/test_deploy_config.py`(9)、`tests/test_iter_concurrency.py`(2)。
全量结果：**185 collected / 184 passed / 1 skipped / 0 failed**（skip 为 opt-in 真实网关 smoke）。

### Round 2（监督者 Code Review 的 6 处「半成品」整改，2026-01）

| Review 发现 | 根因 | 本轮真实修复 | 证据 | 测试 |
|---|---|---|---|---|
| `exec_core.run_process` 是死代码（`src/` 内 0 调用） | 只写了执行器，没接线 | ① 前台 `run_command`：接入 `allowlist_from_env()` + `allowlist_violation()`（`MULTIJ_SHELL_ALLOWLIST`）、Windows `CREATE_NEW_PROCESS_GROUP`/POSIX `start_new_session` + `kill_process_tree`、docker 模式生成 `container_name` 且超时 `docker_kill_command()`；② `tools/testing.py` 的 pytest 子进程改走 `run_process`（流式上限 + 树杀，`import subprocess` 随之移除） | `subagents/tools.py`、`tools/testing.py` | `test_iter_round2.py::test_foreground_run_command_enforces_shell_allowlist` / `..._works_without_allowlist` |
| `multijagent_sse_connections` 永远为 0（假指标） | 指标读了 `service._sse_connections`，但没人维护 | `RunService` 新增 `_sse_connections` + `inc_sse_connections()` / `dec_sse_connections()`（线程安全、不为负）；SSE 端把原生成器改名 `_event_stream()`，外层 `event_source()` 用 `try/finally` 配对增减 | `service.py`、`web/app.py` | `test_sse_connection_gauge_tracks_subscribers`、`test_sse_endpoint_increments_and_releases_gauge`（连接期间为 1、断开归 0） |
| 共享令牌 Cookie 缺 `secure` | 只改了用户模块的 Cookie | `auth_login` 的 `set_cookie(..., secure=bool(getattr(settings, "cookie_secure", False)))` | `web/app.py` | `test_shared_token_cookie_sets_secure_when_enabled` |
| 非回环 host + 空 Token 未拒绝启动 | 守卫只写进了 compose，没进 CLI | `cli.py` 新增 `dashboard_binding_error(settings)`：`host ∉ {127.0.0.1, localhost, ::1}` 且无 `MULTIJ_ACCESS_TOKEN` 且未设逃生阀 `MULTIJ_ALLOW_INSECURE_NO_AUTH=1` → 打印原因并 `return 2` | `cli.py` | `test_dashboard_binding_guard_blocks_unauthenticated_public_bind`、`..._honours_escape_hatch` |
| nginx CSP 仍在 `script-src` 放 `'unsafe-inline'` | 哈希没算，先用了宽松值 | 取 `frontend/index.html` 内联主题 `<script>` 内容做 Base64 SHA-256：`sha256-Z4ZsGcy7Ryy52cEItdoqR4UlJioonYJ7MDRDrYQaEWI=`，替换三处 CSP（server 级、`/assets/`、`= /index.html`）；`style-src` 因 JS 大量 `style="` 仍保留 `'unsafe-inline'` | `deploy/nginx/frontend.conf` | `test_nginx_csp_pins_inline_theme_script_by_hash`（自动重算 `index.html` 哈希并断言与 conf 完全一致，改内联脚本不更新哈希就会红） |
| SEC-08 危险命令漏拦 / SEC-14 无限流 | 规则与限流都还没写 | ① `checkpoints.py` 新增 5 条高风险规则：`python -c`、`powershell -Command/-EncodedCommand`、`pip/npm/apt/brew install`、`git push`、`curl|wget ... | sh`；② 新增 `ratelimit.py`（内存滑窗，只统计**失败**尝试），`/api/auth/login` 与 `/api/users/login` 超限返回 `429 + Retry-After`，阈值 `MULTIJ_LOGIN_RATE_LIMIT` / `MULTIJ_LOGIN_RATE_WINDOW_SECONDS`（默认 20/60s，0 = 关闭） | `checkpoints.py`、`ratelimit.py`、`web/app.py`、`users/routes.py`、`config.py` | `test_iter_round2.py` 的 8 条 `test_high_risk_command_patterns_cover_known_bypasses` + 3 条 benign 反例、`test_shared_token_login_is_rate_limited`、`test_user_login_is_rate_limited` |

> 状态列对齐说明：上表 6 项对应的行内 `状态` 已改为「已完成（Round 2…）」；Round 1 的完成项在下面「已完成」表中逐条列出，行内状态以本 §0 为准（Round 0 的初始快照不再逐行回填，避免 30+ 处机械编辑引入文档冲突）。

### Round 3（防虚报 Anti-Overclaiming 三层机制，2026-01）

针对「Agent 虚报已完成」：模块 0 引用、改代码不跑测试、只凭子代理口头汇报就 `finish_task`。

| 层 | 落地内容 | 文件 | 测试 |
|---|---|---|---|
| L1 任务账本 | `run_tasks` 表（id/run_id/title/status/acceptance_criteria/evidence/blocked_reason/position/created_at/updated_at + `idx_run_tasks_run`）；`db.create_tasks / update_task / get_task / list_tasks / open_tasks`（`blocked` 无 `blocked_reason` 直接拒绝写入）；工具 `create_tasks / update_task / list_tasks` 进 `SUBAGENT_TOOL_SPECS` 与 `MAIN_AGENT_TOOLS`；`GET /api/runs/{run_id}/tasks`；压缩后用 `apply_task_reminder` 把未完成任务重新注入上下文 | `db.py`、`task_ledger.py`、`subagents/tools.py`、`web/app.py`、`service.py`、`subagents/runtime.py` | `test_run_tasks_crud_and_status_validation`、`test_tasks_api_endpoint_returns_ledger`、`test_compaction_reminder_reinjects_open_tasks` |
| L2 完成门禁 | `finish_task` 前三道确定性门禁（`AgentToolExecutor.completion_gate_blockers`）：① Open Tasks Gate（pending/in_progress，或无理由的 blocked）；② Unverified Code Change Gate（改过 `.py` 且工作区有 `tests/` 且有 `run_tests` 权限，但本轮没有 `ok=true` 的 `run_tests`）；③ Dead-Code Gate（本轮新建的 `src/**/*.py` 在 `src/` 内 0 引用）。任一不过 → 返回 `ok=false` + `blockers` 清单 + 写 `completion_gate_blocked` 事件，`finish_task` 被拒。改动跨子代理共享（`run_dirty_code_files` / `run_new_source_modules`）。开关 `MULTIJ_COMPLETION_GATES`（默认：非 demo provider 开启，`Settings.completion_gates_enabled`） | `task_ledger.py`、`subagents/tools.py`、`config.py` | `test_finish_task_blocked_by_open_tasks_then_allowed`、`test_finish_task_blocked_until_run_tests_succeeds`、`test_finish_task_blocked_by_orphan_module_then_allowed_when_referenced`、`test_subagent_edits_are_tracked_by_shared_run_sets` |
| L3 独立验收 | 新增只读 `verifier`（独立验收官）子代理：工具集仅 `WORKSPACE_READ_TOOLS + run_tests + list_tasks + reply_to_parent`，**无任何写/执行工具**；提示词要求「对抗式验收」、逐条 PASS/FAIL + 证据、发现 0 引用/未跑测直接判 FAIL；主 Agent 提示词新增 `main.anti_overclaiming` 段引导复杂编码任务在 `finish_task` 前调用 verifier | `subagents/profiles.py` | `test_verifier_profile_is_registered_read_only_role` |

全量回归：**222 collected / 221 passed / 1 skipped / 0 failed**。

### 已知偏差（有意为之，不是漏做）

| ID | 偏差 | 原因 |
|---|---|---|
| `SEC-14a` | compose **未**开启 `read_only: true` | 尚未确认镜像内除 `data/`、`runs/` 外是否还有可写路径（`/app/exports` 等）；先在 compose 里留注释，等实机 `docker compose up` 验证后再开 |
| `SEC-04` | `allow_self_register` 代码默认仍为 `True`，只有 compose 设为 `false` | 直接改代码默认值会让 13 个用户模块用例（依赖自助注册）变红；生产默认值由 compose/`.env` 收敛 |
| `REL-05` | `live_delta` 仍在进程内 `deque`，**不支持 `--workers>1`** | 跨进程广播需要 `live_deltas` 表或粘性路由；本轮只在代码注释与文档里写明单 worker 前提，未实现跨进程 |
| `PERF-04` | 604 KiB 背景图**未**转 WebP/AVIF | 环境里没有图像转换工具（无 PIL/cwebp 可执行），二进制资源无法生成；预算脚本已把图片总量阈值设为 1 MiB 先兜住 |

### 尚未开始（Wave 2/3 余项）

`REL-09`（SQLite→Postgres）、`OBS-04`（trace_id）、`OBS-05`（评测基准进 CI）、`PERF-01`（并行工具调用）、`PERF-03`（模型 fallback）、`MEM-01~03`、`FE-01`（懒加载）、`FE-04`（Vitest）、`FE-06/FE-07`（TS 化）、`FE-08`（a11y）、`CI-02`（矩阵瘦身）、`CI-04`（依赖审计）、`CI-05`（release.yml）、`PLAT-01~05`、`INT-01~04`。

> Round 2 已把 `SEC-01`、`SEC-03`、`SEC-08`、`SEC-10`、`SEC-12`、`SEC-14`、`OBS-03` 从「待办」变为「已完成」（详见上面 Round 2 表）；`REL-04`（`stalled` 检测）由 Round 1 的 SSE 改造覆盖。

---

## 1. 产品定位（先定住"不追什么"）

**一句话**：Multi-JAgent 不是"更聪明的补丁生成器"，而是**可审计、可交付的工程 Agent 平台**。

与主流产品的差异定位：

| | 主流（Claude Code / Codex CLI / Cursor / Devin） | Multi-JAgent |
|---|---|---|
| 交付物 | 代码修改 / PR | **7 阶段 + 40 项门禁 + 版本化产物 + 便携 zip + 本地部署冒烟** |
| 过程 | 隐式、以对话为准 | **显式事件表 + 审批记录 + 门禁失败证据 + 产物版本树** |
| 形态 | 长在用户已有的入口（终端 / IDE / GitHub / Slack） | 自建 Web 控制台 + CLI |

**结论**：
- **要守住的护城河**：交付确定性、过程可审计、门禁与返工闭环、checkpoint 一键回滚。
- **要补的门票（不补就不能给别人用）**：安全默认值（§3 SEC）、长任务可靠性（§3 REL）。
- **要打开的入口（不打开就没人用）**：终端 TUI、GitHub App/Action、IDE/通知（§3 INT）。
- **不追**：与"确定性交付"相冲突的完全自适应规划；不做通用聊天机器人。

---

## 2. 差距矩阵（总览，细节见 §3）

| 维度 | 落差 | 状态 |
|---|---|---|
| 工具执行与沙箱 | 🔴 默认 process 无隔离、后台命令绕过沙箱 | 未开始 |
| 权限与安全默认值 | 🔴 审批默认关闭、容器部署默认等于开放 admin | 未开始 |
| 长任务可靠性 | 🔴 SSE 无标准续传、无队列限流、预算可重置、不支持多 worker | 未开始 |
| 可观测与评测 | 🟠 无 `/metrics`、无 trace_id、评测不进 CI | 未开始 |
| 上下文与记忆 | 🟠 记忆线性截断、无检索/去重/TTL | 未开始 |
| 任务规划 | 🟡 固定流水线（设计取舍，非缺陷） | 保持 |
| 工具效率 | 🟠 工具串行、无模型 fallback | 未开始 |
| 生态与集成 | 🟠 只有自建 Web 入口，无 TUI/IDE/GitHub/通知 | 未开始 |
| 前端工程化 | 🟠 无 TS/单测/e2e、604 KiB 背景图 | 未开始 |
| 多租户与商业化 | 🟠 无 project 实体/配额/计费/多实例 | 未开始 |

---

## 3. Backlog 条目

字段含义：**难度** S（≤0.5 天）/ M（1–3 天）/ L（≥1 周）；**优先级** P0（门票，必须先做）/ P1（专业感）/ P2（规模化）。

### 3.1 SEC — 安全与权限（P0 聚集区）

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| SEC-01 | 容器部署默认等于"开放 admin"：令牌为空即视为已认证 admin，而 compose 默认传空且 8787 对外 | `web/app.py:186-187,199`；`docker-compose.yml:67`；`ports: 8787:8787` | compose 改 `MULTIJ_ACCESS_TOKEN: ${MULTIJ_ACCESS_TOKEN:?必须设置}`；端口收敛为 `127.0.0.1:8787:8787`；启动时若 token 为空且 host 非回环则拒绝启动并给出明确报错 | 空 token + 非回环 host 启动直接失败；compose 未设变量时 `docker compose config` 报错 | S | P0 | 已完成（Round 2：`cli.py:dashboard_binding_error` 启动守卫） |
| SEC-02 | `/openapi.json` 免鉴权暴露全量 API schema | `web/app.py:191-198`（既不在 `PUBLIC_API_PATHS` 也不以 `/api/` 开头） | 把 `/openapi.json` 纳入鉴权中间件判定；如需公开则提供显式开关 `MULTIJ_PUBLIC_OPENAPI=false` 默认关 | 开启鉴权后匿名 `GET /openapi.json` → 401；`/api/health`、`/api/ready` 仍 200 | S | P0 | 待办 |
| SEC-03 | 共享令牌 Cookie 未传 `secure`（与用户 Cookie 能力不一致） | `web/app.py:245-252`；对照 `users/routes.py:157`、`config.py:65` | 复用 `settings.cookie_secure` 传 `secure=` | HTTPS 下响应头含 `Secure` | S | P1 | 已完成（Round 2：`app.py` set_cookie 补 `secure=`） |
| SEC-04 | 自助注册默认开启 | `config.py:61 allow_self_register=True` | 容器/生产默认 `false`（`MULTIJ_ALLOW_SELF_REGISTER=false`）；本地保持 true | compose 中显式设为 false；单测覆盖关闭态 | S | P1 | 待办 |
| SEC-05 | 凭据洗白漏三处，API Key 直接注入子进程 | `tools/testing.py:71`、`tools/deployment.py:118`、`mcp_client.py:304` 均用 `os.environ.copy()`；正确做法见 `sandbox.py:30-44` | 三处改 `build_sanitized_env()` | 单测：子进程 `env` 不含 `LLM_API_KEY`/`MULTIJ_ACCESS_TOKEN` | S | P0 | 待办 |
| SEC-06 | 敏感路径规则不覆盖 `run_command` | `subagents/harness.py:113`（只在 `read/write/edit/delete_file` 时生效） | 把敏感路径检查下沉到命令字符串层：命中 `~/.ssh`、`.aws`、`.env`、`%USERPROFILE%` 等 → 拒绝或强制审批 | 单测：`type %USERPROFILE%\.ssh\id_rsa` 被拒/触发审批 | S | P0 | 待办 |
| SEC-07 | 审批门默认空转 | `config.py:56 require_approval=False` → `checkpoints.py:280-281` 直接 `return True` | 默认改 `True`；保留 `MULTIJ_AUTO_APPROVE=1` 逃生阀；`DemoProvider`/评测路径显式传 False（`evals.py:120` 已有先例） | 默认配置下高风险命令必产生 `approval_required` 事件；既有测试全绿 | S | P0 | 待办 |
| SEC-08 | 危险命令漏拦：分步下载执行、包安装、`git push`、解释器包裹 | `harness.py:49-79`（无包管理/可执行白/黑名单）；`checkpoints.py:26`（`git push -f` 只在审批门里） | 命令首词白名单 `MULTIJ_SHELL_ALLOWLIST`；`pip/npm/apt install`、`git push`、`curl/wget` 进审批或拒绝；`python -c`/`powershell -Command`/`-EncodedCommand` 强制审批 | 单测覆盖 6 条示例命令的判定结果 | M | P0 | 已完成（Round 2：`checkpoints.py` 新增 5 条规则 + `MULTIJ_SHELL_ALLOWLIST` 接入前台 `run_command`） |
| SEC-09 | `start_bg_command` 完全绕过沙箱且无超时 | `tools.py:787-795` → `runtime.py:242-252`（`shell=True`，无 wrap、无 timeout） | 复用 `run_process`（见 SEC-10）+ `wrap_sandbox_command`；加 `max_lifetime_seconds`（默认 1800）与输出上限（现每行 1000 字符 / 保留 500 行） | 后台命令在 docker 模式下运行于容器内；超时后被树杀 | M | P0 | 待办 |
| SEC-10 | 进程模式无统一执行器：输出先全量 append 再截断、`proc.kill()` 不杀子进程树 | `tools.py:797-875`、`815-821`、`848`、`852-853`；`runtime.py:331-344` | 新增 `tools/exec_core.py: run_process(argv, cwd, env, timeout, max_output_bytes, shell, allowlist)`：流式计数超限即树杀；Windows `CREATE_NEW_PROCESS_GROUP` + `taskkill /F /T`，POSIX `killpg`；替换 4 个执行点（前台 / 后台 / `testing.py:94` / `deployment.py:143`） | 单测：无限输出进程被及时杀掉且内存不涨；子进程树无残留 | M | P0 | 已完成（Round 2：`exec_core.run_process` 接入 `tools/testing.py`；前台 `run_command` 接入白名单/进程组/树杀/docker kill） |
| SEC-11 | docker 沙箱参数不全（无 `--read-only` / `--cap-drop` / `--pids-limit` / `--user`，超时不 `docker kill`） | `sandbox.py:45-69`；`tools.py:848` | 按 `agent-improvement-roadmap-v2.md` §3 的完整 argv 替换；`--read-only` 会破坏 `pip/npm/apt install` → 按命令首词自动降级 `read_only_rootfs=False, allow_network=True` 并记审计事件；超时分支补 `docker kill <name>`（先加 `--name`） | 手动验证：容器内 `curl` 失败、`/` 只读、`pip install` 走降级路径 | M | P0 | 待办 |
| SEC-12 | 无 CSP / Permissions-Policy | `deploy/nginx/frontend.conf:45-47`（仅 3 个头，且 location 内 `add_header` **不继承**，`:91-93`、`:101-103` 各有独立 3 行） | server 级 + 两个 location 各写一份 CSP；`script-src 'self' 'sha256-<index.html 内联主题脚本哈希>'`（`frontend/index.html:11-25`）、`style-src 'self' 'unsafe-inline'`（JS 生成 HTML 有 ≥200 处 `style="`）、`connect-src 'self'`（EventSource 受其约束）、`img-src 'self' data: blob:`；先上 Report-Only 观察一轮 | 浏览器控制台无 CSP 违规；主题初始化仍正常 | M | P0 | 已完成（Round 2：内联主题脚本改用 sha256 哈希，三处 CSP 同步，测试自动校验） |
| SEC-13 | 后端无 CSP / Permissions-Policy / 无 CORS 显式策略 | `web/app.py:183-214`；全仓无 `CORSMiddleware` | 后端补 `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`、`Permissions-Policy`、`Cross-Origin-Opener-Policy`；新增 `MULTIJ_ALLOWED_ORIGINS`（默认空，禁止 `*`，与 Cookie 冲突） | 响应头断言单测；默认无 CORS 头 | M | P1 | 待办 |
| SEC-14 | 登录无速率限制 | `src/` 全仓无 `rate_limit` 命中；`tests/` 无限流用例 | 中间件令牌桶（`/api/auth/login` 单独收紧）；nginx 侧加 `limit_req_zone ... rate=10r/m` + `burst=5 nodelay` | 连发 20 次 → 429 + `Retry-After`（新增 `tests/test_hardening.py`） | M | P1 | 已完成（Round 2：`ratelimit.py` 滑动窗，共享令牌登录 + 用户登录均限流） |
| SEC-15 | compose 服务无任何硬化项 | `docker-compose.yml:62-80`（只有 `restart` + `healthcheck`）；`MULTIJ_DEPLOY_HOST=0.0.0.0` + 8765 对外 | 补 `read_only`、`tmpfs`、`cap_drop: ALL`、`security_opt: no-new-privileges`、`pids_limit`、`mem_limit`、`ulimits`、`logging` 限额；`MULTIJ_DEPLOY_HOST=127.0.0.1`；8765 不再对外发布 | `docker compose config -q` 通过；实机 `up` 后 8765 不可外部访问 | M | P1 | 待办 |

> 备注（做得好的地方，别改坏）：Dockerfile 后端 stage 已有 `USER multijagent`（`Dockerfile:79`）与 `HEALTHCHECK`（`:82-85`）；`ApprovalManager` 的超时默认 deny（`checkpoints.py:278,314-325`）、取消即 deny（`:309-313`）、`cancel_all` 兜底（`:262-267`）都已实现。

---

### 3.2 REL — 可靠性与长任务

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| REL-01 | **Token 预算可被 resume/followup 重置**：预算变量在进程内，resume 后归零 | `runtime.py:140`（`self._total_cost_usd`）、`runtime.py:770-785`（`_check_budget`） | 预算判定改读 DB 累计（见 OBS-01 的账本或 `runs.input_tokens/output_tokens` 兜底） | 单测：预算 100% 后 resume 立即再次触发硬停 | S | P0 | 待办 |
| REL-02 | SSE 无 `Last-Event-ID` / `retry:`，断线由浏览器自动重连时无法续传 | `web/app.py:534-582`（有 `after=` 游标、有 `id:` 只给 DB 事件、有心跳 10s）；`id:` 见 `:558`，`live_delta` 无 id `:555` | 加 `last_event_id: str \| None = Header(alias="Last-Event-ID")`，取 `max(int(after), int(last_event_id or 0))`（`events.id` AUTOINCREMENT + `idx_events_run(run_id,id)`，可直接当游标）；首帧 `yield "retry: 3000\n\n"`；`live_delta` 也补 `id:` | 断流重连不丢不重；`stream_end` 只出现一次（新增 `tests/test_sse_resilience.py`） | M | P0 | 待办 |
| REL-03 | SSE 每客户端 ≈ 20 次 DB 连接/秒（每轮 3 次 `_connect()`） | `web/app.py:546-548`（events / live / lifecycle 各自连接），轮询 0.15s/0.45s（`:572`） | 新增 `db.get_stream_snapshot(run_id, after, limit=500)`：单连接内跑两条 SQL | 压测 20 个并发订阅者，DB 连接数下降 ≥60% | S | P0 | 待办 |
| REL-04 | 无僵尸流检测：worker 已死但状态仍 running 时 SSE 永远挂着 | `web/app.py:563-566` 只看 lifecycle；`db.py:817-822 worker_alive` 已有 | `queued/running` 且 `not worker_alive(run_id)` → `stream_end {"status":"stalled"}`；每 ~3s 查一次（约 20 轮） | 单测：伪造死 worker → 流在 5s 内以 `stalled` 结束 | S | P1 | 待办 |
| REL-05 | `live_delta` 在进程内 `deque`：多 worker 时连到别的 worker 收不到 token | `service.py:138-166 LiveStreamHub`、`:944-948`；`Dockerfile:87` 单进程 `CMD` | 三选一并写进文档：① `live_deltas` 表落 SQLite（~16 写/s，WAL 可承受）② 按 `worker_pid` 粘性路由（nginx）③ 明确声明不支持 `--workers>1` | 若选 ①：两 worker 下同一 run 的 token 都能收到 | M | P1 | 待办 |
| REL-06 | 多 worker 启动瞬间会误标 interrupted | `web/app.py:167-169`（每 worker 都调 `recover_interrupted()`）+ `service.py:1451-1454`（`set_worker_pid` 与 `thread.start()` 之间有窗口）；判据 `db.py:833-836` | 把 `create_run` + `set_worker_pid` 合并为同一次写事务 | 双 worker 启动 + 并发提交 10 run，无误标 | M | P1 | 待办 |
| REL-07 | 无全局并发上限、无排队（只限每 run 的子代理数） | 全仓无 `Semaphore`；起点 `service.py:1424-1454 _spawn`；**`background=False` 路径绕过 `_spawn`**（`:294-295`、`:325-326`、`:551-552`） | `service.__init__` 加 `_run_slots = Semaphore(max_concurrent_runs)` + `_pending: deque`；`_spawn` 拆为"准入 + `_start_thread`"，`finally` 里 `release()` + `_drain_pending()`；同步路径也要准入；取消时从 `_pending` 摘除。**不新增 RunStatus**（会波及 `models.py:9`、`db.py:648/828/842/1207`、`service.py` 9 处、`app.py:538`、`cli.py:25-29`、`frontend/src/app.js:27/454/506/645/719`），复用 `queued` + `meta.reason='concurrency_slot'` | 并发提交 20 个 run：无 500、无线程爆炸、有序推进 | M | P1 | 待办 |
| REL-08 | 前端 `EventSource.onerror` 只 `closeStream()`，不重连不续传 | `frontend/src/app.js:1403-1406` | 指数退避重连（1s→2s→4s→上限 15s）+ 带 `after=<lastId>`；与 REL-02 配套 | e2e：断网 5s 恢复后事件数 == `/api/runs/{id}` 的 events 数 | S | P1 | 待办 |
| REL-09 | SQLite 单写者是天花板；无 DAO 抽象 | `db.py`（65KB，全 SQLite）；`db.py:275` 已有 WAL | 短期补 `busy_timeout` + 写连接串行化；中期把 `runs/events/usage` 抽 DAO，支持 `MULTIJ_DB_URL=postgresql://` | 2 worker 并发写不出现 `database is locked` | L | P2 | 待办 |

---

### 3.3 OBS — 可观测性与评测

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| OBS-01 | usage 埋在 `events.data_json`，聚合要全表扫 + Python 解析 | `runtime.py:1526-1553`（写入）、`db.py:1010-1091`（聚合）、`db.py:1315 add_event` | 新增 `llm_calls` 账本表（DDL 见 `agent-improvement-roadmap-v2.md` §2.A）+ `db.record_llm_call()` + `db.get_usage_totals()`；迁移照抄 `db.py:435-450`（`PRAGMA table_info` + `ALTER TABLE` 幂等范式）；`add_tokens`/`add_subagent_tokens` 加默认参数保持旧调用点不变 | 单次 run 的 token/成本查询为单条 SQL；旧聚合接口结果一致 | M | P1 | 待办 |
| OBS-02 | 网关不回 usage 时被记 0，污染成本与 cache 命中率 | `openai_compat.py:116,152`（流式无 usage chunk → `{}`）→ `:291-292` 全 0 | 账本加 `usage_source ∈ {provider, estimate, missing}`；`missing` 不计入命中率分母；指标按 `usage_source="provider"` 过滤 | 命中率不再被 0 拉低；报表可见 missing 次数 | S | P1 | 待办 |
| OBS-03 | 无 `/metrics`，无任何 Prometheus/OTel 依赖 | `pyproject.toml:24-32`；全仓 0 命中 | 新增 `src/multijagent/metrics.py: collect_prometheus(db, service)`，端点挂 `web/app.py:459-461` 之后（**不要**加进 `PUBLIC_API_PATHS`）；12 个指标见 roadmap v2 §2.B；结果 5s TTL 缓存 | 抓取返回合法文本格式；含 runs/llm/tokens/cost/cache 命中率 | M | P1 | 已完成（Round 2：`multijagent_sse_connections` 真实计数） |
| OBS-04 | 无请求级 trace_id，前后端与子代理事件无法串联 | 无相关中间件 | 中间件生成 trace_id，写入访问日志与 `events`，前端错误上报携带 | 任一失败可从日志 trace 到 run 与子代理 | M | P1 | 已完成（Sprint 2：`tracing.py` + `web/app.py` 最外层 `X-Trace-ID` 中间件 + `db.add_event` 自动写 `data_json["trace_id"]` + run 级/子代理线程继承） |
| OBS-05 | 评测不进 CI、无固定基准集与评分卡 | `evals.py`（`require_approval=False` 的离线路径 `:120`）；`ci.yml` 无 eval step | 6–10 个固定 brief 的 `bench/`（期望产物 + 门禁通过率 + token/耗时上限）；`scripts/eval.ps1` 产出 JSON + Markdown 评分卡；CI 用 demo provider 零成本回归，夜间跑真实网关；`-m live` 只在 nightly（`tests/test_live_gateway.py:17-20`） | 改提示词后能一眼看出通过率/token 回归 | L | P2 | 待办 |

---

### 3.4 PERF — 成本与效率

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| PERF-01 | 工具调用串行 | `subagents/runtime.py:1590-1591`、`compaction.py:68,120`（`for call in tool_calls`） | 只读工具（read/grep/glob/web_search）并发，写与副作用工具串行；结果按原序回填 `tool_call_id` | 一轮 4 个只读调用 wall-clock 明显下降且顺序确定 | M | P1 | 待办 |
| PERF-02 | prompt cache 命中率无优化动作（已有统计） | 归一化 `openai_compat.py:294-301`；单次 `runtime.py:1507`；聚合 `db.py:1107` | 把易变内容（时间戳、随机 id）移出 system 前缀；为 Anthropic/OpenAI 显式打 cache 断点；在 OBS-03 暴露命中率指标 | 真实网关下第二轮起命中率 > 0 且可见 | S | P1 | 待办 |
| PERF-03 | 无模型 fallback 链（单一 provider + DemoProvider） | `providers/__init__.py`；`openai_compat.py:82-132`（仅同模型重试 + `Retry-After`） | 配置化 fallback：主模型失败 N 次后切备用（跨 base_url/model）；记录切换事件与成本 | 主网关 500 时自动切换并成功完成 | M | P2 | 已完成（Sprint 2：`config.fallback_model/fallback_base_url/fallback_api_key` + `providers/fallback.py::FallbackProvider` + `provider_fallback` 事件 + `llm_calls` 记实际命中模型） |
| PERF-04 | **首访必下 604 KiB 背景图**（占全站资源 ~70%） | `frontend/src/assets/home-backdrop.jpg` 617,918 B；`frontend.conf:52` gzip_types 不含图片；`:101-108` `immutable` | 转 WebP/AVIF（q75）+ `srcset` 1920/2560；保留 jpg 回退；同步 `tests/test_frontend_backend_separation.py:209-229` 的 `home-backdrop*.jpg` 断言 | 首屏图片总量 ≤ 200 KB | S | P0 | 待办 |

---

### 3.5 MEM — 记忆与上下文

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| MEM-01 | 记忆只做线性截断拼接，检索/去重/TTL 全无 | `memory.py` 全文 69 行（`format_memory_block` `max_chars=2400`） | 记忆表加 embedding（或关键词 BM25 + 语义混合召回）；写入时近重复合并；加 `last_used_at` / `expires_at` | 记忆 > 200 条时按 query 召回 Top-k | L | P2 | 已完成（Sprint 2，按 `ARCH-MEM-DECISION` 拍板：`memory.build_memory_index` 轻量索引 + `read_memory(id)` + 多词 AND `search_memory` + `last_used_at`/`use_count`；**未做** embedding/BM25 与 `expires_at` TTL，BM25 为后置可选升级） |
| MEM-02 | 记忆必须由 Agent 主动 `save_memory`，不会自动沉淀 | 记忆写入工具为显式工具调用 | 收尾阶段自动提炼（项目约定、踩坑、验收结论）并去重入库；给出可见的"本次新增记忆"提示 | 一次真实 run 自动沉淀 ≥1 条有效记忆 | M | P2 | 待办 |
| MEM-03 | 看不出哪条记忆被用到，无法评估记忆价值 | `memory.py:56` 注入时已带 `(id)` | 在 run 结果/轨迹里回填"本次引用的记忆 id"，与成功/失败关联统计 | 可按记忆 id 统计使用次数与收益 | M | P2 | 已完成（Sprint 2：`read_memory` 每次读取 bump `use_count`/`last_used_at` 并发 `memory_used` 事件；索引里展示 `用×N`） |

> 备注：`memory.py:15` 注释说明作者已在关注 KV-cache 稳定性（规则文件确定性排序），方向是对的，不要破坏。

---

### 3.6 FE — 前端工程化

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| FE-01 | 单 chunk 193 KB 且 100% 自研代码 → 拆 vendor 无效，只能拆业务 + 懒加载 | `app.js` 139.6K / `users.js` 60.4K / `views_workspace.js` 43.8K / `inspector.js` 31.9K / `constants.js` 9.1K；`vite.config.js` 无 `manualChunks` 且 `chunkSizeWarningLimit: 2048`（把告警关了） | 先纯配置 `manualChunks` 拆 5 组 + 告警阈值降到 300；再把 users/views/inspector 改 `await import()`（需从 `window.MJ.*` 改 `export`，与 FE-06 合并做） | 首屏 JS ≤ 120 KB | M | P1 | 待办 |
| FE-02 | 无体积预算门禁 | `ci.yml:56-82` 只查"文件存在 + hash 正则"，不查大小 | 新增 `frontend/scripts/check-bundle-budget.mjs`：入口 JS ≤120K / 单 chunk ≤80K / CSS ≤70K / 图片总量 ≤200K / dist 无 `*.map`；挂在 `npm run build` 之后 | 超限即 CI 失败 | S | P1 | 待办 |
| FE-03 | `escapeHtml` 三份、`icon()` 两份、常量 5 处重复定义 | `app.js:225` / `constants.js:117` / `users.js:74`；`constants.js:111` / `users.js:59`；`app.js:18/26/36/70/76` vs `constants.js:6/14/24/64/70` | 统一到 `constants.js` 并只经 `MJ.*` 暴露；行为一致性由单测守住 | 去重后体积 −3~6 KB；重复处 0 | S | P1 | 待办 |
| FE-04 | 前端单测为 0（现有"前端测试"只是字符串包含断言） | `tests/test_frontend_backend_separation.py:138-207` | Vitest + jsdom，5 个高危纯函数用例：`renderMarkdown` XSS（`app.js:287-395`）、`escapeHtml` 三份一致性、`computeTrajectoryMetrics`（`inspector.js:20`）、格式化工具（`constants.js:163-170`）、`describeError`（`users.js:164`） | `npx vitest run` 通过并进 CI | M | P1 | 待办 |
| FE-05 | e2e 不在 CI | `ci.yml` 0 处 `playwright|browser_smoke` | **0 行产品代码**：nightly job 里 `python scripts/browser_smoke.py --channel "" --dashboard-url http://127.0.0.1:4173`（`--channel ""` 退回自带 chromium，`browser_smoke.py:46`；problems 非空即 exit 1，`:218`），现有 35 个 check | nightly 绿灯；截图作为 artifact 上传 | S | P0 | 待办 |
| FE-06 | 无 TypeScript | `frontend/package.json`（仅 vite 一个 devDependency）；无 tsconfig | **前置**：先把 `tests/test_frontend_backend_separation.py:195-206` 的 `rglob("*.js")` 改 `*.js + *.ts`（否则第一个 TS 文件就让 3 个契约用例变红），再 `openapi-typescript` 从 `/openapi.json` 生成类型，`allowJs:true + checkJs:false` 逐文件迁移；顺序 constants → inspector → views_workspace → users → app → main | `npx tsc --noEmit` 进 CI；契约用例仍绿 | L | P2 | 待办 |
| FE-07 | `app.js` 单个 click 委托 1,090 行（占该文件 38%） | `app.js:1751-2840` | 先抽成 action 表（`data-action` → handler map），再转 TS（与 FE-06 合并） | 单函数 ≤ 200 行；action 表有单测 | L | P2 | 待办 |
| FE-08 | 可访问性几乎无回归防护 | `tests/test_frontend_backend_separation.py:57-62` 仅 3 条 CSS 文本断言 | 引入 `@axe-core/playwright`，critical + serious = 0；补键盘可达性走查（`index.html` 已有 skip-link / `aria-live`，底子不差） | axe 扫描 0 严重项 | M | P2 | 待办 |

---

### 3.7 CI — 流水线与发布

| ID | 问题 | 证据 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|---|
| CI-01 | 无覆盖率门槛（`pytest-cov` 装了从未启用） | `pyproject.toml:57-59`（只有 `[tool.coverage.run]`，无 `fail_under`）；`ci.yml:96` 裸 `pytest -rf`；`pyproject.toml:34 pytest-cov>=5.0` | 先跑一次基线再定门槛（建议 65 → 70）：`pytest -rf --cov --cov-report=term-missing --cov-report=xml --cov-fail-under=65` + 上传 `coverage.xml` | CI 有覆盖率趋势与门槛 | S | P0 | 待办 |
| CI-02 | 矩阵把全量测试跑 3 遍（3.11/3.12/3.13） | `ci.yml` quality job 矩阵 | 全量 + 覆盖率只留 3.12；3.11/3.13 只跑 ruff + 冒烟子集 | 单次 CI 时长下降 ≥40% | S | P1 | 待办 |
| CI-03 | 无 docker build 验证 | `tests/` 与 `ci.yml` 均 0 处 `docker build`（`test_p2_capabilities.py:54-72` 测的是沙箱命令拼接，不是本镜像） | nightly：`docker build --target frontend/backend` + `nginx -T` 语法 + 8080 冒烟断言 `id="app"`、`/assets/*.js` 含 `immutable` | nightly 绿灯 | M | P1 | 待办 |
| CI-04 | 无依赖漏洞扫描 | `.github/` 只有 `ci.yml` | `npm audit --audit-level=high`、`pip-audit --strict`、`.github/dependabot.yml`（pip/npm/actions，weekly） | nightly 输出审计结果 | S | P1 | 待办 |
| CI-05 | 无发布流程（tag → 制品） | 无 `release.yml`；`CHANGELOG.md` 手工分段 | `release.yml`：校验 tag 与 `pyproject.toml:6 version` 一致 → wheel/sdist + 双 target 镜像 → GitHub Release + ghcr | 打 tag 自动出制品 | M | P2 | 待办 |
| CI-06 | 无 `concurrency` 与路径过滤，排队浪费 | `ci.yml` 无 `concurrency:` | 加 `concurrency: cancel-in-progress` + `paths-ignore: ['**.md','docs/**']` + `workflow_dispatch` | 连续 push 自动取消旧任务 | S | P2 | 待办 |

---

### 3.8 PLAT — 平台能力与商业化

| ID | 问题 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|
| PLAT-01 | 副作用工具无幂等键，崩溃恢复重放可能重复部署 | 定义 `idempotency_key = hash(run_id, stage, tool, args)`，执行前查工具调用日志，命中则回放结果并标 `replayed=true` | kill 后恢复不重复部署两次 | M | P1 | 已完成（Sprint 2：`tool_idempotency` 表 + `sha256(run_id\|tool\|canonical_args)`，覆盖 `deploy_local` 与 `write_artifact`，命中直接回放并标 `replayed: True`） |
| PLAT-02 | 无 project 实体（只有 run/工作区） | 新增 project（成员、配额、共享记忆、默认模型）并挂到 run | 多项目隔离；配额生效 | L | P2 | 待办 |
| PLAT-03 | 无用量计费与导出 | 基于 OBS-01 账本出「每 run / 每 project 用量与成本」报表 + CSV 导出 | 报表数字与账本一致 | M | P2 | 待办 |
| PLAT-04 | 无完成/失败/待审批通知 | run 终态与 `approval_required` 推 webhook（飞书/Slack/邮件通用 webhook + HMAC 签名） | 配置 webhook 后收到通知 | S | P2 | 待办 |
| PLAT-05 | 无审计导出 | 审批记录 + 门禁失败证据 + 产物版本树一键导出（复用 `export.py` 现有 zip 白名单机制） | 导出的 zip 可离线复核 | M | P2 | 待办 |

---

### 3.9 INT — 用户入口与集成（差距在"出现在哪"，不在代码质量）

| ID | 问题 | 改造要点 | 验收 | 难度 | 优先级 | 状态 |
|---|---|---|---|---|---|---|
| INT-01 | 入口只有自建 Web 控制台，用户得先"想起打开你" | CLI 交互模式（TUI 或 `multijagent chat`）：复用现有 SSE + `POST /api/runs`，终端流式展示阶段与门禁 | 终端完成一次全流程 run | L | P1 | 已完成（Sprint 3：`multijagent chat` 交互式 REPL + `run --stream`，同一 run_id 多轮 followup，`_format_stream_event` 纯函数共用，斜杠命令 `/help` `/status` `/tasks` `/exit`；`tests/test_cli_chat.py`） |
| INT-02 | 无 GitHub 工作流入口 | GitHub Action / App：读 issue → 触发 7 阶段流水线 → 开 PR 并附门禁报告与产物 zip（**这是差异化卖点最好的落地场景**） | 仓库开 issue 后自动产出 PR + 报告 | L | P1 | 待办 |
| INT-03 | 无 IDE 集成 | VS Code 扩展或 LSP 桥：调用 `/api/runs` 并在 IDE 内展示阶段/门禁 | 编辑器内发起并看到门禁结果 | L | P2 | 待办 |
| INT-04 | Skills 只能本地加载，无分发与签名 | 技能注册表 + 签名校验（复用 `skills.py` + `mcp_client.py`） | 从注册表安装并验签 | M | P2 | 待办 |

---

## 4. 分期路线图

### Wave 1 · 门票（P0，让"能给别人用"）
`SEC-01` `SEC-02` `SEC-05` `SEC-06` `SEC-07` `SEC-08` `SEC-09` `SEC-10` `SEC-11` `SEC-12` · `REL-01` `REL-02` `REL-03` · `PERF-04` · `FE-05` · `CI-01`
**验收**：默认配置下高危命令必被拦且有审批记录；容器部署缺 token 直接拒绝启动；断线重连不丢事件；CI 有覆盖率门槛与 nightly e2e；首屏图片 ≤200 KB。

### Wave 2 · 专业感（P1）
`SEC-03` `SEC-04` `SEC-13` `SEC-14` `SEC-15` · `REL-04` `REL-05` `REL-06` `REL-07` `REL-08` · `OBS-01`~`OBS-04` · `PERF-01` `PERF-02` · `FE-01` `FE-02` `FE-03` `FE-04` · `CI-02` `CI-03` `CI-04` · `PLAT-01` · `INT-01` `INT-02`
**验收**：有 `/metrics` 能看成本与命中率；并发 20 个 run 有序推进；前端首屏 JS ≤120 KB 且有单测；终端与 GitHub 两个入口可用。

### Wave 3 · 规模化（P2）
`REL-09` `OBS-05` `PERF-03` · `MEM-01`~`MEM-03` · `FE-06` `FE-07` `FE-08` · `CI-05` `CI-06` · `PLAT-02`~`PLAT-05` · `INT-03` `INT-04`
**验收**：多实例可部署；评测有基准与趋势；记忆有检索；前端 TS 化；有项目/配额/计费/通知/审计导出。

---

## 5. 每次改动的固定动作

1. 先看条目里的 `证据` 行号（可能随提交漂移，以函数名为准）。
2. 改完跑 `scripts/verify.ps1`（ruff → compileall → 前端 `npm run check` + `npm run build` + dist 断言 → pytest）。
3. 单条涉及前端形态（如 FE-06）时，**先改 `tests/test_frontend_backend_separation.py` 的契约断言再改源码**。
4. 更新本文件：`状态` → `已完成`，`PR/提交` 填引用；如需拆分，新增 ID（不复用旧 ID）。
5. 触及 docker / nginx / compose 的条目，需要实机 `docker compose up` 验证后才能在 `验收` 里勾掉——当前 Docker daemon 未启动，相关条目一律先记「静态校验通过、实机待验」。

---

## 6. 待实测 / 未确认（不要当结论用）

| # | 事项 | 现状 |
|---|---|---|
| 1 | 覆盖率基线 | 未跑过，`pytest-cov` 已装未启用；门槛需先测基线再定（建议 65→70） |
| 2 | 用例总数口径 | `grep def test_` = 143 个测试函数 / 18 文件；verify 报告为 `126 passed, 2 skipped`。差异来自 skip 与参数化收集，**以一次实跑为准** |
| 3 | ruff / compileall / `browser_smoke.py --help` / `npm run check` | 本轮调研环境无 shell 工具，**均未真正执行**，只有静态核查结论（应通过）。请在本地跑一次 `scripts\verify.ps1` 收口 |
| 4 | docker 沙箱 `--user 10001` 在 Windows Docker Desktop 下对 bind mount 的可写性 | 未实测（也可能是 SEC-11 的唯一阻塞点） |
| 5 | 容器内 `sandbox_mode=docker` 需要挂 `docker.sock` | 仓库未挂载 → 容器内实际上无法使用 docker 沙箱 |
| 6 | `Dockerfile` 后端 stage 的 `read_only` 兼容性 | 需确认运行时只写 `/app/data`、`/app/runs` 两个卷 |
| 7 | `service.cancel_run` 函数体（`service.py:~640-700`） | 未逐行读 → REL-07"取消时摘队列"的具体挂载点待确认 |
| 8 | `USER_PUBLIC_PATHS`（`web/app.py:32`）与 `SELF_GUARDED_API_PREFIXES` 路由自守实现 | 未逐条核对 |
| 9 | dist 构建产物是否还有其它内联资源（影响 CSP 精确度） | 未实际构建比对 |
| 10 | 多模态输入 / Anthropic 原生协议 / 本地模型（Ollama）支持 | 未核实，本文件未计入结论 |

---

## 7. 附：相关文档

- [`docs/change-process.md`](change-process.md) — **改动流程（审计 → 改动 → 合并）**：门禁 G0–G6、审计三查、提交与回滚规范、自修改风险
- [`docs/architecture.md`](architecture.md) — 架构说明
- [`docs/security.md`](security.md) — 安全边界（本文件的 SEC 条目应与其保持一致）
- [`docs/context-management.md`](context-management.md) — 上下文管理与压缩实测
- [`docs/prompt-and-eval-research.md`](prompt-and-eval-research.md) — 提示词分层与评测调研
- [`docs/frontend-backend-separation.md`](frontend-backend-separation.md) — 前后端分离改造说明与验证记录

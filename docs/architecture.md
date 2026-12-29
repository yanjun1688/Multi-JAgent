# Multi-JAgent 架构与工程说明

> 版本 1.0 · 适用于 `src/multijagent`、内置 DeskFlow 场景与 Web 控制台

## 1. 目标与设计原则

Multi-JAgent 要回答一个问题：**怎样让多个具备不同专长的 Agent 真正协作交付一个可运行、可验证的软件，而不是生成一堆看起来合理的文档？**

设计原则：

1. **产物即接口**：角色之间不靠不可追踪的对话记忆，而靠落盘的版本化产物和结构化交接（summary / handoff / defects）协作。
2. **门禁独立于模型**：阶段是否通过由确定性代码检查证据决定；模型自己的 `finish_stage(status="completed")` 只是一种声明。
3. **最小权限工具**：没有通用 shell。每个角色只能调用白名单中的工具、写入白名单目录；测试与部署是平台提供的专用可信工具。
4. **有界自治**：QA 发现失败可以路由回责任角色并作废下游，但有次数上限；预算耗尽必须明确失败，不能悄悄降级。
5. **先离线可复现，再接入真实 LLM**：内置 DemoProvider 通过完全相同的 Agent 循环、工具、门禁、pytest 子进程与本地部署执行预置剧本，因此无 Key 也能可靠跑通；OpenAI 兼容 Provider 只需换引擎，不改状态机。
6. **本地优先与透明**：一个 Python 包、SQLite、文件系统、同源静态前端；无 Redis/消息队列/前端构建链/外部字体。所有状态可查、可恢复、可审计。

非目标：分布式高可用、多租户 SaaS、生产级身份与权限、在沙箱中执行任意模型生成命令、或替代完整 ITIL 平台。

## 2. 系统上下文

```text
                    ┌──────────────────────────────────────────────┐
  Operator ────────▶│  CLI (multijagent run / status / resume …)  │
                    │  Web Dashboard (FastAPI + vanilla SPA)       │
                    └──────────────────────┬───────────────────────┘
                                           │ RunService
                                           ▼
                    ┌──────────────────────────────────────────────┐
                    │  Orchestrator (state machine, gates, rework) │
                    └───────┬───────────────────────┬──────────────┘
                            │ Agent loop            │ ToolBox
                            ▼                       ▼
                 ┌──────────────────┐    ┌──────────────────────────────┐
                 │ 7 DeliveryAgents │───▶│ read/write artifacts & files │
                 │ (role prompts)   │    │ run_tests  → pytest subprocess│
                 └────────┬─────────┘    │ deploy_local → uvicorn       │
                          │              └──────────────┬───────────────┘
                          ▼                             ▼
                 ┌──────────────────┐    ┌──────────────────────────────┐
                 │ LLMProvider      │    │ SQLite + runs/<id>/artifacts │
                 │ demo | openai    │    │ + workspace + runtime        │
                 └──────────────────┘    └──────────────────────────────┘
```

数据目录（默认在启动目录下，可由 `MULTIJ_HOME` 覆盖）：

```text
data/
  multijagent.db            # SQLite：runs, stages, artifacts 元数据, events
runs/<run_id>/
  artifacts/<stage>/v<n>/   # 文档/报告/部署记录，每次尝试独立版本目录
  workspace/                # 被交付的工程：app/, tests/, Dockerfile, …
  runtime/                  # uvicorn 日志、runtime SQLite、JUnit XML、deployment.json
```

`runs/*` 与 `data/` 默认被 `.gitignore` 忽略；已核验的一份示例副本整理在 `examples/sample-run/`。

## 3. 标准流水线与角色

| # | 阶段 id | 角色 | 输入 | 必须交付 | 允许的工具 |
| --- | --- | --- | --- | --- | --- |
| 1 | `requirements` | 需求分析师 · RQ | 业务 brief | `requirements.md`、`requirements.json` | read_artifact, write_artifact, finish_stage |
| 2 | `product` | 产品经理 · PM | 需求与验收 | `product.md`、`backlog.json`、`contracts.md` | read_artifact, write_artifact, finish_stage |
| 3 | `ui_design` | UI 设计师 · UX | 产品/契约/需求 | `design-system.json`、`ui-spec.md`、`wireframe.html` | read_artifact, write_artifact, finish_stage |
| 4 | `frontend` | 前端工程师 · FE | 设计/规范/契约 | `app/static/{index.html,styles.css,app.js}` | read_artifact, read_file, list_files, write_file, finish_stage |
| 5 | `backend` | 后端工程师 · BE | 契约/前端调用 | `app/__init__.py`、`app/main.py`、`requirements.txt` | read_artifact, read_file, list_files, write_file, finish_stage |
| 6 | `qa` | 测试工程师 · QA | 全部实现与验收 | `test-plan.md`、`tests/*.py` + 真实测试报告 | read_artifact, read_file, list_files, write_file, write_artifact, run_tests, finish_stage |
| 7 | `devops` | 运维工程师 · OP | 测试报告/契约 | Dockerfile、Compose、CI、runbook、smoke、README、`deployment.json` | read_artifact, read_file, list_files, write_file, write_artifact, deploy_local, finish_stage |

定义集中在 `src/multijagent/pipeline.py`（顺序、交付物、工具白名单），角色提示词在 `src/multijagent/agents/prompts.py`。新增/调整阶段时，流程、门禁、角色卡片与提示词都由这些定义驱动或需要同步更新（见第 11 节）。

### 3.1 通用平台契约

真实 LLM 需要产出可被 QA 与运维验证的工程，因此提示词中固化了“交付平台契约”：

- 后端入口：`app/main.py` 暴露 `create_app(db_path=None, *, seed=True) -> FastAPI` 与模块级 `app = create_app()`；可用 `python -m uvicorn app.main:app` 启动。
- 数据位置：`DESKFLOW_DB` 环境变量（未设置时 `<workspace>/data/deskflow.db`）；`create_app(db_path=...)` 可覆盖以便测试隔离。
- 健康检查：`GET /api/health` → 200，JSON 含 `status:"ok"`；`/` 返回 HTML；`/openapi.json` 可用并含 `/api/health`。
- 前端：`app/static/{index.html,styles.css,app.js}` 原生实现，同源托管，无外链/CDN，用户文本转义。
- 测试：`tests/` 下 pytest，根目录 `python -m pytest tests -q` 可运行，使用临时 SQLite 隔离。
- 部署：只能调用 `deploy_local`，由平台启动 uvicorn 并验证。

这个契约让不同模型生成的领域应用都能被同一套 QA/Ops 工具链验收。DeskFlow 是该契约下的参考实现。

## 4. Agent 工具调用循环

`DeliveryAgent.run()`（`agents/base.py`）是所有角色共享的循环，最多 `MULTIJ_MAX_TURNS` 轮（默认 16，最少 4）：

```text
system prompt（角色 + 规则 + 平台契约）
+ user prompt（brief、当前阶段、上游交接、产物清单、工作区文件、返工缺陷）
+ 可用工具 schema（仅本角色白名单，JSON Schema）
        │
        ▼
provider.chat(messages, tools) ──▶ assistant(tool_calls)
        │                                 │
        │                                 ▼
        │                    ToolBox.call(name,args) ──▶ 沙箱/测试/部署
        │                                 │
        │                    tool message（截断到 32k 字符）
        ▼
有 finish_stage？──▶ AgentResult(status, summary, handoff, defects)
无工具调用两次？──▶ blocked（不会把文字回复当完成）
超过轮次？────────▶ blocked
```

关键实现细节：

- **Provider 无状态于编排**：每个阶段每次尝试都新建一个 Provider 实例；`begin_stage(stage_id)` 让 DemoProvider 选择剧本。真实 Provider 为无操作。
- **工具参数校验**：ToolBox 捕获参数/存储/校验异常并把 `{ok:false,error}` 作为 tool 消息返回给模型，避免单次错误参数打断运行。未知/越权工具一律拒绝并写事件。
- **Token 用量**：`LLMResponse.usage` 被累加到 `runs.input_tokens/output_tokens`；DemoProvider 返回 0。
- **消息截断**：单条 tool 结果截断到 32,000 字符并标注，防止大文件撑爆上下文；`read_file` 本身最多返回 30,000 字符并设置 `truncated`。
- **审计**：每次工具调用（名称、压缩后的参数、ok、关键结果字段）写入 `events`（`type=tool_call`）。

### 4.1 Provider 适配

`LLMProvider.chat(messages, tools)` 返回 `LLMResponse(content, tool_calls, usage)`。

- **DemoProvider**：`providers/demo.py`。按阶段返回预先编排的工具调用序列：
  - requirements：写两份产物 → finish；
  - product / ui_design：各写三份产物 → finish；
  - frontend / backend：各写三份工作区文件 → finish；
  - qa：写计划与三个测试文件 → `run_tests` → finish；
  - devops：写 7 个交付文件 → `deploy_local` → finish。
  - 它**不绕过**任何组件：仍然经过 Agent 循环、ToolBox 权限、SQLite、真实 pytest 与真实 uvicorn 部署。它只是固定了“模型决定”。
  - Demo Provider 只接受内置 brief（`preset=deskflow` + 精确字段匹配），其他输入由 RunService 返回明确的 400，避免把 DeskFlow 输出伪装成任意需求的结果。
- **OpenAICompatibleProvider**：`providers/openai_compat.py`，向 `<base_url>/chat/completions` POST，携带 `model/messages/tools/tool_choice=auto/temperature/stream=false`；可选 `Authorization: Bearer`。支持 DeepSeek、OpenAI、OpenRouter、Ollama、vLLM 等。对 408/409/429/5xx 和网络错误最多重试 2 次（指数 1s/2s）；401/404 等给出中文排查提示。工具参数不是合法 JSON 对象时，构造带 `parse_error` 的 ToolCall，由 Agent 以工具错误反馈给模型。

### 4.2 沙箱与写入策略

`storage.Workspace` 解析相对路径后 `resolve()` 并检查位于工作区根内；拒绝绝对路径、盘符路径、`..` 越界。任何阶段不得写工作区外文件；产物写入 `ArtifactStore` 的固定目录。写文件是“完整内容、原子替换”，单文件上限 1.5 MB；`write_file` 权限如下：

| 阶段 | 可写工作区路径 |
| --- | --- |
| requirements / product / ui_design | 无直接工作区写权限（只写 artifact） |
| frontend | `app/static/` |
| backend | `app/`（但禁止 `app/static/`）、`requirements.txt` |
| qa | `tests/` |
| devops | `Dockerfile`、`docker-compose.yml`、`.dockerignore`、`.github/`、`deploy/`、`README.md`、`scripts/` |

读文件权限对所有已有工作区开放（阅读是安全的）。平台没有暴露执行任意命令的工具；只有结构化的 `run_tests` 与 `deploy_local`。

## 5. 编排状态机

单次运行的顶层状态：`queued → running → completed | failed | interrupted`。

```text
run(run_id, resume=False)
  ├─ emit run_started / run_resumed
  ├─ current_index = 0 或最早非 completed 阶段
  ├─ while current_index < 7:
  │    ├─ 已 completed？→ 跳过（支撑简历）
  │    ├─ start_stage(attempt+1) + emit stage_started
  │    ├─ agent.run(ctx, toolbox, provider)
  │    ├─ 若 agent.result == completed：evaluate_gate(...)
  │    ├─ result==completed 且 gate.passed → complete_stage + emit stage_completed
  │    └─ 否则：
  │         fail_stage + emit stage_failed
  │         推断返工目标 targets = f(stage, result.defects, failed_checks, test-results)
  │         若 targets 非空且 rework_budget > 0：
  │            budget--, cycle++
  │            feedback 写入 target 的待注入队列
  │            reset_stages_from(min target index)   # 作废责任阶段及其全部下游
  │            emit rework_requested
  │            current_index = min target index；continue
  │         否则 finish_run(failed) + emit run_failed；return
  └─ finish_run(completed) + emit run_completed
```

实现：`orchestrator.py`。`start_stage` 在 DB 中递增 attempt 并把阶段置 running；失败状态不会直接被当成完成。每次尝试的产物版本 `v{attempt}`，不会覆盖此前证据。

### 5.1 独立门禁（gates.py）

每个门禁只读持久化产物、工作区文件、真实 JUnit 结果、真实部署记录，不读模型的“完成声明”。检查输出为 `checks[{name,label,passed,detail}]`，界面逐项展示。

| 阶段 | 检查要点 |
| --- | --- |
| requirements | 文档与 JSON 存在、说明有实质内容、≥2 画像、≥3 条需求且每条有完整 Given/When/Then 验收标准、ID 唯一、优先级合法、NFR/范围/风险字段存在 |
| product | 三产物存在、产品方案与契约有实质内容（契约出现 `/api/`）、backlog JSON 合法、≥3 个结构完整故事（估计正整数、引用合法）、全部需求覆盖、所有 P0 需求被 P0 故事承载 |
| ui_design | 三产物存在、设计令牌 JSON 合法、10 个色彩键齐全、≥2 个界面/浮层定义且有可访问性规范、UI 规范 ≥800 字符、线框图是自包含 HTML |
| frontend | 三个静态文件存在且有实质内容（js ≥1500 字符且含 fetch、css ≥800 字符且含 `@media` 与 `:focus-visible`）、`index.html` 含 `id="app"` 并引用本地 CSS/JS |
| backend | 三文件存在；`app/main.py` 与 `app/__init__.py` 可 `ast.parse`；包含 `create_app`、`FastAPI`、`/api/health` 与环境变量 `DESKFLOW_DB`；requirements 含 fastapi、uvicorn |
| qa | 测试计划、`tests/test_api.py`、`tests/test_ui.py` 存在；`test-results.json` 合法；`ok` 为真、总数 > 0、通过数 > 0、失败 0、错误 0、通过+跳过=总数 |
| devops | 五个必交文件存在（Dockerfile 可构建要素、Compose 有服务/卷/DB 环境变量、CI 含 pytest 与 docker build、runbook 与 .dockerignore 有内容）；deployment.json 合法、status=healthy、URL 非空、≥2 项检查全部通过 |

门禁返回的 `checks` 是界面与审计事件的一部分；任何异常都被转换为一条不通过检查而不是让 API 崩溃。

### 5.2 返工路由

`Orchestrator._choose_rework_targets()`：

- **QA 自身的问题**：测试计划缺失、测试文件缺失、未执行 `run_tests`（没有 `test-results.json`）→ 退回 `qa` 本阶段，不无谓重跑上游。
- **QA 显式报告缺陷**：`finish_stage(status="blocked", defects=[{target,...}])` 中合法的上游 target（requirements/product/ui_design/frontend/backend）优先。
- **测试失败自动路由**：读取 `test-results.json` 的 `failures[].name`。包含 `test_ui` / `frontend` / `static` / `styles.css` / `app.js` / `accessib` / `wireframe` 等词 → `frontend`；包含 `test_api` / `backend` / `acceptance` / `stats` / `sla` / `persist` / `restart` / `health` / `openapi` 等 → `backend`；命中两者 → 两者；无法判断 → `backend`；报告存在但总数为 0 → `qa`。
- **非 QA 门禁失败**：若角色 `defects` 命中当前或更早阶段 → 退回该上游；否则退回本阶段重试。
- 选定 targets 后，从最小 target 索引开始调用 `reset_stages_from`，把该阶段及所有下游状态重置为 pending、清空 checks/summary/started/finished，保留 attempt 计数与历史产物版本。随后 `current_index` 跳到最小 target 索引，逐阶段重跑。比如 QA 的 UI 测试失败会使 frontend、backend、qa、devops 重跑；但 requirements/product/ui_design 保持完成。
- **反馈注入**：该轮失败的 failed checks、agent.defects 与失败测试名/摘要组成 feedback，在 target 下一次 attempt 的 user prompt 中突出标注“必须逐条修复”。`rework_requested` 事件保存 from_stage、targets、cycle、budget_left、反馈摘要。
- **预算**：`MULTIJ_MAX_REWORK_CYCLES`（默认 2）。每次返工消耗 1；耗尽时当前阶段保持 failed，run=failed，错误消息明确“返工预算已耗尽（N 次）…”，`run_failed` 事件包含剩余 targets；devops 不会运行，不产生健康部署假象。之后可人工检查并用 `resume` 再试（预算重新计算）。

集成测试 `tests/test_orchestrator_rework.py` 用门禁注入模拟“第一次 QA 报告 UI 契约回归”，验证反馈确实进入 frontend prompt、frontend/backend/qa 重跑至通过并部署，以及预算为 0 时如实失败且没有 deployment。

### 5.3 恢复（resume）与中断

- 服务启动（`RunService.start_run`/`resume_run`）把 run 置 queued/running；阶段开始写 started_at。
- 控制台启动时 `RunService.recover_interrupted()` 把上一个进程遗留的 queued/running 标为 interrupted，把 running 阶段标为 interrupted（保留 message 与 event）。这只在新建 `create_app` 的 RunService 时调用，注入的服务不调用。
- `resume_run` 仅允许 `failed` 或 `interrupted`，且 run 的 `provider` 必须与当前配置一致；completed 或正在进行返回 409。编排器从最早非 completed 阶段开始，跳过已完成阶段，继续使用已有工作区与上游证据。如果中断发生在返工轮次中，反馈队列不会跨进程保留；恢复按现状重跑未完成阶段，这是已知边界（见 README）。
- 部署重跑时 `DeploymentManager._deploy_locked` 会先停止该 run 之前托管的进程（内存中的 Popen 或 runtime/deployment.json 里记录的健康进程），再启动新实例；不会同时遗留两个该 run 的 uvicorn。

## 6. 持久化与数据模型

SQLite 位于 `settings.db_path`（默认 `data/multijagent.db`），WAL 模式 + busy timeout 30s。每次操作使用短生命周期连接，立即 commit。

- `runs`：id、title、task_json、provider、model、status、current_stage、error、workspace_path、时间戳、input/output_tokens、meta_json。
- `stages`：run_id、stage_id、position、status、attempt、summary、handoff、started_at、finished_at、checks_json；主键 (run_id, stage_id)。
- `artifacts`：id、run_id、stage_id、version、name、title、media_type、path、size、sha256、created_at；唯一 (run_id, stage_id, version, name)。写入用 UPSERT，重试覆盖该次尝试同名产物；跨 attempt 保留旧版本。界面/列表默认取每个 (stage,name) 的最新版本。
- `events`：自增 id、run_id、ts、type、stage_id、agent、message、data_json。只追加，不更新；`get_run` 返回全部事件。

事件类型：`run_created`、`run_started`、`run_resumed`、`run_resume_queued`、`stage_started`、`tool_call`、`stage_completed`、`stage_failed`、`rework_requested`、`run_completed`、`run_failed`。

## 7. 测试执行与部署工具

### 7.1 TestRunner（tools/testing.py）

- 命令：`[sys.executable, "-m", "pytest", <workspace>/tests, "-q", "--color=no", "-p", "no:cacheprovider", "--junitxml", <runtime>/junit-qa-v<n>.xml]`，cwd=workspace，超时 240s，`CREATE_NO_WINDOW`（Windows）。
- 环境：`PYTHONPATH` 前置 workspace、`PYTHONUTF8=1`、`PYTHONDONTWRITEBYTECODE=1`、`DESKFLOW_DB=<runtime>/qa-import-v<n>.db`，避免导入时的模块级 app 污染实际数据库。
- 解析 JUnit XML 得到每个用例名/状态/耗时/失败消息；`exit_code != 0` 但没有任何失败用例（或超时/收集失败）时补一条合成 error，避免“退出非 0 却统计为全过”。`ok = exit_code==0 and total>0 and failed==0 and errors==0`。
- 无论成败都会写入并登记 `test-output.txt`、`test-results.json`、`test-report.md`；Markdown 摘要与用例表由工具生成，而非 QA 模型手写。报告包含 version、generated_at、命令、退出码、timed_out、duration、计数、cases、failures。
- 门禁随后独立读取 `test-results.json` 复核；UI 展示的所有用例名/耗时/统计均来自该文件。

### 7.2 DeploymentManager（tools/deployment.py）

- 输入：run_id、workspace、stage、version、可选首选端口（默认 settings.deploy_port=8765；被占用时在后续 30 个端口寻找，仍不可用则由内核分配空闲端口；settings.deploy_port=0 表示自动）。
- 清理该 run 旧实例 → 选择端口 → 启动 `[sys.executable, "-m", "uvicorn", "app.main:app", "--host", host, "--port", port]`，cwd=workspace，环境 `DESKFLOW_DB=<run>/runtime/deskflow.db`、UTF-8；stdout/stderr 追加到 `runtime/server.log`。
- POSIX 使用 `start_new_session=True`；Windows 使用 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` 使实例脱离 CLI/控制台进程组的生命周期，因此在 `run` 命令结束后仍可访问，直到 `multijagent stop <run_id>` 或机器重启。
- 轮询 `/api/health` 最长 30 秒（要求 HTTP 200 且 JSON status=ok）；成功后执行只读冒烟：主页（HTML 含 `id="app"` 等）、`/openapi.json` 包含 `/api/health`，若 OpenAPI 中存在 `GET /api/tickets` 与 `GET /api/stats`（DeskFlow 平台契约的可选 API），再验证它们分别返回数组与含 total 的对象。所有 HTTP 使用 `trust_env=False`，避免系统代理拦截 localhost。
- 写入 `runtime/deployment.json` 与版本化 artifact `deployment.json`（status、url、host、port、pid、started_at、checked_at、app_module、command、checks 含 latency、error、log_tail）。失败时终止进程且不伪造 healthy；门禁仍会检查该记录而失败。
- `stop(run_id)` 终止进程（先 `terminate`，等待，再 `kill`；跨进程时按记录 pid 用 `taskkill /T /F` 或 SIGTERM/SIGKILL），更新 runtime 与最新 artifact 为 stopped。`stop` 对已停止实例是幂等的（返回 stopped）。

## 8. Web 控制台与 API

`web/app.py` 暴露：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/health` | 控制台健康 |
| GET | `/api/meta` | provider 安全配置、demo brief、7 个角色定义、运行汇总统计、控制台 URL |
| GET | `/api/runs?limit=` | 运行摘要列表（阶段完成数、产物数等） |
| POST | `/api/runs` | 启动运行。`{brief}` 省略时使用 demo brief；演示 Provider 校验 brief；返回 201 |
| GET | `/api/runs/{id}` | 完整运行：stages（checks、artifact 元数据）、最新 artifacts、events、token 用量 |
| POST | `/api/runs/{id}/resume` | 恢复失败/中断运行；已完成/进行中返回 409 |
| POST | `/api/runs/{id}/stop` | 停止该运行托管的本地实例 |
| GET | `/api/artifacts/{id}` | 返回 artifact 元数据与文本 content（不暴露服务器 path） |
| GET | `/api/docs` | OpenAPI Swagger UI |

实现要点：

- 所有 ServiceError 统一 `{"detail": "..."}` 与对应 400/404/409；FastAPI 请求校验 422。
- 启动运行在 daemon 线程执行，接口立即返回；控制台 SPA 每 1.4 秒轮询运行列表或当前运行，直到没有 active 运行；当页面不可见、创建表单打开、输入框聚焦时跳过轮询，避免打断用户输入。
- 控制台没有 WebSocket/SSE；单机本地轮询足够简单可靠，状态全部来自 SQLite。
- 前端无任何第三方库：hash 路由（overview/runs/run detail/agents/system）、自写轻量 Markdown 渲染器（先转义后渲染）、JSON 美化、HTML 产物用 `iframe sandbox=""`（脚本禁用）预览、其余为转义后的代码视图。所有动态文本经 `escapeHtml`。复制/下载 artifact 由 JS Blob 实现。
- 运行产物 `deployment.json` 的 URL 会做本地主机名适配（远程访问控制台时把 127.0.0.1 替换为当前页面的 hostname），方便通过局域网浏览器打开已部署实例。

## 9. 并发与生命周期

- 控制台可同时启动多个运行；每个运行一个 daemon 线程，各自持有 Orchestrator 实例。
- SQLite 使用 WAL 与每次操作独立连接，读与写可并发；写事务简短；唯一可能长时间占用的是外部 pytest/部署等待，不持有 DB 事务。
- `RunService._threads` 跟踪线程供 `wait_for_thread` 与冲突判断；`resume_run` 对进行中的运行返回 409。
- `DeploymentManager._lock` 是进程级 RLock，串行化部署/停止端口选择与进程表更新，避免多运行同时选同端口。
- 控制台优雅关闭不需要停止已部署应用；正在执行的 daemon 线程随进程结束。再次启动会把遗留 running 标为 interrupted，用户可点击恢复；实例进程可能仍存活并占用原端口，新部署会选邻近空闲端口（若同一 run 重新部署且有 runtime 记录健康，则先终止旧 pid）。
- 所有时间以 UTC ISO-8601 存储（Z），展示时转换为浏览器本地时间；运行/事件显示相对时间与完整时间 title。

## 10. 设计取舍与限制

| 取舍 | 原因 | 代价 / 后续 |
| --- | --- | --- |
| 固定 7 阶段顺序、不允许跳阶段或并发执行前后端 | 标准流水线强调契约与交接可追溯，演示效果稳定 | 真实 LLM 的端到端时延较高；后续可在 UI 完成后并行 frontend/backend |
| 不提供通用 shell 工具 | 安全边界可审计，避免模型执行任意命令；也是平台部署可移植的前提 | 模型无法自由运行任意构建工具；平台契约限定为 FastAPI/静态前端/pytest 兼容工程。其他技术栈需扩展 contract 与 runner |
| 单服务 SQLite | 零依赖、易运行、事务简单 | 不适合高并发写入/多实例；生产化迁移 Postgres/任务队列 |
| DemoProvider 只支持内置 brief | 不把固定模板包装成“任意需求都能做” | 要交付真实任意需求必须配置真实 LLM Provider；演示模式定位明确 |
| 预置 UI 场景模板 | 保证示例可复现且输出有设计质量 | 并非从自然语言到任意 UI 的通用生成器；真实模式的质量取决于模型与门禁 |
| `run_tests`/`deploy_local` 由平台实现 | 结果不可伪造；门禁解析真实 JUnit/HTTP | 目标工程的技术栈必须遵循平台约定 |
| 返工重置下游而非局部重跑 | 保持“完成阶段的上游证据均仍有效”的不变量 | 一处 UI 测试失败会重跑 backend/qa/devops，消耗更多时间/Token；预算保护总成本 |
| 中断恢复不保留返工反馈队列 | 简化持久化模型 | 中断发生在返工轮次中时，恢复相当于无反馈重试；可后续把 pending feedback 存入 runs.meta |
| 无鉴权、本地默认回环 | 单机演示定位 | 若暴露到网络必须放在身份感知代理/内网后；生产需加认证、CSRF、速率限制、CSP |

## 11. 扩展指南

- **接入新模型网关**：通常只需 `.env` 的 `MULTIJ_BASE_URL / MODEL / API_KEY`。若网关工具调用格式不同，在 `providers/` 新增实现 `LLMProvider.chat()` 并接入 `create_provider` 与配置校验。
- **新增/修改流水线角色**：在 `pipeline.py` 更新 `STAGES`（顺序、交付物、工具白名单、使命），在 `agents/prompts.py` 写角色提示词（说明 JSON schema、写入文件、验证步骤与 finish 约定），在 `gates.py` 增加独立门禁并在 `_GATES` 注册，更新 `orchestrator._QA_OWN_FAILURES`/路由 tokens（若影响 QA 归因）、`web` 角色页自动读取 pipeline、README 表格与测试。Demo 场景若要覆盖新阶段，还需在 `providers/demo.py` 的步骤/夹具与 `demo_scenario/` 中增补产物/文件。
- **新增工具**：在 `tools/toolbox.py` 的 `TOOL_SPECS` 定义 JSON Schema，在 `_dispatch` 实现并仅加入目标阶段 `StageSpec.tools`；写操作必须走 Workspace 权限策略或专用可信工具，并记录事件。工具要能面向模型返回 `{ok, ...}` 并容错参数错误。
- **新增演示场景**：新增 `scenario` 与 `DemoProvider` 分支，或在 `providers` 中做另一套 replay provider；`RunService.validate_brief` 保持对不支持输入的明确拒绝，不要悄悄伪造。
- **换目标技术栈（例如 React/Node）**：把平台契约、工具执行器、部署管理器（进程启动/健康检查）和门禁改成对应栈，或把前端构建与后端运行封装在受控的专用工具中；保留“产物即接口 + 独立门禁 + 有界返工”的骨架。

## 12. 验证与可观测证据

- 根项目测试（`tests/`）：核心单元（pipeline/config/DB/artifact 版本/工作区权限/Provider 协议/Demo 剧本/CLI 解析）、门禁缺省失败与边界、控制台资产静态安全、以及带真实 pytest + 真实 uvicorn 的 API/返工集成测试。`python -m pytest -q` 全量运行。
- 示例工程由 QA 阶段生成 46 个 pytest 用例（30 API 契约 + 8 UI 静态契约 + 8 验收场景），实际运行结果见 `examples/sample-run/artifacts/qa/v1/test-report.md` 与 `test-results.json`。
- 实机浏览器验证（非 CI 依赖）：Playwright + 本机 Chrome 对控制台（总览、运行列表、运行详情、角色矩阵、系统、新建弹窗、产物抽屉）与已部署的 DeskFlow（总览、列表、新建、流转、评论、搜索、我的请求、375px 移动端）进行点击、截图、控制台错误和横向溢出检查；截图收录在 `docs/screenshots/`。
- 当前环境 Docker daemon 未运行，因此容器镜像未在本机构建；Dockerfile/Compose 经语法配置检查与实际 Docker 构建由 CI workflow 覆盖。本地 Python 部署路径已实际验证。README 如实标注这一环境差异。

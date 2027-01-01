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
6. **本地优先与透明**：一个 Python 包（纯 API） + 顶层独立的 `frontend/` 前端工程（仅用 Vite 做构建与开发服务器）、SQLite、文件系统；无 Redis/消息队列/外部字体。前后端通过**同源代理**（Vite dev/preview 或 nginx）组合，详见 [docs/frontend-backend-separation.md](frontend-backend-separation.md)。所有状态可查、可恢复、可审计。

非目标：分布式高可用、多租户 SaaS、生产级身份与权限、在沙箱中执行任意模型生成命令、或替代完整 ITIL 平台。

## 2. 系统上下文

```text
                    ┌──────────────────────────────────────────────┐
  Operator ────────▶│  CLI (multijagent run / status / resume …)  │
                    │  Web Dashboard (frontend/ Vite + FastAPI)    │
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

`web/app.py` **只暴露 API**（页面由独立前端工程 `frontend/` 提供，见 [docs/frontend-backend-separation.md](frontend-backend-separation.md)；`GET /`、`GET /index.html`、`GET /static/*` 返回 404）：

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

---

## 13. v2.0 增补（优先于上文早期表述）

本节记录 2.0.0 的增量设计。前文对七阶段、门禁、权限、返工、存储与部署的基础描述仍然有效；涉及**上下文压缩、取消/恢复、并发恢复、访问保护、事件流、导出与预算**时，以本节为准。

### 13.1 上下文治理：以“完整轮次”为单位，绝不改写工具调用参数

> **2027-01-01 更新**：本节下方的旧实现（字符预算、`compact_history`、`prune_successful_write_rounds`）已不被运行时调用，只作为历史设计与兼容性工具保留。当前运行时改为 DSH 风格的 token 计量 + 工具结果 head/tail 修剪 + 同模型摘要 checkpoint + 上下文溢出恢复，见 [docs/context-management.md](context-management.md)。下面的“绝不改写工具调用参数、完整轮次边界、失败写入保留、写层拒绝占位符”教训仍是本次适配的不变量。

首次真实 `deepseek-flash` 长跑暴露了两个问题，并先后在 v2 中修复：

1. **写文件参数回灌导致平方增长**：模型写出的文件内容原样留在 assistant tool_call 历史里，下一轮提示又包含全部生成内容。该次试跑在一个阶段内把输入 Token 从约 4.8k 推到 51k。
2. **“省略占位符”被复制回文件**：第一版修复把历史里的 `write_file.content` 换成可读占位符，真实模型在修复门禁问题时把占位符当作内容写入 `app/main.py`，且反复复用了省略后的参数。写入层现拒绝占位符，但根因是**不能向模型提供看似可复制的伪工具参数**。

最终实现（`src/multijagent/agents/base.py`）：

- `_assistant_message` **始终保留真实工具调用参数**，符合 OpenAI tool protocol。
- `prune_successful_write_rounds(messages, start_index)`：一轮工具调用若全部成功、且含大内容写入（>1200 字符，整轮压缩价值 ≥3000 字符），就把该轮**完整移除**（assistant tool_calls + 所有匹配的 tool 结果），在原位置放一条 `system` 摘要，例如“write_file(app/main.py, 30460 字符) 已落盘；如需修改先用 read_file”。不再留下伪 `content` 或 `content_chars` 参数。模型靠读取工具拿回实际内容。
- **失败的写入绝不压缩**：写参数 JSON 被截断、被沙箱拒绝、占位符被拒绝等失败轮次原样保留，模型能看到真实错误并修正。`finish_reason=length` 会给“缩短/拆分写入”的明确提示。
- `compact_history(messages, budget)`：当整段历史仍超过 `LLM_HISTORY_CHAR_BUDGET`（默认 120,000 字符），从最早开始**丢弃完整工具轮次**，插入一条 `system` 省略说明。只在非 `tool` 消息边界切分，绝不会留下孤立的 tool 结果；system prompt 与初始 user brief 不动。最后至少保留最后一个完整轮次以保证工具协议有效，即使暂时超预算。
- 成功压缩都会记 `context_compacted` 审计事件；写入轮次的 `data.phase="write_prune"`，整段丢弃则由运行循环记录 before/after 字符数。
- 写入层 defense-in-depth：`Workspace.write_text` / `ArtifactStore.write_text` 拒绝内容 ≤1200 字符且包含省略标记的占位符；`ToolBox._content_arg` 对付 `content_omitted` 的复用参数给出“不要复用、先 read_file”的明确错误。

> 真实运行结果与修复过程见 README「真实模型验证记录」。该设计决定不是理论推演，而是由两次真实失败推动的。

### 13.2 Token 预算与输出控制

- `LLM_MAX_OUTPUT_TOKENS`（默认 8,192）→ 请求 `max_tokens`；真实 DeepSeek 验证 32768 可用。单次写入过大时，模型应拆分为 `app/` 下多个模块（提示词已授权并可拆 `core.py`、`services.py`、`queries.py` 等；`app/main.py` 入口与静态目录归属不变）。
- `LLM_HISTORY_CHAR_BUDGET`（默认 120,000 字符，最低 20,000）：旧 v2 字符预算，**运行时已不使用**；当前 token 上下文配置见 [docs/context-management.md](context-management.md)。
- `LLM_MAX_TOTAL_TOKENS`（默认 2,000,000；0 表示不设硬上限）：**每次模型返回后立刻检查** `input_tokens + output_tokens`（SQLite runs 累计），达到即抛出 `TokenBudgetExceeded`，`Orchestrator._finish_budget_exceeded` 不做返工，直接：停止该 run 的托管部署（若有）→ 当前阶段 + `token_budget` failed check → run `failed` → `run_failed` 事件（`data.reason="token_budget"`）。会话查询方法 `Database.get_token_totals`。可通过 `multijagent resume RUN_ID` 在调高预算后继续（预算按累计 Token 判断，不会“恢复即清零”）。
- OpenAI provider 解析 `usage`、`finish_reason`、`reasoning_content` 并返回；`reasoning_content` 会回传 assistant 历史；429/5xx 按 `Retry-After` 或退避重试（默认共 2 次）；400/413/422 的错误消息提醒上下文/token 限制。
- `doctor --live` 只调用 GET `/models`；不发起计费 chat。

### 13.3 取消、恢复说明与多进程恢复归属

- `run.cancel_requested` 与 `RunStatus.cancelled`、`StageStatus.cancelled`；`POST /api/runs/{id}/cancel` 返回当前 run（202/200 语义由状态体现）。`RunService.cancel_run` 对 queued/running 写标志与 `run_cancel_requested` 事件：若本进程有活动线程，等它协作退出；若没有活动线程但另一进程的 `worker_pid` 还活着，也只置标志，由 worker 退出；仅当 run 无人认领（或 owner 已死）才立即持久化 cancelled。
- `DeliveryAgent` 在 loop 顶部、provider 返回后、每个 tool 调用前检查 `AgentContext.is_cancelled`（DB 标志），抛出 `RunCancelled`。`Orchestrator` 将当前阶段标 cancelled（summary “用户已取消运行”）、停止已有部署、`finish_run("cancelled")`、事件 `run_cancelled`。取消后可 `resume`，从最早未完成阶段重新开始；`set_run_queued` 会清理 cancel_requested。
- `resume_run(run_id, background=True, note=...)`：可选“操作者恢复说明”≤4000 字符，会注入**从最早未完成阶段起的所有后续阶段** feedback（因中断而丢失的 QA 返工反馈可用它重建）；事件 `run_resume_note` 记录预览与 `data.applies_to`，`run_resumed` 记录 start_stage。API：`POST /api/runs/{id}/resume` JSON 可选 `{"note":"..."}`；CLI：`multijagent resume RUN_ID --note "..."`；控制台恢复按钮不传 note。该机制用于从真实模型事故（文件被截断/内容损坏）恢复并明确修复指令。
- `runs.worker_pid`：`RunService._spawn` / 同步运行前写入 `os.getpid()`；`finish_run` 与 `set_run_queued` 清空。`Database.recover_interrupted()` 只把 `worker_pid IS NULL` 或进程已不存在的 queued/running 标记 interrupted，并把对应 running stages 标 interrupted；活着的 CLI/dashboard worker 不被误伤。PID 存活检查 Windows 用 `OpenProcess`，POSIX 用 `os.kill(pid, 0)`（`_pid_alive` 可测试替换）。启动第二个控制台不再自动中断另一个进程正在跑的 run。

### 13.4 事件流：SSE + 轮询降级

- `GET /api/runs/{run_id}/events/stream?after=0`：FastAPI `StreamingResponse`，`media_type=text/event-stream`，`Cache-Control: no-cache, no-transform`，`X-Accel-Buffering: no`。每 0.45s 检查 `db.get_events_after(run_id,last_id,500)` 与 `get_run_lifecycle`；每条普通事件写 `id: <event id>\ndata: <event json>\n\n`（无 event 名，前端 `onmessage` 统一处理）；终态且无新事件后发送 `event: stream_end` 并结束；10s 无事件发 `: keep-alive`；DB 错误发 `event: stream_error`；客户端断开经 `request.is_disconnected()` 退出。进入流前调用 `service.get_run` 做题 404 校验。
- 数据库：`get_events_after`（limit 1..1000）、`get_run_lifecycle`（只读 status/current_stage/updated_at/cancel_requested，避免轮询拉全量 events/artifacts）。
- 前端：`syncRunEventStream(runId, run)` 仅在 active run 时用 EventSource；事件经 180ms 去抖后 `loadRun` + `refreshRuns`；`stream_end` 触发收尾刷新并关闭；路由切换/完成/取消时关闭；1.4s 轮询保留为断线/代理不支持 SSE 的兜底。渲染时避免覆盖打开中的产物抽屉（刷新调度在 createOpen 时跳过；后续轮询兜底）。
- 认证开启时：同源 EventSource 自动携带 HttpOnly Cookie；Bearer 客户端调用流接口用 header。SSE 事件不含 API Key、环境变量或 workspace 本地路径等敏感字段（事件本来仅审计摘要）。

### 13.5 便携交付包导出

- `src/multijagent/export.py::build_run_export(db, runs_dir, run_id)` → `(zip_bytes, "<run_id>-delivery.zip")`；`GET /api/runs/{id}/export` 与 `multijagent export RUN_ID [-o FILE]` 使用同一实现。
- zip 内容：`README.txt`、脱敏 `run-summary.json`（去掉 `workspace_path`，`workspace_root:"workspace"`，每个 artifact 增加 `archive_path`）、`artifacts/<stage>/v<n>/<name>` **全部版本**、`workspace/...` 交付工作区。
- 排除：`__pycache__`、`.pytest_cache`、`.ruff_cache`、`.venv`、`data`、`node_modules`、`.git`、`.env` 与 `.env.*`（保留 `.env.example`）、`*.db`、`*.log`、`*.pyc`、符号链接；上限 200MB（413）。导出前验证 run 存在（404）。该排除是安全边界，不是“可配置打包任意目录”。
- 与 `examples/sample-run/` 的关系：示例快照是手工复制的审计证据（脱敏），与真实 API 导出的 zip 独立；导出包可在任意机器解压复核产物、源码与摘要。

### 13.6 可选访问保护与 HTTP 加固

- `Settings.access_token` 读取 `MULTIJ_ACCESS_TOKEN`（默认空）。**为空时不改变原本地体验**；非空时 middleware 对所有 `/api/*` 除 `/api/health`、`/api/ready`、`/api/auth/login`、`/api/auth/status` 外要求：
  - `Authorization: Bearer <token>`（常量时间 `hmac.compare_digest`）或
  - HttpOnly、SameSite=Strict、Path=/、7 天有效的 `multij_access` Cookie。
  不满足返回 401 JSON。**后端不再提供任何页面**（`GET /`、`GET /index.html`、`GET /static/*` 一律 404）：登录门由独立前端工程 `frontend/` 在浏览器侧渲染，前端调用 `/api/auth/status` 判断是否需要登录、拿到 401 即显示令牌输入页，登录成功后继续原页面（见 [docs/frontend-backend-separation.md](frontend-backend-separation.md)）。`/api/docs` 在开启保护时也需要登录 Cookie/Bearer；`/openapi.json` 仍为 FastAPI 默认公开（schema 不含数据/密钥）。
- 新路由：`GET /api/auth/status`（{required, authenticated}）、`POST /api/auth/login` `{token}`（错误 401“访问令牌不正确”，成功设 Cookie）、`POST /api/auth/logout`（清 Cookie；自身受保护）。`AuthRequest.token` 长度 1..1024。注意：共享令牌不是多用户系统，见 security.md。
- 前端：`api()` 在 401 设置 `error.status`；`refreshMeta`/`refreshRuns` 捕获 401 → `state.authRequired=true`；`renderAuthGate()` 显示登录卡（password input、aria-describedby、role=alert 错误、自动重新加载成功后继续原页面）；系统页显示访问保护状态与退出按钮；`MULTIJ_ACCESS_TOKEN` 不写入前端或 meta。
- 响应头：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer` 全局；`/api/*` 默认 `Cache-Control: no-store`（SSE 自行覆盖为 no-cache/no-transform）。`/api/ready` 做 DB 探测并返回 200/503、provider/model/api_key_configured/version。
- 认证开启时 CLI（`run`/`dashboard` 本机）不受影响（它直接用 DB/Service 而非 HTTP）；浏览器控制台与 API 调用方需要令牌。

### 13.7 v2 API 摘要（新增）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/ready` | DB 可用性/版本/provider 的就绪探针（503=degraded，仍返回 JSON） |
| POST | `/api/runs/{id}/cancel` | 请求取消；run 不存在 404；非 queued/running 冲突 409（ServiceError 映射） |
| POST | `/api/runs/{id}/resume` | 可选 JSON `note`；从最早未完成阶段恢复 |
| GET | `/api/runs/{id}/events/stream?after=N` | SSE 实时事件流（终态结束；404 先验） |
| GET | `/api/runs/{id}/export` | zip 下载，`Content-Disposition: attachment; filename="<id>-delivery.zip"` |
| GET | `/api/auth/status` | 是否开启访问令牌及当前是否已认证 |
| POST | `/api/auth/login` / `logout` | 登录（写 Cookie）/退出（清 Cookie） |

### 13.8 领域通用化与提示词

- 平台契约固定：FastAPI app/main.py（create_app + 模块级 app + DESKFLOW_DB + /api/health）、纯原生静态三件套、pytest/`run_tests`、`deploy_local`。业务由该次 `requirements.json` / `backlog.json` / `contracts.md` 决定。
- frontend/backend/qa/devops 提示词移除了 DeskFlow 特定端点/实体/DOM 标记硬编码：前端按 contracts 实现并保留平台可测试标记（`#app`、`#main-content`、`#toast-region`、`[data-nav]` 等，contracts 更具体时以 contracts 为准）；后端实现契约中的实体与 API；QA 测试按该项目的 AC/端点编写（16–30 个高价值用例、三文件结构仍为平台 QA 契约）；DevOps smoke 只固定 health/首页/OpenAPI，业务只读 GET 按该项目 OpenAPI 选 1–2 个。
- backend 可在 `app/` 下按需拆分业务模块（真实运行中出现了 core/services/filters/schemas/queries 等拆分）；`app/static/` 仍属于前端、不得覆盖。
- 提示词加入精炼与成本控制要求（文档篇幅、避免重复读大文件）；仍需真实模型遵守，属于软约束而非门禁。
- **部署冒烟去业务化**：真实鉴权应用暴露了 `DeploymentManager._run_smoke_checks` 仍把 v1 DeskFlow 的 `/api/tickets`（匿名 200 数组）与 `/api/stats` 当作必需检查的问题；鉴权应用返回 401 被误判 unhealthy 并触发错误返工。v2 最终实现：`health`（启动轮询）、`homepage`、`openapi` 与任何非 optional 检查是必需项；`tickets_api`、`stats_api` 标记 `optional:true`，通过时不阻塞，失败只留证据不导致 unhealthy。`_gate_devops` 只要求非 optional 检查全部通过且至少 2 项；Demo/集成测试的 5 项仍全过（因业务接口兼容）。新增两个根测试覆盖。

### 13.9 数据库迁移与测试

- 迁移为幂等加法：检查 `PRAGMA table_info(runs)`，缺则 `ALTER TABLE ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0`、`worker_pid INTEGER`。v1 数据库启动即完成；已有运行、产物与事件不删除/不重写。
- 新增测试文件 `tests/test_v2_features.py`（15 项）：导出 zip 与敏感排除、ready/安全头、取消 API、SSE 重放/终止、可选访问令牌 Cookie/Bearer/退出、协作式取消、worker_pid 归属恢复、旧库迁移、Token 预算硬停止、成功写入轮次剪枝/失败保留/整轮丢弃（防回归真实事故）、`_content_arg` 提示、后端门禁 APIRouter 风格、OpenAI payload/reasoning/Retry-After、旧业务冒烟探针可选/不阻塞、devops 门禁忽略 optional 失败。`tests/test_live_gateway.py` 为显式 `MULTIJ_LIVE_TEST=1` 才运行的真实模型工具调用冒烟（默认 skip，不消耗 Token）。`tests/test_service_api_e2e.py` 增加恢复说明 `run_resume_note` 断言；`tests/test_gates_and_web.py` 更新版本断言。根项目最终实测 42 collected：41 passed、1 skipped。
- 完整数字随最终运行在 README / CHANGELOG 中同步；此处避免复制会过期的总数。

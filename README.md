# Multi-JAgent

Multi-JAgent 是一个本地运行的 **Agent Harness 与控制台**：主 Agent 根据任务动态选择/派发 SubAgent 团队，在隔离工作区内读写文件、检索、调用工具、执行测试与本地部署，并把每一步的上下文、工具调用、费用、缓存和产物记录为可审计事件。

当前版本：`2.0.0`（开发中更新见 [CHANGELOG.md](CHANGELOG.md)）。

![Multi-JAgent 执行轨迹与上下文面板](docs/screenshots/dashboard-current.png)

> **前后端已分离**。`frontend/` 是独立 Vite 工程；后端只提供 JSON/SSE API，不再托管页面。
> 打开 `http://127.0.0.1:8787/` 得到 404 是正确行为，请访问前端端口（见下方启动步骤）。

## 主要能力

- **动态主 Agent + SubAgent**：内置 `explorer` / `architect` / `coder` / `reviewer` / `devops` / `general` / `analyst` / `writer` 角色模板，也可动态注册角色；支持前后台派发、`send_subagent_message` 返工、并发/数量预算。默认是**两层团队**（主 Agent → 直接 SubAgent，`max_subagent_depth=1`）；只有显式调高深度且父角色允许嵌套时才启用第三层。
- **工具与边界**：文件读写/搜索、网页抓取与搜索、脚本命令、测试、应用部署、产物版本、Git 状态/Diff 与可选 worktree；按权限模式（`read_only` / `workspace_write` / `full_access`）和 `write_scope` 限制写操作。
- **上下文管理（DSH 风格）**：token 使用量锚点 + 启发式压力估算、超大工具结果 head/tail 修剪、同模型摘要 checkpoint（`<compacted-summary>`）、上下文溢出重试、原始内容归档；见 [docs/context-management.md](docs/context-management.md)。
- **可观测性**：每次 LLM 调用快照（`runtime/llm_calls/<step>.json`）、上下文压缩归档、`llm_call` / `context_compacted` 事件、token/成本/缓存命中统计、上下文透视弹窗。术语与 DSH 对齐：
  - `turn_index`：外层一次用户任务 / follow-up / resume 调用；
  - `step_in_turn`：当前 turn 内的模型调用步，从 1 开始；
  - `step`：跨主/子 Agent 的全局快照序号；
  - `main_agent_max_turns` 是历史字段名，语义为“每 turn 的最大 step 数”。
- **任务路由与提示词分层**：主提示词按 `main.identity`、`main.task_routing`、`main.subagent_catalog`、`main.collaboration_protocol`、`main.runtime_environment` 与项目规则/记忆/Skills 等命名 section 组装（`subagents/prompt_layers.py`）。普通知识问答默认直接回答，不派子 Agent、不写文件；只有交付型任务进入工程协作流程。详见 [docs/prompt-and-eval-research.md](docs/prompt-and-eval-research.md)。
- **恢复与交付**：协作式取消、按 run 恢复（带 `--note`）、中断子 Agent 恢复、SSE 实时事件、产物/工作区导出、可选访问令牌（Cookie / Bearer）与用户角色权限。
- **前端独立工程**：Vite 构建的原生 JS/CSS 控制台，包含会话、任务看板、用量账单、工程回归评测、记忆、规则、MCP、运行设置与用户管理；图表显示按每次调用实际窗口计算的上下文压力、缓存命中、turn/step 和显著缓存回退点。

## 快速开始

### 环境要求

- Python **≥ 3.11**
- Node.js **≥ 20.19 或 22**（只有开发/构建前端时需要）
- 可选：Google Chrome（浏览器 UI 冒烟）；Docker Desktop（容器部署时）

### 1. 安装后端

```powershell
cd D:\Project\Multi-JAgent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # 然后填入 LLM_API_KEY / 模型配置；不要把 .env 提交到 Git
```

### 2. 启动后端 API（默认 8787）

```powershell
.\.venv\Scripts\python.exe -m multijagent dashboard --port 8787
```

`dashboard` 是历史子命令名；现在它只提供 `/api/*`、`/openapi.json` 与 SSE。`GET /`、`/index.html`、`/static/*` 返回 404。

### 3. 启动前端控制台

```powershell
cd frontend
npm ci
npm run dev          # http://127.0.0.1:5173，/api 代理到 http://127.0.0.1:8787
# 或预览生产构建：
npm run build
npm run preview -- --port 4173    # http://127.0.0.1:4173
```

如果 Windows 报 `listen EACCES`（保留端口），改用空闲端口，例如 `npm run preview -- --port 5180`，然后打开 `http://127.0.0.1:5180`。`dashboard --open` 会打开 `MULTIJ_FRONTEND_URL`（默认 `http://127.0.0.1:4173`），不会打开 API 的 8787 根路径。

前端环境变量：

| 变量 | 用途 |
|---|---|
| `MULTIJ_API_TARGET` | Vite dev/preview 的 `/api` 代理目标，默认 `http://127.0.0.1:8787` |
| `MULTIJ_PREVIEW_API_TARGET` | 仅 preview 覆盖代理目标 |
| `MULTIJ_FRONTEND_URL` | `dashboard --open` 与 `scripts/browser_smoke.py` 的前端地址 |

### 4. 运行任务

```powershell
# 离线 Demo，不消耗真实模型 Token
.\.venv\Scripts\python.exe -m multijagent run --demo --provider demo --port 0

# 真实模型：先在 .env 配置 LLM_BASE_URL / LLM_MODEL_NAME / LLM_API_KEY
.\.venv\Scripts\python.exe -m multijagent run --task "为销售团队做一个客户拜访记录与跟进看板：支持录入、按状态与负责人筛选、本地持久化。"

# 同一 run 追加任务（保留上下文）
.\.venv\Scripts\python.exe -m multijagent followup <run_id> "补充按日期排序并更新测试。"

# 恢复 / 取消 / 状态 / 导出
.\.venv\Scripts\python.exe -m multijagent resume <run_id> --note "修复 QA 反馈的问题"
.\.venv\Scripts\python.exe -m multijagent cancel <run_id>
.\.venv\Scripts\python.exe -m multijagent status <run_id>
.\.venv\Scripts\python.exe -m multijagent export <run_id> -o exports\<run_id>.zip
```

完整命令可用 `python -m multijagent --help` 或各子命令 `--help` 查看。关键 HTTP 接口：

- `GET /api/health`、`GET /api/ready`、`GET /api/meta`
- `POST /api/runs`（创建）、`POST /api/runs/{id}/followup`、`POST /api/runs/{id}/resume`、`POST /api/runs/{id}/cancel`
- `GET /api/runs/{id}`、`GET /api/runs/{id}/events/stream`（SSE）
- `GET /api/runs/{id}/context-snapshots/{step}`（上下文透视）
- `GET /api/analytics/usage`（用量/费用/缓存）、`GET /api/evals`（工程回归记录）

需要让 Agent 调用 shell 命令时，设置 `MULTIJ_ALLOW_SHELL=1`（或在 run 权限为 `full_access`）；默认关闭。`.env` 中当前配置的密钥/模型只在本机有效，本 README 不重复密钥，也不假设具体模型上限。

## 配置速查

完整模板见 [.env.example](.env.example)；下面只列关键项（代码默认值为准）。

| 变量 | 说明 |
|---|---|
| `LLM_BASE_URL` / `LLM_MODEL_NAME` / `LLM_API_KEY` | 兼容 OpenAI 的网关；`LLM_*` 优先于旧 `MULTIJ_*` 别名 |
| `MULTIJ_PROVIDER` | `demo` 或 `openai`；不设时检测到 `LLM_*` 自动用 `openai` |
| `LLM_MAX_OUTPUT_TOKENS` | 请求 `max_tokens` / 上下文预算公式的 O |
| `LLM_MAX_TOTAL_TOKENS` | 每个 run 累计 input+output 硬预算；达到即失败（0=不限） |
| `LLM_CONTEXT_WINDOW` / `MULTIJ_CONTEXT_WINDOW` | 模型上下文窗口 W（token）；默认 524288（DeepSeek flash 需按实际路由确认） |
| `LLM_COMPACTION_THRESHOLD_RATIO` / `LLM_COMPACTION_HEADROOM_TOKENS` / `LLM_COMPACTION_RETAIN_RATIO` | 压缩阈值/余量/近期保留，默认 0.8 / 65536 / 0.16 |
| `LLM_TOOL_PRUNE_THRESHOLD_CHARS` / `..._HEAD_CHARS` / `..._TAIL_CHARS` | 压缩触发后工具结果 head/marker/tail 修剪，默认 8192 / 4096 / 1024 |
| `MULTIJ_CONTEXT_COMPACTION` | 上下文管理总开关，默认 `true` |
| `MULTIJ_MAIN_AGENT_MAX_TURNS` / `MULTIJ_SUBAGENT_MAX_TURNS` | 每个外层 turn 的最大 step 数（默认 24 / 16） |
| `MULTIJ_MAX_SUBAGENT_DEPTH` | 子代理嵌套深度上限，默认 **1**：主 Agent 可派直接 SubAgent，但 SubAgent 不再派孙代理。设为 2 才开启第三层（仅 `general` 或自定义 `allow_nested_subagents=True` 的角色可用） |
| `MULTIJ_ALLOW_SHELL` | 是否允许 `run_command`（默认 `false`） |
| `MULTIJ_ACCESS_TOKEN` | 可选共享访问令牌；开启后 API 需 Cookie/Bearer |
| `MULTIJ_HOST` / `MULTIJ_PORT` | 后端监听地址/端口，默认 `127.0.0.1` / `8787` |

> `LLM_HISTORY_CHAR_BUDGET` 是旧版字符预算兼容字段，当前运行时已不再使用。

## 工程结构与架构

```text
frontend/                    独立 Vite 前端（原生 JS + Vite，无 UI 框架）
  src/app.js                 路由、状态、页面
  src/js/inspector.js        执行轨迹 / 上下文与缓存图表 / 协同成员
  src/js/views_workspace.js  用量账单、工程回归、记忆、规则、MCP、设置、角色模板
src/multijagent/
  subagents/runtime.py       主 Agent run_loop、子 Agent 线程/工具循环、恢复
  subagents/profiles.py      SubAgent 角色模板与提示词构造
  subagents/prompt_layers.py 有序 PromptSection 组装器
  subagents/context_mgmt.py  token 压力计量、工具修剪、摘要 checkpoint、溢出恢复
  subagents/compaction.py    旧版字符预算 helper（仅兼容旧调用/测试）
  providers/                  OpenAI-compatible / demo provider
  tools/                     工作区、测试、部署、Git、web 搜索等工具
  service.py / db.py         RunService、SQLite 持久化、统计
  web/app.py                 纯 API FastAPI 应用（无静态页面路由）
  evals.py                   本机工程回归 Eval Harness
  cli.py                     multijagent CLI
scripts/verify.ps1|sh        全量校验（ruff、compileall、前端 build/dist 断言、pytest）
scripts/browser_smoke.py     可选 Playwright 真实 Chrome UI 冒烟
deploy/nginx/frontend.conf   生产前端静态 + /api 反向代理
Dockerfile                   多阶段：frontend-build → nginx 前端 / 纯 API 后端
docs/                        设计、边界、上下文、前后端分离、提示词/评测研究
```

请求路径：

```text
浏览器前端 (5173 / 4173 / 5180 / nginx 8080)
   └─ /api/* 同源代理 ─→ FastAPI 后端 (8787)
                           └─ RunService → SubAgentOrchestrator
                                               ├─ Main Agent run_loop
                                               ├─ SubAgent runtime(s)
                                               ├─ SQLite (data/) + 文件系统 (runs/)
                                               └─ Provider / Tools / TestRunner / Deployment
```

后端只持有 JSON/SSE API 与运行数据；前端为纯静态构建产物，开发用 Vite、生产由 nginx 提供静态文件并反代 `/api`。同源代理是 `SameSite=Strict` 登录 Cookie 与 SSE 正常工作的前提；跨域分离部署需要额外设计 CORS/Cookie。

### 上下文管理与历史语义

- 模型上下文存储在 `runs.messages_json` / `subagents.messages_json`；压缩只改这份模型窗口，同时原始片段归档在 `runs/<run_id>/runtime/context_compactions/*.json`。
- `conversation_turns` 是给 UI 的追加式对话记录，不是模型输入。
- 每次调用快照 `runs/<run_id>/runtime/llm_calls/<step>.json` 包含 prompt、buckets、context window/threshold、hash 等；上下文透视把相邻快照的缓存变化归因为 `cold_start` / `cache_hit` / `large_append` / `cache_break`。
- **当前不是完整事件溯源**：恢复以最后一次保存的 `messages_json` 为准，不是从 append-only 事件日志重建。该边界的详细说明见 [docs/context-management.md](docs/context-management.md)。
- token 压力是“网关 usage 锚点 + 启发式增量”，不是精确 tokenizer；阈值是提前压缩的软目标。真实窗口以 provider 声明与 `usage` 为准。

## 工程回归评测（Eval Harness）

`基准评测` 页面已更名为 **工程回归评测**：它运行确定性的本机工程检查（安全拦截、只读零写入、工作区隔离、checkpoint 回滚、失败熔断、环境变量脱敏）以及从历史失败 run 收集的回归用例。

- 它**不是** SWE-bench Verified / Terminal-Bench 这类模型能力 benchmark；单次通过率只用于工程防回退。
- 当前页面会明确显示这一定位；`multijagent eval` / `POST /api/evals/run` 运行的是回归集。
- 关于 DSH、Claude Code、Codex 的提示词分层与 Anthropic/OpenAI 的评测实践，见 [docs/prompt-and-eval-research.md](docs/prompt-and-eval-research.md)。建议下一步：给失败回放增加真实 fail-to-pass grader，再拆 capability / regression 两个 suite。

## 验证

```powershell
# 完整本地验证（Windows PowerShell；Linux/macOS 用 scripts/verify.sh）
.\scripts\verify.ps1

# 可选真实浏览器 UI 冒烟（需要 Chrome + Playwright）
.\.venv\Scripts\python.exe -m pip install -e ".[browser]"
$env:MULTIJ_FRONTEND_URL = "http://127.0.0.1:4173"   # 或本机实际预览端口，例如 5180
.\.venv\Scripts\python.exe scripts\browser_smoke.py --dashboard-url $env:MULTIJ_FRONTEND_URL
```

- `verify` 的顺序：ruff → compileall → 前端 `npm run check` / `npm run build` / dist 断言 → `pytest`。
- 当前自动化测试约 137 项；具体通过数、skip 项及前端构建 hash 以每次 `verify` 输出为准。
- `browser_smoke.py` 覆盖：会话首页、执行轨迹、上下文透视、图表双轨/融合、暗色/亮色、协同成员入口、权限菜单、新建任务弹窗、角色模板/账单/回归/记忆/规则/MCP/设置/用户等全部侧栏视图、桌面与 390px 响应式。
- Docker 相关内容可通过 `docker compose config -q` 静态检查；真正 `docker compose up --build` 需本机 Docker daemon 运行。GitHub Actions workflow 见 [.github/workflows/ci.yml](.github/workflows/ci.yml)（Python 3.11–3.13 矩阵、前端构建、wheel-only package 校验）。

## 文档

- [上下文管理与压缩实测](docs/context-management.md)
- [提示词分层与 Agent 评测调研](docs/prompt-and-eval-research.md)
- [前后端分离改造说明](docs/frontend-backend-separation.md)
- [安全边界](docs/security.md)
- [架构说明](docs/architecture.md)（包含历史设计；以本次前后端分离/上下文/提示词文档为最新补充）
- [产品差距与演进路线（Backlog）](docs/product-backlog.md)（对标主流 Agent 的差距清单 + 带 ID 的可领取任务，逐条改造用）
- [改动流程（审计 → 改动 → 合并）](docs/change-process.md)（门禁 G0–G6、审计三查、提交规范、回滚与自修改风险）
- [更新日志](CHANGELOG.md)

## 已知边界

- 未实现 DSH 式完整事件溯源 Session；当前恢复依赖 `messages_json` 快照，压缩原文在旁路归档而非可回放事件流。
- 上下文测压不是精确 tokenizer；摘要调用与普通调用分开记录，但 UI 会明确标注是否包含摘要。
- 前端交互仍使用原生 JS + `window.MJ` 全局，只由 Vite 打包，不是框架化组件工程。
- 生产容器的 nginx/Compose 路径需在可用 Docker 环境实测；本机若 Docker daemon 未启动，只验证配置语法与 CI 工作流。
- 普通知识问答默认不写文件、不派子 Agent；如果用户明确要求“写成文件/报告/代码”，才会进入交付型工作区流程。

## 许可

MIT，见 [LICENSE](LICENSE)。

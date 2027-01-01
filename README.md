# Multi-JAgent 2.0

**七个专家角色，一条可审计、可控制、可恢复、可导出的真实交付流水线。** 从一句需求出发，依次经过需求分析 → 产品规划 → UI 设计 → 前端开发 → 后端开发 → 测试验证 → 运维部署，交付一个**真实运行、真实测试、真实部署**的软件，而不是一组看起来合理的文档。

- 前端控制台（**前后端已分离**）：容器 <http://127.0.0.1:8080> · 本地 preview <http://127.0.0.1:4173> · 开发 <http://127.0.0.1:5173>
- 后端 API <http://127.0.0.1:8787>：**只提供 `/api/*` 与 `/openapi.json`**，不再托管页面；直接访问 `GET /`、`/index.html`、`/static/*` 返回 **404 属预期**
- 示例应用 DeskFlow（当前本机会话）：<http://127.0.0.1:8765>
- 项目位置：`D:\Project\Multi-JAgent`（Python 3.11+；`.venv` 已创建）
- 当前 `.env` 已配置 DeepSeek 兼容网关 `deepseek-flash`；**默认运行真实模型会消耗 Token**（Key 只存在被 `.gitignore` 忽略的 `.env`，不提交、不显示、不写入数据库/日志）

![Multi-JAgent 交付指挥台](docs/screenshots/dashboard-overview.png)

> **2.0.0 是产品加固版本**：真实模型网关与预算、上下文治理、协作式取消、SSE 实时事件、交付包导出、可选访问保护、归属感知的恢复、领域通用化提示词，以及从一次真实 `deepseek-flash` 长跑中修复的事故和回归测试。详见 [CHANGELOG](CHANGELOG.md)、[架构说明](docs/architecture.md)、[安全边界](docs/security.md)、[产品成熟度对标](docs/product-maturity.md)。

---

## 1. 已经真实跑通的两种运行

### 1.1 真实 deepseek-flash 端到端验证（操作者协助收敛）

| 项目 | 实测结果 |
| --- | --- |
| 任务 | DeskFlow 内部 IT 服务台（内置 demo brief） |
| 运行 id | `run-20261229-152613-3bb0d3` |
| 时间 | 2026-12-29 23:26:13 → 2026-12-30 00:49:53（Asia/Shanghai，约 83 分 40 秒；含多次恢复与等待） |
| 模型 | `deepseek-flash` · `https://api.deepseek.com` · `LLM_*` 配置 · OpenAI 兼容工具调用 |
| 结果 | **completed，7/7 阶段全部通过独立门禁** |
| 门禁 | 40/40 项通过（7 + 6 + 6 + 5 + 4 + 5 + 7） |
| 阶段尝试 | 需求 1、产品 1、UI 2（JSON 返工）、前端 4、后端 10、QA 3、运维 2；长程真实模型与平台缺陷导致了大量重试，全程保留尝试/门禁/返工审计 |
| QA 测试 | **47 passed / 0 failed / 0 errors / 0 skipped**（真实 pytest，约 22 秒；最终在 `artifacts/qa/v3/`） |
| 产物 | 13 个最新产物；所有版本（UI v1/v2、QA v1/v2/v3、DevOps v1/v2 等）都在导出 zip 与 `examples/real-deepseek-flash-run/artifacts/` |
| 审计 | 781 条事件（工具调用、门禁、尝试、返工、恢复、上下文压缩、平台修复后恢复说明） |
| 部署 | `http://127.0.0.1:8766` healthy；平台必需冒烟 health/homepage/openapi 通过；生成应用的 `deploy/smoke_test.py` **6/6 通过**。旧 DeskFlow 的 `/api/tickets` 业务形状探针被标为 optional，鉴权应用返回 401 不阻塞 |
| Token 消耗 | **input 11,822,859 / output 1,262,648（合计 13,085,507）**，包含所有恢复、返工、重试；这是真金白银的网关消耗，按 DeepSeek 定价计费 |
| 可复核快照 | [`examples/real-deepseek-flash-run/`](examples/real-deepseek-flash-run/README.md)（脱敏摘要、全部版本产物、交付源码、测试）；本机原始运行在 `runs/run-20261229-152613-3bb0d3/`，导出包在 `exports/run-20261229-152613-3bb0d3-delivery.zip`（ignored） |

> **重要披露：这不是一次零干预的全自动首跑。** 真实模型生成了绝大部分代码/文档/测试，但本次验证中操作者多次用 `resume --note` 注入 QA 反馈并调高/调整 LLM 限制（最终输出上限 131072、临时总预算 15,000,000、45 turns、600s timeout）；在 QA 指出失败后，操作者直接修复了 4 个具体生成缺陷/测试夹具（错误口令 401、评论活动事件 `note`、`seed=False` 演示账号目录为空、`test_passwords...` 的 fixture 先初始化 DB），清理了一个 QA 临时探针，并在平台旧部署冒烟误报触发错误返工后恢复了已完成阶段的状态。平台根因（上下文压缩设计、部署可选冒烟探针）已修复并加测试；运行的全部事件与操作者恢复说明都在审计里可查。请不要把本结果宣称为“无人干预一次通过”。

> 真实运行耗时长、消耗 Token 高：这个任务产生了大量上游文档/代码与多轮模型读取，`deepseek-flash` 在本任务消耗了约 1308 万 input+output Token。建议按预算使用并在开始前设置可接受的 `LLM_MAX_TOTAL_TOKENS`。运行过程、失败修复与经验见 [产品成熟度对标](docs/product-maturity.md) 与 [CHANGELOG](CHANGELOG.md)。

![真实 deepseek-flash 交付运行](docs/screenshots/real-run-dashboard.png)

真实运行生成的 DeskFlow 应用登录页与工单页（本地演示账号）：[登录页](docs/screenshots/real-app-login.png) · [登录后我的工单](docs/screenshots/real-app-tickets.png)。该应用已自带本地会话鉴权、5 个演示账号、角色权限、SLA 与内部备注语义。

### 1.2 离线 Demo 参考交付（v1.0 的确定性基准）

| 项目 | 实测结果 |
| --- | --- |
| 示例任务 | **DeskFlow 内部 IT 服务台**（内置 Demo 场景） |
| 运行 id | `run-20261229-150437-88f4d3` |
| 时间 | 2026-12-29 23:04:37 → 23:04:50（Asia/Shanghai，约 13 秒） |
| 7 个阶段 | 需求、产品、UI、前端、后端、测试、运维全部**第 1 次尝试**完成 |
| 门禁检查 | 40 项全部通过（7 + 6 + 6 + 5 + 4 + 5 + 7） |
| 自动化测试 | **46 通过 / 46 总计**，失败 0、错误 0、跳过 0；8.52 秒；由平台在子进程中真实运行 pytest 并解析 JUnit |
| 产物 | 13 个版本化证据产物（需求 2、产品 3、UI 3、QA 4、部署 1） |
| 审计事件 | 51 条（阶段、工具调用、门禁、返工/完成、部署） |
| 真实部署 | uvicorn 监听 `http://127.0.0.1:8765`；健康、首页、OpenAPI、tickets、stats **5/5 冒烟通过** |
| 当时根项目测试 | 25 通过（v2 已扩充，最新结果见第 9 节） |
| 浏览器实机走查 | Playwright + Chrome：控制台与 DeskFlow 的新建、流转、评论、搜索、我的请求、产物预览；控制台 0 错误；375/390px 无横向溢出 |

完整可复核副本在 [`examples/sample-run/`](examples/sample-run/)，包括 13 个产物、源码、`run-summary.json` 与测试报告。

**关于 Demo Provider（如实说明）**：Demo 的“角色决策”是预先编排的工具调用序列，不调用外部大模型、不消耗 Token；但它**没有绕过任何平台组件**：仍走同一个 Agent 工具循环、角色权限、独立门禁、真实 `pytest` 子进程、真实 `uvicorn` 部署与 HTTP 健康冒烟。它用于离线回归与快速体验；任意真实需求或更完整交付请看真实模型运行。

---

## 2. v2.0 新增能力（可操作的产品面）

| 能力 | 使用方式 | 说明 |
| --- | --- | --- |
| 真实模型配置 | `.env` 的 `LLM_API_KEY` / `LLM_MODEL_NAME` / `LLM_BASE_URL` | 兼容旧 `MULTIJ_*`；未显式设置 Provider 时存在 `LLM_*` 自动选 `openai`；`doctor --live` 只读探测 `/models` |
| 上下文治理（DSH 适配） | `LLM_CONTEXT_WINDOW` + `LLM_COMPACTION_*` | token 压力计量（usage 锚点）→ 先做工具结果 head/tail 修剪 → 仍超阈值时用同模型把最旧平衡范围摘要成 `<compacted-summary>` checkpoint；近期尾部逐字保留；原消息归档到 `runtime/context_compactions/`；溢出时再摘要重试。详见 [docs/context-management.md](docs/context-management.md) |
| Token 治理 | `LLM_MAX_OUTPUT_TOKENS` / `LLM_MAX_TOTAL_TOKENS` | 输出上限与截断提示；运行累计硬预算，达限立即失败（不返工、不部署）；预算由网关 `usage` 累计 |
| 取消 | 控制台「取消运行」、`POST /api/runs/{id}/cancel`、`multijagent cancel RUN_ID` | 协作式取消（模型返回/工具执行前检查），停止已有部署，标 `cancelled`；可 `resume` 继续 |
| 恢复说明 | `resume RUN_ID --note "..."` / `POST /api/runs/{id}/resume` `{note}` | 注入从恢复起点到后续待执行阶段的操作者说明；用于 QA 反馈/文件损坏等事故恢复（≤4000 字） |
| 实时事件 | `GET /api/runs/{id}/events/stream` | SSE + 前端 180ms 去抖刷新；1.4s 轮询兜底；断线自动重连；终态 `stream_end` |
| 交付导出 | 控制台「导出交付包」、`multijagent export RUN_ID`、`GET /api/runs/{id}/export` | zip 内含脱敏摘要、全部版本产物、交付工作区；排除 `.env`、DB、日志、缓存等 |
| 访问保护 | `MULTIJ_ACCESS_TOKEN` | 可选；开启后 API 需 Bearer 或 HttpOnly+SameSite=Strict 登录 Cookie；控制台有登录门与退出；健康/就绪探针公开 |
| 恢复归属 | `runs.worker_pid` | 启动时仅中断 owner 已死的运行；CLI 长跑中打开新控制台不会误标 interrupted |
| 领域通用化 | 任意 brief / `contracts.md` | 前端/后端/QA/DevOps 提示词实现“本次契约”，不再硬编码 DeskFlow 业务；仅平台入口契约保持固定 |
| 质量护栏 | `scripts/browser_smoke.py`、测试 | Playwright 可选实机走查；v2 新测试覆盖取消/恢复/导出/鉴权/SSE/预算/压缩事故；`ruff`、`compileall`、前端 `npm run check` + `npm run build` + dist 断言 |

**v2 的真实事故与修复**：长跑中模型曾把第一版压缩占位符写入 `app/main.py`，且反复复用被省略的写入参数。最终实现不再修改 assistant 工具调用参数（避免任何“可复制的假内容”）；成功写入的完整轮次替换为 `system` 摘要，失败轮次保持原文；写入层还会拒绝明显占位符。真实运行在修复后继续完成，相关过程详见 [CHANGELOG](CHANGELOG.md) 与架构文档 13.1。

---

## 3. 快速开始

### 环境要求

- Python 3.11 及以上（本机验证：3.11.9）
- Node.js 20.19+ 或 22+（**构建/开发前端控制台 `frontend/` 必需**；只运行后端 API 时不需要 Node）
- 可选：Docker Desktop（本机 Docker daemon 未启动；`docker compose config -q` 静态检查通过，镜像构建由 CI 覆盖）
- 首次安装依赖需要访问 PyPI；Demo 示例运行本身**完全离线**（无 CDN、无远程字体、无外部服务）

```powershell
Set-Location D:\Project\Multi-JAgent
# 首次：创建虚拟环境并安装（含开发工具）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 三种运行方式

**A. 免费离线 Demo（使用内置 Demo 引擎，约 11–15 秒）**

```powershell
# 当前 .env 是 openai；显式 --provider demo 覆盖为离线 Demo
.\.venv\Scripts\python.exe -m multijagent run --demo --provider demo --port 0
# 或临时设置环境变量（同样会覆盖 .env）
$env:MULTIJ_PROVIDER='demo'; .\.venv\Scripts\python.exe -m multijagent run --demo --port 0; Remove-Item Env:MULTIJ_PROVIDER
```

脚本：`.\scripts\demo.ps1 -Port 0` / `./scripts/demo.sh`（它们会读取当前 `.env`；如果 `.env` 是 openai，则走真实模型，除非显式覆盖 Provider）。成功时末尾打印运行摘要、已部署应用的 URL、端口、pid、冒烟结果与运行目录；应用默认继续在后台运行。

**B. 真实 deepseek-flash（当前 `.env` 的默认）**

```powershell
.\.venv\Scripts\python.exe -m multijagent doctor --live   # 只读验证网关与模型，不发计费 chat
.\.venv\Scripts\python.exe -m multijagent run --demo --port 0
# 或自定义需求（可用 --title 指定标题）：
.\.venv\Scripts\python.exe -m multijagent run --task "为销售团队做一个客户拜访记录与跟进看板：支持录入拜访、跟进状态、按负责人筛选，数据本地保存，界面简洁清晰。" --title "客户拜访跟进看板"
```

> 真实模式会消耗 Token，耗时通常从数分钟到数十分钟，取决于任务规模、模型输出的文档/代码量和返工次数。开始前请设置可接受的 `LLM_MAX_TOTAL_TOKENS`；当前 `.env` 为这次端到端验证临时设了较高预算，建议按你的费用预算调整。Brief、模型读取的产物/工作区和工具结果会发送给你配置的网关；不要放入敏感凭据或未授权数据。

**C. 启动/重启控制台（前后端分离）**

后端只提供 API，页面由独立的前端工程 `frontend/`（Vite）提供；生产形态由 nginx 托管静态资源并反代 `/api`。

```powershell
# 1) 后端 API（默认 127.0.0.1:8787；只出 /api/* 与 /openapi.json，GET / 返回 404 属预期）
# 当前 .env 为真实 openai 配置；控制台将展示真实运行并允许发起真实交付
.\.venv\Scripts\python.exe -m multijagent dashboard --port 8787
# 免费本地体验可用独立 demo 配置（示例，不影响生产 .env）：
$env:MULTIJ_PROVIDER='demo'; .\.venv\Scripts\python.exe -m multijagent dashboard --port 8788; Remove-Item Env:MULTIJ_PROVIDER

# 2) 前端控制台（二选一；Node.js 20.19+/22+）
cd frontend
npm install
npm run dev        # 开发服务器 http://127.0.0.1:5173，/api 与 /openapi.json 代理到 MULTIJ_API_TARGET（默认 http://127.0.0.1:8787）
npm run build; npm run preview -- --port 4173   # 构建并预览产物 http://127.0.0.1:4173（可用 MULTIJ_PREVIEW_API_TARGET 指定预览期代理目标）

# 3) 生产形态（Docker：frontend = nginx，backend = API）→ 打开 http://127.0.0.1:8080
docker compose build; docker compose up -d
```

- 代理相关的环境变量：`MULTIJ_API_TARGET`（dev/预览默认 `http://127.0.0.1:8787`）、`MULTIJ_PREVIEW_API_TARGET`（覆盖 preview 目标）、`MULTIJ_FRONTEND_URL`（`multijagent dashboard --open` 打开的前端地址，默认 `http://127.0.0.1:4173`）。
- 公开端点（无需凭据）：`/api/health`、`/api/ready`、`/api/meta`、`/api/docs`、`/openapi.json`、`/api/auth/status`、`/api/auth/login`；实时事件（SSE）为 `GET /api/runs/{run_id}/events/stream`；登录 Cookie 名为 `multij_access`。
- 详情见 [frontend/README.md](frontend/README.md)、[deploy/README.md](deploy/README.md)、[docs/frontend-backend-separation.md](docs/frontend-backend-separation.md)。

控制台：总览指标与最近的交付、运行账本（状态筛选/搜索）、七阶段运行详情、逐项门禁与尝试次数、产物 Markdown/源码/HTML 沙箱预览、审计事件、角色矩阵、系统配置。运行中通过 **SSE + 轮询**自动刷新；支持**取消、继续/恢复、导出交付包、复制/下载产物**。真实 Provider 下新建弹窗带三个可一键填入的模板（团队 OKR、客户拜访、活动报名）。

若开启 `MULTIJ_ACCESS_TOKEN`，首次打开会显示访问令牌登录门；登录后浏览器写入 HttpOnly Cookie。控制台默认只绑定 `127.0.0.1`；没有令牌时不要暴露公网，开启共享令牌后也仍建议置于 TLS 反向代理后，详见 [docs/security.md](docs/security.md)。

### 查看交付的应用与一键验证

- 已部署应用 URL 见运行详情部署卡片、CLI 摘要、`deployment.json`。
- 冒烟：`.\.venv\Scripts\python.exe runs\<run_id>\workspace\deploy\smoke_test.py --base-url <URL>`
- 停止托管实例：`.\.venv\Scripts\python.exe -m multijagent stop <run_id>`（不删除证据）
- 导出：`.\.venv\Scripts\python.exe -m multijagent export <run_id> -o exports\<run_id>-delivery.zip`
- 自己验证项目：
  ```powershell
  .\scripts\verify.ps1
  # ruff check → compileall → 前端 npm run check + npm run build + dist 断言 → pytest（最新用例数与结果见第 9 节）
  ```
- 可选真实浏览器走查（需要全局/本机 Playwright + Chrome；不修改数据）：
  ```powershell
  pip install -e ".[browser]"
  # --dashboard-url 指向**前端**控制台（默认 http://127.0.0.1:4173，可用 MULTIJ_FRONTEND_URL 覆盖）；后端 8787 只出 API
  python scripts/browser_smoke.py --dashboard-url http://127.0.0.1:4173
  ```

---

## 4. 真实模型接入与配置

### 4.1 配置名与优先级

当前 `.env` 使用用户指定的变量名（Key 已写入且不显示）：

```env
MULTIJ_PROVIDER=openai
LLM_API_KEY=***
LLM_MODEL_NAME=deepseek-flash
LLM_BASE_URL=https://api.deepseek.com
LLM_MAX_OUTPUT_TOKENS=131072
MULTIJ_MAX_TURNS=45
LLM_MAX_TOTAL_TOKENS=15000000
MULTIJ_REQUEST_TIMEOUT=600
# ↑ 这些是本次真实长跑为收敛失败而调高的验证配置（实际消耗约 13.1M tokens）；
#   代码默认值为 output 8192、turns 16、total 2,000,000、timeout 180。
#   请根据你的费用预算/模型能力下调后再运行新任务。
```

- 新代码优先读取 `LLM_API_KEY` / `LLM_MODEL_NAME` / `LLM_BASE_URL`，未设置时回退 `MULTIJ_API_KEY` / `MULTIJ_MODEL` / `MULTIJ_BASE_URL`。
- 未显式设置 `MULTIJ_PROVIDER` 但存在任意 `LLM_*` 时自动选择 `openai`；显式 `MULTIJ_PROVIDER=demo` 始终优先（这也是临时离线体验的方法）。
- `.env` 只在进程启动时加载一次；修改配置后重启控制台/重新发起运行。已有运行的 `provider/model` 记录不被改写。
- Key 只在服务端读取；不出现在 `settings.public_dict()`、API、前端、SQLite runs 或审计日志。

### 4.2 适配范围与实测

真实 Provider 面向任何实现 `/chat/completions` + function calling 的 OpenAI 兼容网关：DeepSeek、OpenAI、OpenRouter、Ollama、vLLM 等。

- **DeepSeek 实测**：`https://api.deepseek.com` + `deepseek-flash`，`/models` 200；普通 chat 与带工具调用均可用；`max_tokens` 8192/16384/32768 被接受；真实端到端见第 1 节。
- 请求参数：`model`、`messages`、`tools`、`tool_choice=auto`、`temperature`、`max_tokens`。
- 响应协议：`choices[0].message` 的 `content`、`reasoning_content`、`tool_calls`；`finish_reason`（`length` 时解析失败会提示缩短/拆分）；`usage`。
- 重试：429/5xx 最多重试 2 次，遵守 `Retry-After`（秒）或指数退避；401/404/400/413/422 有中文诊断（Key/Base URL/模型/上下文或 token 限制）。
- `MULTIJ_MAX_TURNS` 默认 16，当前 `.env` 为 20；`multijagent doctor --live` 只读检查 `/models`。

常见网关（`LLM_BASE_URL` 示例）：

| 网关 | Base URL 示例 | 模型示例 |
| --- | --- | --- |
| DeepSeek（当前） | `https://api.deepseek.com`（也可含 `/v1`） | `deepseek-flash` / `deepseek-chat` 等（以 `/models` 为准） |
| OpenAI | `https://api.openai.com/v1` | 任一支持工具调用的模型 |
| Ollama（本机） | `http://127.0.0.1:11434/v1` | 已拉取的模型 |
| OpenRouter | `https://openrouter.ai/api/v1` | `<provider>/<model>` |
| vLLM / 兼容服务 | 你的 `/v1` 地址 | 已加载模型名 |

### 4.3 配置项（代码默认值；当前 `.env` 覆盖值请直接查看 `.env` 中非密钥项）

| 变量（新名 / 旧别名） | 默认 | 说明 |
| --- | --- | --- |
| `MULTIJ_PROVIDER` | 有 `LLM_*` 自动 `openai`，否则 `demo` | `demo` 或 `openai` |
| `LLM_API_KEY` / `MULTIJ_API_KEY` | 空 | 仅服务端读取；本地免密网关可留空 |
| `LLM_MODEL_NAME` / `MULTIJ_MODEL` | `deepseek-chat`（以代码默认/你的 `.env` 为准） | 真实模型名；当前为 `deepseek-flash` |
| `LLM_BASE_URL` / `MULTIJ_BASE_URL` | DeepSeek 兼容地址 | 可带 `/v1`；若已含 `/chat/completions` 直接使用 |
| `LLM_MAX_OUTPUT_TOKENS` / `MULTIJ_MAX_OUTPUT_TOKENS` | `8192` | 单次响应 `max_tokens`；真实长文件生成建议 32768 或更高并允许拆分模块 |
| `LLM_CONTEXT_WINDOW` / `MULTIJ_CONTEXT_WINDOW` | `524288` | DSH 风格 token 预算的模型上下文窗口 W（默认按 DeepSeek `deepseek-flash`；其他模型/网关须按实际窗口设置） |
| `LLM_COMPACTION_THRESHOLD_RATIO` / `LLM_COMPACTION_HEADROOM_TOKENS` / `LLM_COMPACTION_RETAIN_RATIO` | `0.8` / `65536` / `0.16` | 触发阈值 `min(W×ratio, W−O−headroom)`；逐字保留尾部 `(W−O)×ratio`；O = `LLM_MAX_OUTPUT_TOKENS` |
| `LLM_TOOL_PRUNE_THRESHOLD_CHARS` / `LLM_TOOL_PRUNE_HEAD_CHARS` / `LLM_TOOL_PRUNE_TAIL_CHARS` | `8192` / `4096` / `1024` | 触发压缩后，超阈值的工具结果按头 + 标记 + 尾修剪；原结果进压缩归档 |
| `LLM_COMPACTION_RETRIES` / `LLM_CONTEXT_OVERFLOW_RETRIES` | `1` / `1` | 阈值内摘要额外尝试次数 / 供应商确认上下文溢出后的恢复重试次数 |
| `LLM_HISTORY_CHAR_BUDGET` / `MULTIJ_HISTORY_CHAR_BUDGET` | `120000` | 旧 v2 字符预算，仅为兼容旧函数/旧测试保留；**运行时不再使用** |
| `LLM_MAX_TOTAL_TOKENS` / `MULTIJ_MAX_TOTAL_TOKENS` | `2000000` | 每个运行的硬 Token 预算（累计 input+output）；0 = 不限额；达到后立即失败 |
| `MULTIJ_TEMPERATURE` | `0.2` | 采样温度 |
| `MULTIJ_MAX_TURNS` | `16`（最小 4；当前 `.env` 20） | 每阶段每次尝试最多工具调用轮次 |
| `MULTIJ_MAX_REWORK_CYCLES` | `2` | 每次运行的返工预算（0 = 不返工） |
| `MULTIJ_REQUEST_TIMEOUT` | `180` | Provider 单次 HTTP 超时秒数 |
| `MULTIJ_ACCESS_TOKEN` | 空 | 可选共享访问令牌；开启后 API 需登录 Cookie/Bearer，控制台显示登录门 |
| `MULTIJ_ALLOW_SELF_REGISTER` | `true` | 是否开放 `/api/users/register` 自助注册；`false` 时仅管理员可建号 |
| `MULTIJ_SESSION_TTL_HOURS` | `12` | 账号会话 Cookie（`multij_access`）有效期，单位小时（最小 1） |
| `MULTIJ_LOCKOUT_THRESHOLD` | `5` | 连续登录失败达该次数即锁定账号（最小 2） |
| `MULTIJ_LOCKOUT_MINUTES` | `10` | 账号锁定时长，单位分钟（最小 1） |
| `MULTIJ_COOKIE_SECURE` | `false` | Cookie `Secure` 开关；**仅 HTTPS 部署时设 `true`**，本地 http 保持 `false` |
| `MULTIJ_HOST` / `MULTIJ_PORT` | `127.0.0.1` / `8787` | **API 监听（前端已分离，不再托管页面）** |
| `MULTIJ_DEPLOY_HOST` / `MULTIJ_DEPLOY_PORT` | `127.0.0.1` / `8765` | 托管应用首选监听地址/端口；占用时自动避让/选空闲端口 |
| `MULTIJ_HOME` | 当前目录 | 数据/运行根目录 |
| `MULTIJ_DATA_DIR` / `MULTIJ_RUNS_DIR` | `data` / `runs` | 可分别覆盖 |

配置错误排查：`multijagent doctor`（不联网）或 `doctor --live`（只读 `/models`）；401 检查 Key，404 检查 Base URL/模型；400/413/422 检查上下文/输出限制。完整模板见 [.env.example](.env.example)。**不要提交 `.env`。**

---

## 5. 流水线设计与关键机制

```mermaid
flowchart LR
    B["业务 brief"] --> RQ["RQ 需求分析"]
    RQ --> PM["PM 产品规划"]
    PM --> UX["UX UI 设计"]
    UX --> FE["FE 前端开发"]
    FE --> BE["BE 后端开发"]
    BE --> QA["QA 测试验证"]
    QA --> OP["OP 运维部署"]
    OP --> APP[("可访问的交付应用")]
    QA -. "失败：带缺陷退回" .-> FE
    QA -. "失败：带缺陷退回" .-> BE
    FE -. "门禁失败重试" .-> FE
    BE -. "门禁失败重试" .-> BE
```

| # | 阶段 | 角色 | 必须交付 | 核心职责 |
| --- | --- | --- | --- | --- |
| 1 | 需求分析 | 需求分析师 RQ | `requirements.md`、`requirements.json` | 画像、需求、Given/When/Then 验收标准、NFR、范围、假设、风险 |
| 2 | 产品规划 | 产品经理 PM | `product.md`、`backlog.json`、`contracts.md` | MVP、Epic/故事/点数/优先级、指标、发布标准、实体/API/状态机契约 |
| 3 | UI 设计 | UI 设计师 UX | `design-system.json`、`ui-spec.md`、`wireframe.html` | 令牌、各屏布局/交互/状态、响应式、WCAG AA 清单、线框图 |
| 4 | 前端开发 | 前端工程师 FE | `app/static/{index.html,styles.css,app.js}` | 无依赖 SPA；调用真实 API；加载/空/错误/成功态；表单校验与转义 |
| 5 | 后端开发 | 后端工程师 BE | `app/__init__.py`、`app/main.py`、`requirements.txt`（可在 `app/` 下拆分模块） | FastAPI + SQLite、校验、事务、种子、健康检查、静态托管 |
| 6 | 测试验证 | 测试工程师 QA | `test-plan.md`、`tests/*.py` + 真实测试报告 | 编写 API/UI/验收测试；调用 `run_tests`；失败不改应用，按缺陷路由 |
| 7 | 运维部署 | 运维工程师 OP | Dockerfile、Compose、CI、runbook、smoke、README | 调 `deploy_local` 真实启动并冒烟；留下 `deployment.json` |

**四个关键工程机制**

1. **产物即接口**：角色之间通过版本化产物（每次尝试 `v<n>`，保留历史）+ 结构化 `summary / handoff / defects` 交接；不依赖聊天记忆。
2. **独立门禁**：阶段是否通过由 `gates.py` 检查实际持久化证据——文件、JSON 结构、源码 `ast.parse`、JUnit 统计、部署记录与健康状态——而不是模型说“已完成”。示例通过 40 项检查。后端入口门禁接受直接 `/api/health` 或 `APIRouter(prefix="/api") + @router.get("/health")` 风格（真实运行暴露的误报已修复）。
3. **有界返工**：QA 失败自动从 `test-results.json` 的失败用例名归因到前端/后端（或 QA 在 `defects` 指明）；责任阶段及下游被重置、带反馈重跑；预算耗尽明确失败，不会跳过测试或伪造部署。真实长跑中 UI 设计（JSON 语法）与后端（入口检查/交接）的返工路径被实际触发。
4. **最小权限工具**：没有通用 shell。需求/产品/UI 只能写产物；前端只能写 `app/static/`；后端不能覆盖静态资源；QA 只能写 `tests/` 并调平台 `run_tests`；运维负责部署文件与 `deploy_local`。越界写入被工作区沙箱拒绝。

**当前上下文/预算行为（DSH 适配）**：每次模型调用前用 usage 锚点 + 启发式增量估算单次上下文压力；超过 `min(W×0.8, W−O−headroom)` 后，先在需要时把超大工具结果做 head/tail 修剪；若仍超阈值，用同一模型把最旧的平衡范围摘要成 `<compacted-summary>` checkpoint，近期尾部逐字保留，原消息与摘要 usage 归档。模型无法在摘要请求中拆分单个不可分单元。每次模型返回后仍检查累计 Token，超出 `LLM_MAX_TOTAL_TOKENS` 立即失败、停止部署、不返工。完整说明、配置与边界见 [docs/context-management.md](docs/context-management.md)；取消、恢复说明与 `worker_pid` 归属恢复见 [架构文档 13 节](docs/architecture.md)。

更细的状态机、门禁、工具契约、数据库、扩展指南见 [docs/architecture.md](docs/architecture.md)；密钥/沙箱/提示词注入/访问保护见 [docs/security.md](docs/security.md)。

---

## 6. 控制台与界面

| 页面 | 内容 |
| --- | --- |
| 总览 `#/overview` | 深松绿 Hero + 七阶段路径、运行总数/成功率/产物/Token、最近交付、完成状态摘要、交付护栏、新交付入口、七角色速览 |
| 交付运行 `#/runs` | 状态筛选（全部/进行中/已完成/失败·中断·取消）、标题/编号/模型搜索、流水线条、证据数、入口 |
| 运行详情 `#/runs/<id>` | 七阶段步骤条（点击切换）、当前阶段门禁逐项、证据产物预览/复制/下载、已部署实例卡片、**取消/继续/导出**、运行档案、失败原因、审计账本（可切换显示工具调用/上下文压缩事件） |
| 角色矩阵 `#/agents` | 7 个角色使命、工具权限、交付契约、岗位原则与治理护栏 |
| 系统配置 `#/system` | Provider 与安全配置（Key 永不展示）、输出/历史/Token 预算、访问保护状态、真实 LLM 切换步骤、架构流、平台契约、本地运行时、已知边界 |
| 访问令牌登录 `#/` 门 | 仅在 `MULTIJ_ACCESS_TOKEN` 非空时显示；输入令牌后 HttpOnly Cookie 登录；系统页可退出 |

**产物查看器**：Markdown（标题、表格、列表、引用、代码块，全部先转义）、JSON 美化、HTML 使用 `<iframe sandbox="">` 预览（脚本禁用）并可切源码、CSS/JS/TXT 代码视图；支持复制与下载。

**发起新交付**：Demo Provider 下展示内置示例 brief 与约束，只能运行 DeskFlow 示例（自定义需求明确 400，不偷偷替换）；真实模型（OpenAI 兼容）下展示三个可编辑模板（团队 OKR 看板、客户拜访跟进看板、内部活动报名）并允许填写标题、描述、目标用户、约束。状态变化通过 SSE 实时刷新，轮询兜底。

更多截图：[运行列表](docs/screenshots/dashboard-runs.png)、[运行详情](docs/screenshots/dashboard-run.png)、[角色矩阵](docs/screenshots/dashboard-agents.png)、[系统配置](docs/screenshots/dashboard-system.png)、[产物预览](docs/screenshots/dashboard-artifact.png)、[新建交付](docs/screenshots/dashboard-create.png)、[移动端控制台](docs/screenshots/dashboard-mobile.png)、[DeskFlow 详情抽屉](docs/screenshots/deskflow-drawer.png)、[DeskFlow 移动端](docs/screenshots/deskflow-mobile.png)。

---

## 7. 命令行与 API

### CLI

```text
multijagent --version
multijagent run [--demo | --task "需求描述" [--title "标题"]] [--provider demo|openai] [--port N] [--json] [--verbose]
multijagent dashboard [--host 127.0.0.1] [--port 8787] [--open]
# 后端只提供 API；--open 打开 MULTIJ_FRONTEND_URL（默认 http://127.0.0.1:4173），不会打开 8787 根路径
multijagent status [RUN_ID] [--json] [--limit 20]
multijagent resume RUN_ID [--note "给恢复阶段的操作者说明"] [--json] [--verbose]
multijagent cancel RUN_ID [--json]
multijagent export RUN_ID [-o FILE]
multijagent stop RUN_ID
multijagent agents
multijagent doctor [--live]
```

- `run --demo`：运行内置示例；无参数默认也是示例。**`.env` 当前是 openai，所以不指定 `--provider demo` 就会走真实模型**。
- `run --task "..." --title "..."`：自定义需求；需要 `openai` 真实配置，`demo` 下会明确拒绝。
- `resume`：从最早未完成阶段继续（failed / interrupted / cancelled）；只接受非 active 状态，Provider 必须与创建时一致；可选 `--note`（在恢复起点及后续阶段可见）。completed 或进行中返回明确错误。
- `cancel`：请求取消 queued/running 的运行（不删除记录和证据）；结束后 `cancelled`，可再 `resume`。
- `export`：默认写 `exports/<run_id>-delivery.zip`；`-o` 可指定路径；内容与安全排除规则见架构文档 13.5。
- `stop`：终止该运行托管的本地实例（幂等）；不删除运行与证据。
- `doctor`：检查 Python、目录可写、SQLite 可访问、Provider、端口与 Docker 状态；`--live` 额外 GET `/models`，不发计费 chat；不打印 Key。
- 退出码：`run`/`resume` 完整交付为 0，否则 1；用法/校验/服务错误为 2。`run --json` 只输出完整运行 JSON（含阶段、检查、产物与事件）。

Python 调用：

```python
from multijagent.config import load_settings
from multijagent.service import RunService

service = RunService(load_settings())
run = service.start_run(service.demo_brief(), background=False)  # 或自定义 TaskBrief
print(run["status"], run["id"])
print(service.get_artifact(run["artifacts"][0]["id"])["content"][:200])
```

### 控制台 HTTP API（v2 新增用 ★）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查（匿名可访问） |
| GET | `/api/ready` | DB/provider/version 就绪探针；DB 异常 503（匿名可访问） |
| GET | `/api/auth/status` | 是否开启访问令牌、当前是否已认证（匿名） |
| POST | `/api/auth/login` | `{token}` → HttpOnly Cookie；错误 401；未配置令牌时返回 required=false |
| POST | `/api/auth/logout` | 清除访问令牌 Cookie（开启保护时需已登录） |
| GET | `/api/meta` | 安全的 Provider 配置（含新预算/`auth_required`，Key 永不返回）、demo brief、角色定义、统计 |
| GET | `/api/runs?limit=100` | 运行摘要列表 |
| POST | `/api/runs` | 启动；body `{brief}` 省略时用 demo brief；201；demo 自定义 brief 400 |
| GET | `/api/runs/{id}` | 完整运行（stages/checks、最新产物元数据、events、tokens、cancel_requested） |
| POST | `/api/runs/{id}/resume` ★ | 恢复；可选 body `{note}`（≤4000）；completed/active 409，不存在 404 |
| POST | `/api/runs/{id}/cancel` ★ | 取消 queued/running；不存在 404，非 active 409 |
| GET | `/api/runs/{id}/events/stream?after=N` ★ | SSE 事件流；终态发送 `stream_end`；不存在 404 |
| GET | `/api/runs/{id}/export` ★ | zip 下载；`Content-Disposition: attachment; filename="<id>-delivery.zip"`；404/413 |
| POST | `/api/runs/{id}/stop` | 停止该运行托管实例；无部署 404；幂等 |
| GET | `/api/artifacts/{id}` | 产物元数据 + UTF-8 文本内容（不暴露服务器 path） |
| GET | `/api/docs` | Swagger UI（OpenAPI 在 `/openapi.json`）；开启访问令牌后 `/api/docs` 需要认证 |

开启 `MULTIJ_ACCESS_TOKEN` 后，除 `/api/health`、`/api/ready`、`/api/auth/status`、`/api/auth/login` 外的 `/api/*` 需要 `Authorization: Bearer <token>` 或登录 Cookie；前端 `frontend/` 的静态资源本身公开，登录门由前端渲染；后端 8787 不再托管任何页面。导出与 SSE 使用同一认证（EventSource 自动带同源 Cookie）。见 [security](docs/security.md)。

### 导出包

```powershell
.\.venv\Scripts\python.exe -m multijagent export run-20261229-152613-3bb0d3
# → exports\run-...-delivery.zip
```

zip 包含 `README.txt`、脱敏 `run-summary.json`（去掉 `workspace_path`；artifact 带 `archive_path`）、`artifacts/<stage>/v<n>/...` 全部版本、`workspace/...`。排除 `.env`/`.env.*`（保留 `.env.example`）、`data/`、`*.db`、`*.log`、`*.pyc`、`__pycache__`、`.pytest_cache`、`.ruff_cache`、`.venv`、`node_modules`、`.git`、符号链接；上限 200MB。**导出的 workspace 可能含模型生成的演示口令/种子数据；不要将密钥写入 brief 或工作区。**

---

## 用户与权限模块（User & RBAC）

多用户接入：三角色、三种鉴权方式、会话吊销与审计。实现位于 `src/multijagent/users/`（路由 `routes.py`、数据契约与权限矩阵 `models.py`、口令 `passwords.py`、会话与凭据解析 `session.py`、业务与审计 `service.py`），控制台视图为 `frontend/src/js/users.js`。

### 角色与能力边界

| 角色 | 权限集合 | 能力边界 |
| --- | --- | --- |
| `admin` | 全部：`user.self.read` `user.self.update` `user.self.password` `user.self.apikey` `user.self.session` + `user.manage.read` `user.manage.write` + `run.create` `run.cancel` `analytics.read` | 自我管理 + 用户/权限管理（`/api/admin/users*`） |
| `member` | `user.self.*` + `run.create` `run.cancel` `analytics.read` | 自我管理 + 发起/取消运行、读取分析；**不能**访问 `/api/admin/users*`（403） |
| `viewer` | `user.self.*` + `analytics.read` | 自我管理 + 只读分析；不能创建运行 |

用户状态仅 `active` / `disabled`（`models.USER_STATUSES`）；`disabled` 账号无法登录，其 API Key 同时失效。

### 三种鉴权方式

1. **共享访问令牌**（既有方式，向后兼容）：`MULTIJ_ACCESS_TOKEN` + `Authorization: Bearer <token>`（或既有登录门下发的 Cookie）。
2. **账号会话 Cookie** `multij_access`：`POST /api/users/login` 下发 HttpOnly Cookie，有效期 `MULTIJ_SESSION_TTL_HOURS`（默认 12 小时），可由用户或管理员吊销。
3. **API Key**：新前缀 `mja_`（兼容旧 `mj_` 前缀），通过 `X-API-Key` 头或 `Authorization: Bearer` 携带。

凭据解析顺序：共享令牌 Bearer → `X-API-Key`（`mja_`/`mj_`）→ `multij_access` 会话 Cookie。

### 开放模式（零改造兼容）

`MULTIJ_ACCESS_TOKEN` 为空时进入开放模式：中间件全放行，`GET /api/users/me` 返回 `user: null`，控制台不显示登录门/用户身份。因此旧的单机部署与离线 Demo 不受影响；一旦配置共享令牌或启用账号体系，除 `/api/users/register`、`/api/users/login` 外的 `/api/*` 都需要凭据。自助注册由 `MULTIJ_ALLOW_SELF_REGISTER` 控制（默认 `true`）。

### 安全策略

- **口令哈希**：PBKDF2-HMAC 加盐哈希（`passwords.py`），明文口令不落库、不进日志。
- **登录失败锁定**：连续失败达 `MULTIJ_LOCKOUT_THRESHOLD`（默认 5）次则锁定 `MULTIJ_LOCKOUT_MINUTES`（默认 10）分钟；管理员可用 `POST /api/admin/users/{user_id}/unlock` 提前解锁。
- **会话吊销**：退出登录、管理员重置口令（可选 `force_logout`）、禁用/删除账号均会吊销相关会话；`GET /api/users/me/sessions` 可查看并在前端吊销单个会话。
- **明文 API Key 仅返回一次**：库中只保存哈希与 `api_key_prefix`；新建用户与轮换 Key 的响应是唯一一次看到明文的机会。
- **Cookie 安全开关**：`MULTIJ_COOKIE_SECURE=true` 时 Cookie 仅经 HTTPS 传输，生产 HTTPS 部署必须开启；本地 http 保持 `false`。
- **审计**：登录/改密/建号/改状态/解锁/轮换 Key 等写入 `user_audit_logs`，管理员通过 `GET /api/admin/users/audit` 检索。

### 控制台入口

侧栏「用户权限」（`data-nav="users"`）：用户列表（分页、搜索、按角色/状态筛选）、新建/编辑/禁用/删除用户、重置口令、解锁、轮换 API Key、审计日志，以及个人的会话列表、修改口令与我自己的 API Key。

### 用户模块 API（共 18 条：自助 8 条 + 管理 10 条）

| 方法 | 路径 | 权限要求 | 用途 |
| --- | --- | --- | --- |
| POST | `/api/users/register` | 匿名（需 `MULTIJ_ALLOW_SELF_REGISTER=true`） | 自助注册账号 |
| POST | `/api/users/login` | 匿名 | 账号口令登录，下发 `multij_access` Cookie |
| POST | `/api/users/logout` | 已认证 | 退出并吊销当前会话 |
| GET | `/api/users/me` | 已认证 | 当前用户与权限；开放模式返回 `user: null` |
| POST | `/api/users/me/password` | `user.self.password` | 修改自己的口令 |
| POST | `/api/users/me/api-key/rotate` | `user.self.apikey` | 轮换自己的 API Key（新明文仅返回一次） |
| GET | `/api/users/me/sessions` | `user.self.session` | 列出自己的会话 |
| DELETE | `/api/users/me/sessions/{session_id}` | `user.self.session` | 吊销自己的指定会话 |
| GET | `/api/admin/users` | `user.manage.read` | 用户列表：不带 `paged` 返回数组；`paged=1` 返回分页对象（`page`≥1、`page_size` 1–200、`q`、`role`、`status`、`sort` 默认 `created_at`、`order` 默认 `desc`） |
| POST | `/api/admin/users` | `user.manage.write` | 新建用户，201；响应返回一次性明文 `mj_` 前缀 API Key |
| GET | `/api/admin/users/audit` | `user.manage.read` | 审计日志（`action`、`actor_id`、`result`、`limit` 1–500、`offset`≥0） |
| GET | `/api/admin/users/{user_id}` | `user.manage.read` | 用户详情 |
| PATCH | `/api/admin/users/{user_id}` | `user.manage.write` | 修改用户资料/角色 |
| DELETE | `/api/admin/users/{user_id}` | `user.manage.write` | 删除用户 |
| POST | `/api/admin/users/{user_id}/password` | `user.manage.write` | 重置用户口令（`new_password`，可选 `force_logout`） |
| POST | `/api/admin/users/{user_id}/status` | `user.manage.write` | 启用/禁用用户（`status`：`active` / `disabled`） |
| POST | `/api/admin/users/{user_id}/unlock` | `user.manage.write` | 解除登录锁定 |
| POST | `/api/admin/users/{user_id}/api-key/rotate` | `user.manage.write` | 轮换指定用户的 API Key |

> 缺权限返回 403；管理路由要求 `user.manage.read`（查询）或 `user.manage.write`（变更）。完整字段可在控制台「系统配置」的接口文档或 `/api/docs` 查看。

---

## 8. 项目结构

```text
Multi-JAgent/
├─ src/multijagent/
│  ├─ pipeline.py             # 7 阶段定义、顺序、交付物、工具白名单
│  ├─ models.py               # TaskBrief、AgentResult、Defect、Gate 类型、cancelled 状态
│  ├─ errors.py               # RunCancelled、TokenBudgetExceeded
│  ├─ config.py               # LLM_*/MULTIJ_* env/.env 设置（Key 不进公开输出；预算/压缩配置）
│  ├─ db.py                   # SQLite runs/stages/artifacts/events、幂等迁移、worker_pid、恢复
│  ├─ storage.py              # ArtifactStore + Workspace 路径沙箱/权限 + 占位符写入防御
│  ├─ export.py               # 便携交付 zip 导出（白名单/敏感排除/200MB 上限）
│  ├─ gates.py                # 40 项独立阶段门禁与失败证据
│  ├─ orchestrator.py         # 状态机、门禁、返工路由、恢复说明、取消、Token 预算硬停
│  ├─ service.py              # RunService：后台线程、API 服务层、冲突语义、取消/恢复归属
│  ├─ agents/                 # base 工具循环（上下文剪枝/压缩/取消/预算）、七角色提示词
│  ├─ providers/              # base、OpenAI 兼容（reasoning/max_tokens/Retry-After）、DemoProvider
│  ├─ tools/                  # ToolBox 白名单、JUnit 测试器、本地部署器
│  ├─ web/                    # FastAPI **API 服务**（SSE/认证/ready/导出）；前后端分离后不再托管页面
│  └─ demo_scenario/          # 内置示例 brief、文档产物、源码/测试/部署夹具
├─ frontend/                  # 独立前端控制台（Vite）：index.html、src/、package.json、vite.config.js、scripts/check-syntax.mjs、dist/（构建产物，已忽略）
├─ deploy/                    # nginx 反向代理配置 frontend.conf + 部署说明 README.md
├─ tests/                     # 根项目测试（单元 + 集成 + opt-in 真实网关 smoke）
├─ examples/sample-run/       # 离线 Demo 已跑通快照（源码 + 13 产物 + 摘要）
├─ docs/                      # 架构、安全、产品成熟度、截图
├─ scripts/                   # demo.ps1/.sh、verify.ps1/.sh、browser_smoke.py
├─ Dockerfile / docker-compose.yml / .dockerignore
├─ .github/workflows/ci.yml
├─ pyproject.toml / .env.example / CHANGELOG.md / LICENSE (MIT)
└─ README.md
```

本地运行时（默认不提交；`exports/` 也已加入 `.gitignore`）：

```text
.env                                # 真实密钥，永不提交
data/multijagent.db                 # 控制台与 CLI 共享 SQLite
data/deployments/...                # 本地部署记录/日志/pid（由部署管理器使用）
runs/<run_id>/artifacts/<stage>/vN/ # 版本化产物
runs/<run_id>/workspace/            # 被交付工程（可独立运行）
runs/<run_id>/runtime/              # server.log、SQLite、JUnit XML、deployment.json
exports/<run_id>-delivery.zip       # 可选导出产物（不提交）
```

---

## 9. 测试与验证

### 自动化测试（**前后端分离后实测：135 passed, 1 skipped**）

> 下表为**前后端分离前**的历史统计（42 collected / 41 passed, 1 skipped）。分离后新增 `tests/test_frontend_backend_separation.py`（12 例，覆盖后端纯 API 与前端/nginx 契约）以及上下文统计/归因/turn 序号、提示词分层与 Git 归属等回归，全量复跑为 **135 passed, 1 skipped**，`scripts/verify.ps1` exit 0。

```powershell
.\scripts\verify.ps1
# 等价：ruff check src tests → compileall → 前端 npm run check + npm run build + dist 断言 → pytest -q
```

| 文件 | 数量 | 覆盖 |
| --- | --- | --- |
| `tests/test_core_units.py` | 17 | 阶段契约/最小权限、角色提示词、brief、config（含 LLM_* 优先级）、DB 生命周期/恢复、产物版本、工作区越界、Demo 剧本、OpenAI 协议（工具调用/重试/401/坏 JSON）、CLI 解析 |
| `tests/test_gates_and_web.py` | 6 | 缺省门禁必须失败、frontend 实质、QA 可信报告、devops 不健康必须失败、API 契约完整（`test_api_contract_is_intact`，原“控制台静态自包含/安全”）、内置夹具存在；version 2.0 断言 |
| `tests/test_orchestrator_rework.py` | 2（integration） | QA 模拟 UI 契约回归 → 反馈进入 frontend → 重跑通过并部署；预算为 0 失败且无 deployment |
| `tests/test_service_api_e2e.py` | 1（integration） | 完整 HTTP API demo 运行（46 测试/13 产物/5 冒烟）→ stop → 模拟 DevOps 中断 → API 带 `note` 恢复只重跑 devops → 新实例健康；409/404 等 |
| `tests/test_v2_features.py` | 15 | 导出（zip/排除敏感）、ready/安全头、取消 API、SSE 重放/终止、访问令牌 Cookie/Bearer/退出、协作取消、worker_pid 归属恢复、旧库迁移、Token 预算硬停、写入轮次剪枝/失败保留/整轮丢弃、占位符/复用参数拒绝、APIRouter 风格门禁、OpenAI max_tokens/reasoning/Retry-After、**部署可选业务探针回归** |
| `tests/test_live_gateway.py` | 1（live，默认 skip） | 仅 `MULTIJ_LIVE_TEST=1` 时调用配置的真实网关（finish_stage 工具调用，少量 Token）；默认不联网 |
| `tests/test_frontend_backend_separation.py` | 12（分离后新增） | A–E 五组契约：后端只出 API（`GET /`、`/index.html`、`/static/*` → 404）、OpenAPI 全部 path 以 `/api/` 开头、`web/static` 已移除、前端构建产物/manifest/资源引用一致、`deploy/nginx/frontend.conf` 反代与 SSE 不缓冲配置 |
| **合计（分离前）** | **42 collected** | **41 passed, 1 skipped, 1 warning in 43.99s**（2026-12-30 本机 Python 3.11.9；`scripts/verify.ps1` exit 0；Node/compileall/ruff 全过） |
| **合计（分离后）** | **136 collected** | **135 passed, 1 skipped**（`scripts/verify.ps1` exit 0；ruff/compileall/前端 `npm run check` + `npm run build` 全过；1 个 skip 为 opt-in 真实网关 smoke） |

### 分离前历史验证记录（2026-12-30，Windows / Python 3.11.9 / Node 22）

> ⚠️ 以下均为**前后端分离前**的历史记录：当时 8787 仍同时托管页面、`browser_smoke.py` 曾接受已删除的 `--app-url` 参数、JS 检查仍是 `node --check`。分离后 **8787 只出 API（`GET /` 为 404）**，页面由 `frontend/`（Vite，4173/5173/8080）提供，`browser_smoke.py` 默认指向 `http://127.0.0.1:4173`。

| 验证 | 结果 |
| --- | --- |
| `scripts/verify.ps1` | exit 0（ruff、compileall、node --check ×2、pytest 全过） |
| 根项目 `pytest tests -q` | **41 passed, 1 skipped in 43.99s**；skip 为 opt-in 真实网关 smoke |
| 真实 deepseek-flash 运行 | **completed 7/7**；40/40 门禁；13 产物；781 事件；总 83 分 40 秒；13,085,507 tokens（详见 1.1） |
| 生成工程 `pytest tests -q` | **47 passed / 0 failed / 0 errors / 0 skipped**（约 22 秒） |
| 生成工程 `deploy/smoke_test.py --base-url http://127.0.0.1:8766` | **6/6 PASS**；`GET /api/health` 200、首页 HTML 含 `#app`、OpenAPI 17 paths、静态 CSS/JS、5 个演示账号 |
| 平台本地部署 | `http://127.0.0.1:8766` healthy；必需冒烟 health/homepage/openapi 通过；旧 `tickets_api` 可选探针因鉴权 401 被忽略（不再阻塞任意应用） |
| 真实浏览器实机走查 | `scripts/browser_smoke.py --dashboard-url http://127.0.0.1:8787 --app-url http://127.0.0.1:8765 --shots-dir ...`：**12 checks, 0 problems**；Chrome console 0 错；控制台 390px 溢出 0px、DeskFlow 375px 溢出 0px |
| 真实生成应用浏览器检查 | Playwright + Chrome 登录 `zhang.min / deskflow123` 后截图「我的工单」；登录后无 page error；390/1440px 布局可用；截图 docs/screenshots/real-app-login.png / real-app-tickets.png |
| 导出包 | `multijagent export run-...`：**265.8 KB / 48 条目**；包含脱敏摘要、全部版本产物、workspace；不含 `.env`、DB、runtime、`__pycache__`/缓存；已收录 `examples/real-deepseek-flash-run/` |
| Live 控制台 | `http://127.0.0.1:8787`：v2.0.0 / provider=openai / model=deepseek-flash / 3 条运行（2 completed） |
| Wheel | `pip wheel . --no-deps -w dist` → `multi_jagent-2.0.0-py3-none-any.whl`（250,844 字节 / 62 条目）；含 `export.py`、`errors.py`、控制台静态、Demo 资产；无 `.env`、`.git`、`__pycache__`；`.venv -m multijagent --version` 输出 2.0.0 |
| Docker | `docker compose config` 静态检查通过；本机 Docker daemon 未启动，所以**未在本机构建镜像**（CI 覆盖构建） |

### 真实浏览器实机走查

使用本机 Chrome + Playwright（非 CI 依赖；脚本可选）。v2 在隔离 Demo 控制台（`data/uitest`，不影响真实 DB）验证了：

- 通过新建弹窗发起交付 → 运行中显示取消按钮（SSE 推送）→ 点击取消 → 状态变「已取消」→ 点击「继续运行」→ 恢复至完成并出现部署 URL 与导出链接 → 下载导出 zip（约 113KB，`PK` 头）。
- 产物抽屉打开/关闭、七个角色卡、系统配置页（Token 预算、访问保护）、移动端 390px 无横向溢出。
- 重启后的真实配置控制台（8787）和 DeskFlow 示例（8765）再次实机走查通过（12 checks, 0 problems）；截图已更新到 `docs/screenshots/`（dashboard-overview/run/system/create/mobile、real-run-*、real-app-* 等）。

### 已知边界（请先读）

- 默认本地/回环使用；**可选**共享访问令牌不是多用户 RBAC。未开启令牌时没有登录，不要把控制台、示例或容器直接暴露公网。
- DemoProvider 只支持内置 DeskFlow 场景；任意需求必须用真实 LLM。真实模型输出质量、成本和时延取决于你选择的模型；本次真实 deepseek-flash 消耗与时长见第 1 节，且当前 `.env` 临时放宽了 Token 预算以便完成验证。
- 平台交付契约面向 **Python FastAPI + SQLite + 静态原生前端 + pytest**。其他技术栈需扩展工具/门禁/部署器；DSH 式通用沙箱、插件/MCP/技能/调度/子代理等结构性差距见 [产品成熟度对标](docs/product-maturity.md)。
- 模型生成的代码会被测试/运行（等于执行不可信代码）；当前没有 OS 级沙箱、SAST/SCA/DAST、多租户或完整审批流。生产前请在隔离环境/低权限用户中运行并人工审阅。
- 中断/取消恢复不会持久化尚未消费的返工反馈队列；可用 `resume --note` 给即将恢复阶段补充操作者说明。
- 托管应用是脱离父进程的 uvicorn，机器重启后不会自动拉起；重新运行/恢复会重新部署（端口占用自动避让）。启动新控制台不会中断其他存活 worker（按 PID 归属判断）。
- Docker 镜像本机未构建（daemon 未运行）；`docker compose config` 已验证。SQLite + 进程内线程适合单机，不是 HA 集群；更多加固见 [docs/security.md](docs/security.md)。
- 真实运行中模型曾产出不符合门禁的输出、触发返工与上下文压缩；门禁/压缩/预算降低风险但不能保证任意生成结果绝对正确或安全。

---

## 10. 故障排查

| 现象 | 处理 |
| --- | --- |
| 运行 demo 命令找不到 `multijagent` | 使用 `.\.venv\Scripts\python.exe -m multijagent ...`，或先激活 venv |
| 想在当前 `.env` 下免费跑 Demo | `multijagent run --demo --provider demo` 或临时 `$env:MULTIJ_PROVIDER='demo'`；否则会调用 `.env` 的真实模型 |
| 真实模型 401 / 404 | 401 检查 `LLM_API_KEY`；404 检查 `LLM_BASE_URL` 与模型名；`doctor --live` 只读验证 `/models`；Ollama 本地可免 Key |
| 真实模型卡住/输出截断 | 查 `LLM_MAX_OUTPUT_TOKENS`（当前 32768）与 `MULTIJ_REQUEST_TIMEOUT`；视图输出被截断时提示会要求拆分写入，后端可在 `app/` 下拆分模块；工具参数 JSON 被截断会作为失败写入保留供模型修正 |
| 运行显示 failed/interrupted/cancelled | 控制台「继续运行」或 `multijagent resume <run_id>`；可加 `--note` 给恢复阶段说明；取消运行可再恢复，但不会被标为完成 |
| 达到 Token 预算 | 运行失败并标注 `token_budget`；查看累计 Token，调整 `.env` 的 `LLM_MAX_TOTAL_TOKENS` 或换更小任务后 `resume`（预算不清零；0=不限额） |
| 上下文被压缩/`context_compacted` | 正常行为：先可修剪超大工具结果；仍超 token 阈值则旧范围变 `<compacted-summary>` checkpoint，近期尾部和 `conversation_turns` 保留；需要原文时看 `runs/<id>/runtime/context_compactions/` 归档或让模型 `read_file`/`read_artifact` |
| 8765 被占用 | 平台自动选后续空闲端口或 `--port N` / `--port 0`；实际 URL 见 `deployment.json`、CLI 摘要与运行详情部署卡片 |
| 控制台 401 / 登录门 | 设置了 `MULTIJ_ACCESS_TOKEN`；在登录页输入令牌（或 API 用 Bearer）。忘记令牌用进程环境变量查看/重启配置；不要在群里/日志里贴令牌 |
| 导出失败 413 | workspace 超过 200MB；清理生成缓存/大文件或按需从工作区手动打包；导出本身不提供部分包 |
| 新控制台启动后长跑 CLI 运行变 interrupted | v2 已按 `worker_pid` 跳过存活 owner；若 PID 被系统回收/跨主机共享 SQLite 不支持。确认运行进程仍存活后重启该运行或检查 worker |
| 部署卡片“实例已停止” | 之前 `stop` 或机器重启；重新运行/恢复即可重新部署；停止不删证据 |
| 中文输出在 PowerShell 重定向乱码 | 脚本已设置 `PYTHONUTF8=1`；手动先 `$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'` |
| Docker 命令连不上 daemon | Docker Desktop 未启动；不影响本机 Python 运行；启动后可 `docker compose up -d --build` |
| `pip install -e ".[dev]"` 失败 | 检查 PyPI/网络；依赖仅 fastapi、uvicorn、httpx、pydantic、python-dotenv，开发额外 pytest、pytest-cov、ruff（可选 `browser` 额外 playwright） |
| 离线时界面缺字体/图标 | 系统字体栈与内联 SVG，无外链；不同系统字形略有差异属预期 |

查看某次运行与导出：

```powershell
.\.venv\Scripts\python.exe -m multijagent status
.\.venv\Scripts\python.exe -m multijagent status run-20261229-152613-3bb0d3
.\.venv\Scripts\python.exe -m multijagent export run-20261229-152613-3bb0d3 -o exports\real-run-delivery.zip
```

---

## 11. 文档与许可

- [产品成熟度对标：DeepSeek Harness 0.3.0-rc.5](docs/product-maturity.md)：能力矩阵、真实差距（P0/P1/P2）与重新评估清单
- [架构与工程说明](docs/architecture.md)：状态机、门禁、返工、沙箱、数据库、Provider、恢复、扩展；v2 增补见文末第 13 节
- [安全与可信边界](docs/security.md)：密钥、Prompt injection、生成代码执行风险、访问保护、导出边界、生产化加固
- [CHANGELOG](CHANGELOG.md)：2.0.0 的功能、修复与验证摘要
- [示例运行快照说明](examples/sample-run/README.md)（源码、13 个产物、测试报告）
- [示例工程运行手册](examples/sample-run/workspace/deploy/runbook.md)
- [截图目录](docs/screenshots/) · `.env.example` 配置模板 · `scripts/` 快捷脚本与浏览器 smoke · `.github/workflows/ci.yml`

MIT License。Multi-JAgent 2.0 是一个有真实模型与真实交付证据的垂直多 Agent 交付控制平面；它不是 DeepSeek Harness 的等价替代，通用平台差距已如实列在产品成熟度文档中。

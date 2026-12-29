# Multi-JAgent

**七个专家角色，一条可审计的交付流水线。** 从一句需求出发，依次经过需求分析 → 产品规划 → UI 设计 → 前端开发 → 后端开发 → 测试验证 → 运维部署，最终交付一个**真实运行、真实测试、真实部署**的软件，而不是一组看起来合理的文档。

- 控制台（当前本机会话）：<http://127.0.0.1:8787>
- 示例应用 DeskFlow（当前本机会话）：<http://127.0.0.1:8765>
- 项目位置：`D:\Project\Multi-JAgent`（Python 3.11+；已在本机创建 `.venv` 并跑通）

![Multi-JAgent 交付指挥台](docs/screenshots/dashboard-overview.png)

---

## 1. 已经真实跑通的示例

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
| 真实部署 | uvicorn 监听 `http://127.0.0.1:8765`，pid 15732；健康、首页、OpenAPI、tickets、stats **5/5 冒烟通过** |
| 根项目测试 | **25 通过**（22 单元/静态 + 3 集成；集成测试真实执行完整流水线、真实 pytest、uvicorn 部署、重跑与恢复） |
| 浏览器实机走查 | Playwright + Chrome：控制台与 DeskFlow 的新建、流转、评论、搜索、我的请求、产物预览；控制台 0 错误；375/390px 无横向溢出 |

> 本机当前可直接打开控制台与示例应用（若机器/会话已重启，按下面“快速开始”重新启动即可；重启后本地部署不会自动恢复，但运行记录与产物都在，可在控制台一键恢复）。
> 完整可复核副本在 [`examples/sample-run/`](examples/sample-run/)，包括 13 个产物、源码、`run-summary.json` 与测试报告。

![DeskFlow 总览](docs/screenshots/deskflow-overview.png)

**关于 Demo Provider（如实说明）**：上面的示例使用内置 `demo` 引擎，角色“决策”是预先编排的工具调用序列，不调用外部大模型、不消耗 Token。但它**没有绕过任何平台组件**：仍然走同一个 Agent 工具循环、角色权限、独立门禁、真实 `pytest` 子进程、真实 `uvicorn` 部署与 HTTP 健康冒烟，报告和统计全部来自真实执行。要交付任意自己的需求，请配置真实 OpenAI 兼容 Provider（见第 3 节）；当前环境没有可用第三方 Key，因此真实第三方调用未在本机执行，仅通过 Mock 传输层测试了协议适配。

---

## 2. 快速开始

### 环境要求

- Python 3.11 及以上（本机验证：3.11.9）
- 可选：Node.js 18+（只用于 `node --check` 的 JS 语法检查；运行不依赖前端构建）
- 可选：Docker Desktop（容器化；本机 Docker daemon 未启动，见第 8 节）
- 首次安装依赖需要访问 PyPI；示例运行本身**完全离线**（无 CDN、无远程字体、无外部服务）

### 一条命令跑通示例

在 PowerShell 中：

```powershell
Set-Location D:\Project\Multi-JAgent

# 首次：创建虚拟环境并安装（含开发工具）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 运行内置示例：7 个角色 → 真实测试 → 本地部署
.\.venv\Scripts\python.exe -m multijagent run --demo
```

或者用脚本（会自动创建缺失的 venv 并设置 UTF-8）：

```powershell
.\scripts\demo.ps1                 # 默认首选端口 8765（被占用时自动避让）
.\scripts\demo.ps1 -Port 0         # 自动选择空闲端口
```

macOS / Linux：

```bash
cd /path/to/Multi-JAgent
python3 -m venv .venv
./scripts/demo.sh                  # 或 .venv/bin/python -m multijagent run --demo
```

成功时末尾会打印运行摘要、已部署应用的 URL、端口、pid、冒烟结果与运行目录。示例约需 11–15 秒；结束后应用默认继续在后台运行。

### 启动控制台

```powershell
.\.venv\Scripts\python.exe -m multijagent dashboard --port 8787
# 打开 http://127.0.0.1:8787
```

控制台功能：总览指标与最近的交付、发起新交付（演示预设 / 自定义需求）、运行列表、七阶段运行详情、逐项门禁、产物 Markdown/源码/HTML 沙箱预览、复制下载、审计事件、角色矩阵、系统配置与接入指南。运行中每 1.4 秒自动刷新。

> 控制台只绑定 `127.0.0.1`，没有登录鉴权，不要直接暴露公网。详见 [docs/security.md](docs/security.md)。

### 查看示例应用

- 总览：<http://127.0.0.1:8765>
- API 文档：<http://127.0.0.1:8765/api/docs>
- 冒烟脚本：`.\.venv\Scripts\python.exe runs\<run_id>\workspace\deploy\smoke_test.py --base-url http://127.0.0.1:8765`
- 停止托管的本地实例：`.\.venv\Scripts\python.exe -m multijagent stop <run_id>`

### 一键验证项目自身

```powershell
.\scripts\verify.ps1
# 等价于：ruff check src tests → compileall → node --check ×2 → pytest（25 个用例）
```

演示/示例工程的 46 个测试可在交付后的工作区独立运行：

```powershell
Set-Location runs\run-20261229-150437-88f4d3\workspace
..\..\..\.venv\Scripts\python.exe -m pytest tests -q
```

（也可以进入 [`examples/sample-run/workspace`](examples/sample-run/workspace) 按其 README 单独创建环境运行。）

---

## 3. 接入真实 LLM（任意 OpenAI 兼容网关）

真实 Provider 的默认配置面向 DeepSeek 的 OpenAI 兼容接口，但**不限于 DeepSeek**：DeepSeek、OpenAI、OpenRouter、Ollama、vLLM 等任何实现 `/chat/completions` + function calling 的网关都可用。

```powershell
Copy-Item .env.example .env
# 编辑 .env：
# MULTIJ_PROVIDER=openai
# MULTIJ_BASE_URL=https://api.deepseek.com/v1
# MULTIJ_MODEL=deepseek-chat
# MULTIJ_API_KEY=你的密钥
.\.venv\Scripts\python.exe -m multijagent doctor
.\.venv\Scripts\python.exe -m multijagent run --task "为销售团队做一个客户拜访记录与跟进看板：支持录入拜访、跟进状态、按负责人筛选，数据本地保存，界面简洁清晰。" --title "客户拜访跟进看板"
```

真实运行的流程：

1. 每个角色用同一个工具循环与模型交互（DeepSeek 等需支持 function calling / tool calling）。
2. 模型必须通过 `read_artifact` / `write_artifact` / `write_file` 真实落盘，通过 `run_tests` 让平台执行测试，通过 `deploy_local` 让平台部署，最后用 `finish_stage` 交接。
3. 任何阶段门禁失败可触发有界返工；QA 失败会带着缺陷/失败测试反馈退回前端或后端；预算耗尽则如实失败，可修复后 `resume`。
4. 阶段结束/中断的运行不会丢：控制台显示阶段、尝试次数与证据；失败/中断可点击“恢复运行”。

**提示**：真实模型需要具备可靠的 JSON Schema 工具调用能力；`MULTIJ_MAX_TURNS` 默认 16，可按模型能力调整。真实模式会消耗 Token，Brief 与模型读取的产物内容会发送给你配置的网关；不要放入敏感凭据。门禁只保证证据要求，不代表任意生成的业务代码绝对正确或安全——请人工审阅后再用于生产。

常见网关示例：

| 网关 | `MULTIJ_BASE_URL` | `MULTIJ_MODEL` 示例 | Key |
| --- | --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | 需要 |
| OpenAI | `https://api.openai.com/v1` | 任一支持工具调用的模型 | 需要 |
| Ollama（本机） | `http://127.0.0.1:11434/v1` | 如 `qwen2.5-coder:14b`（以你拉取的模型为准） | 可留空 |
| OpenRouter | `https://openrouter.ai/api/v1` | `<provider>/<model>` | 需要 |
| vLLM / 其他兼容服务 | 你的 `/v1` 地址 | 已加载模型名 | 按网关 |

配置错误或运行失败时：`multijagent doctor` 检查目录/SQLite/Provider 配置；调用错误会展示 HTTP 状态与中文提示（401 检查 Key，404 检查 Base URL/模型）。`.env.example` 中有全部可调项。

---

## 4. 流水线设计

```mermaid
flowchart LR
    B["业务 brief"] --> RQ["RQ 需求分析"]
    RQ --> PM["PM 产品规划"]
    PM --> UX["UX UI 设计"]
    UX --> FE["FE 前端开发"]
    FE --> BE["BE 后端开发"]
    BE --> QA["QA 测试验证"]
    QA --> OP["OP 运维部署"]
    OP --> APP[("可访问的 DeskFlow")]
    QA -. "失败：带缺陷退回" .-> FE
    QA -. "失败：带缺陷退回" .-> BE
    FE -. "门禁失败重试" .-> FE
    BE -. "门禁失败重试" .-> BE
```

| # | 阶段 | 角色 | 必须交付 | 核心职责 |
| --- | --- | --- | --- | --- |
| 1 | 需求分析 | 需求分析师 RQ | `requirements.md`、`requirements.json` | 画像、需求、Given/When/Then 验收标准、NFR、范围、假设、风险 |
| 2 | 产品规划 | 产品经理 PM | `product.md`、`backlog.json`、`contracts.md` | MVP 收敛、Epic/故事/点数/优先级、指标、发布标准、实体/API/状态机契约 |
| 3 | UI 设计 | UI 设计师 UX | `design-system.json`、`ui-spec.md`、`wireframe.html` | 令牌、各屏布局/交互/状态、响应式、WCAG AA 清单、线框图 |
| 4 | 前端开发 | 前端工程师 FE | `app/static/{index.html,styles.css,app.js}` | 无依赖 SPA；调用真实 API；加载/空/错误/成功态；表单校验与转义 |
| 5 | 后端开发 | 后端工程师 BE | `app/__init__.py`、`app/main.py`、`requirements.txt` | FastAPI + SQLite、校验、事务、种子、SLA、健康检查、静态托管 |
| 6 | 测试验证 | 测试工程师 QA | `test-plan.md`、`tests/*.py` + 真实测试报告 | 编写 API/UI/验收测试；调用 `run_tests`；失败不改应用，按缺陷路由 |
| 7 | 运维部署 | 运维工程师 OP | Dockerfile、Compose、CI、runbook、smoke、README | 调 `deploy_local` 真实启动并冒烟；留下 `deployment.json` |

### 四个关键工程机制

1. **产物即接口**：角色之间通过版本化产物（每次尝试 `v<n>`，保留历史）+ 结构化 `summary / handoff / defects` 交接；不依赖聊天记忆。
2. **独立门禁**：阶段是否通过由 `gates.py` 检查实际持久化证据——文件是否存在、JSON 结构、源码能否 `ast.parse`、JUnit 统计、部署记录与健康状态——而不是模型说“已完成”。共 40 项检查通过后，示例才被标记为完成。
3. **有界返工**：QA 失败自动从 `test-results.json` 的失败用例名归因到前端或后端（或 QA 自己在 `finish_stage.defects` 中指明）；责任阶段及其下游被作废、带缺陷反馈重跑；`MULTIJ_MAX_REWORK_CYCLES`（默认 2）耗尽就明确失败，不会跳过测试或伪造部署。
4. **最小权限工具**：没有通用 shell。需求/产品/UI 只能写产物；前端只能写 `app/static/`；后端不能覆盖静态资源；QA 只能写 `tests/` 并调平台 `run_tests`；运维负责部署文件与 `deploy_local`。越界写入被工作区沙箱拒绝。

更细的状态机、返工路由表、SQLite 表结构、工具契约、恢复语义与扩展指南见 **[docs/architecture.md](docs/architecture.md)**；密钥、沙箱、Prompt injection 与剩余风险见 **[docs/security.md](docs/security.md)**。

---

## 5. 示例工程：DeskFlow 内部 IT 服务台

DeskFlow 是示例任务实际生成并部署的工程：面向企业员工与 IT 支持团队的轻量工单服务台。

- **总览**：待处理 / 处理中 / 已解决 / SLA 达标率；优先队列、最近工单、工单构成、值班备忘。
- **工单管理 / 我的请求**：状态分段 + 优先级/分类下拉 + 关键词搜索（服务端防抖/组合筛选）；默认活跃 → 高优 → 最近更新排序；空/加载/错误态。
- **新建工单**：标题/描述/分类/紧急程度/联系人，前后端校验、忙碌态、成功后刷新并打开详情。
- **详情抽屉**：描述与元数据、处理人转交、开始处理 → 标记已解决 → 重新打开、评论列表与新增评论。
- **统计与 SLA**：紧急 4h / 高 8h / 中 24h / 低 48h 自然小时；种子 10 张工单，SLA 75.0%。
- **质量**：46 个测试覆盖 API、UI 契约、验收场景；无外部 CDN/字体/构建链；375px 可用；支持键盘焦点、`aria-modal`、Escape 关闭、减少动效。

![DeskFlow 工单列表](docs/screenshots/deskflow-tickets.png)

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | `{"status":"ok","service":"deskflow","version":"1.0.0",...}` |
| GET | `/api/tickets` | 列表；`status` / `priority` / `category` / `requester` / `q` 组合筛选 |
| POST | `/api/tickets` | 新建；标题 4–80、描述 10–1000、分类/优先级枚举校验等 |
| GET | `/api/tickets/{id}` | 详情（含 comments） |
| PATCH | `/api/tickets/{id}` | 更新 `status` / `priority` / `assignee` 的非空子集；`resolved_at` 按状态机维护 |
| POST | `/api/tickets/{id}/comments` | 新增评论（body 1–500） |
| GET | `/api/stats` | 计数、`resolved_today`、`urgent_open`、`sla_rate`、`by_priority`、`by_category` |

示例工程自身的运行说明见 [`examples/sample-run/workspace/README.md`](examples/sample-run/workspace/README.md)，运维手册见 [`deploy/runbook.md`](examples/sample-run/workspace/deploy/runbook.md)。它包含 Dockerfile、docker-compose、.dockerignore、GitHub Actions CI（测试矩阵 + 镜像构建 + 容器健康冒烟）。

需求与验收、产品 backlog 与契约、设计系统/UI 规范/线框图、测试计划与真实测试报告都可以在 [`examples/sample-run/artifacts/`](examples/sample-run/artifacts/) 直接打开：

- [需求规格说明书](examples/sample-run/artifacts/requirements/v1/requirements.md) · [需求 JSON](examples/sample-run/artifacts/requirements/v1/requirements.json)
- [产品方案](examples/sample-run/artifacts/product/v1/product.md) · [backlog](examples/sample-run/artifacts/product/v1/backlog.json) · [接口契约](examples/sample-run/artifacts/product/v1/contracts.md)
- [UI 规范](examples/sample-run/artifacts/ui_design/v1/ui-spec.md) · [设计令牌](examples/sample-run/artifacts/ui_design/v1/design-system.json) · [线框图](examples/sample-run/artifacts/ui_design/v1/wireframe.html)
- [测试报告](examples/sample-run/artifacts/qa/v1/test-report.md) · [机器可读测试结果](examples/sample-run/artifacts/qa/v1/test-results.json) · [部署记录](examples/sample-run/artifacts/devops/v1/deployment.json)

---

## 6. 控制台与界面

| 页面 | 内容 |
| --- | --- |
| 总览 `#/overview` | 深松绿 Hero + 七阶段路径、运行总数/成功率/产物/Token、最近交付、完成状态摘要、交付护栏、新交付入口、七角色速览 |
| 交付运行 `#/runs` | 状态筛选（全部/进行中/已完成/失败·中断）、标题/编号/模型搜索、流水线条、证据数、入口 |
| 运行详情 `#/runs/<id>` | 七阶段步骤条（点击切换）、当前阶段门禁逐项、证据产物预览/复制/下载、已部署实例卡片、运行档案、失败原因、审计账本（可切换显示工具调用） |
| 角色矩阵 `#/agents` | 7 个角色的使命、工具权限、交付契约、岗位原则与治理护栏 |
| 系统配置 `#/system` | Provider 与安全配置（Key 永不展示）、真实 LLM 切换步骤、架构流、平台契约、本地运行时、已知边界 |

![运行详情](docs/screenshots/dashboard-run.png)

**产物查看器**：Markdown 渲染（标题、表格、列表、引用、代码块，全部先转义）、JSON 美化、HTML 使用 `<iframe sandbox="">` 预览（脚本禁用）并可切换源码、CSS/JS/TXT 代码视图；支持复制与下载。

![产物预览](docs/screenshots/dashboard-artifact.png)

**发起新交付**：Demo Provider 下展示内置示例 brief 与约束，只能运行 DeskFlow 示例（输入自定义需求会得到明确 400 提示，而不是被偷偷替换）；切到 OpenAI 兼容 Provider 后可填写标题、描述、目标用户、约束，由真实模型执行。

更多截图：[运行列表](docs/screenshots/dashboard-runs.png)、[角色矩阵](docs/screenshots/dashboard-agents.png)、[系统配置](docs/screenshots/dashboard-system.png)、[新建交付](docs/screenshots/dashboard-create.png)、[移动端控制台](docs/screenshots/dashboard-mobile.png)、[DeskFlow 详情抽屉](docs/screenshots/deskflow-drawer.png)、[DeskFlow 移动端](docs/screenshots/deskflow-mobile.png)。

---

## 7. 命令行与 API

### CLI

```text
multijagent --version
multijagent run [--demo | --task "需求描述" [--title "标题"]] [--provider demo|openai] [--port N] [--json] [--verbose]
multijagent dashboard [--host 127.0.0.1] [--port 8787] [--open]
multijagent status [RUN_ID] [--json] [--limit 20]
multijagent resume RUN_ID [--json] [--verbose]
multijagent stop RUN_ID
multijagent agents
multijagent doctor
```

- `run --demo`：运行内置示例；无参数默认也是示例（`run` 等价于 `run --demo`）。
- `run --task "..." --title "..."`：自定义需求，需要 `MULTIJ_PROVIDER=openai` 的真实配置；demo 下会明确拒绝。
- `resume`：从最早未完成阶段继续；只接受 failed/interrupted 的运行，且 Provider 必须与创建时一致；completed 或正在进行返回明确错误。
- `stop`：终止该运行托管的本地实例（幂等）；不会删除运行与证据。
- `doctor`：检查 Python、目录可写、SQLite 可访问、Provider 配置、端口占用与 Docker 状态；只探测，不发起收费的模型调用。
- 退出码：`run`/`resume` 完整交付为 0，否则 1；用法/校验/服务错误为 2。`run --json` 只输出完整运行 JSON（含阶段、检查、产物与事件）。

Python 调用：

```python
from multijagent.config import load_settings
from multijagent.service import RunService

service = RunService(load_settings())
run = service.start_run(service.demo_brief(), background=False)  # 同步运行示例
print(run["status"], run["id"])
print(service.get_artifact(run["artifacts"][0]["id"])["content"][:200])
```

### 控制台 HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 控制台健康 |
| GET | `/api/meta` | 安全的 Provider 配置、demo brief、7 角色定义、运行统计（Key 永不返回） |
| GET | `/api/runs?limit=100` | 运行摘要列表 |
| POST | `/api/runs` | 启动；body `{brief}` 省略时用 demo brief；201 返回新建运行；demo 自定义 brief 返回 400 |
| GET | `/api/runs/{id}` | 完整运行（stages/checks、最新 artifacts 元数据、events、tokens） |
| POST | `/api/runs/{id}/resume` | 恢复失败/中断运行；completed 或进行中返回 409；不存在 404 |
| POST | `/api/runs/{id}/stop` | 停止该运行托管的本地实例；无部署 404；幂等 |
| GET | `/api/artifacts/{id}` | 产物元数据 + UTF-8 文本内容（不暴露服务器 path） |
| GET | `/api/docs` | Swagger UI（OpenAPI 在 `/openapi.json`） |

运行 `multijagent dashboard` 后也可访问 `/api/docs` 交互浏览。

### 配置项（`.env` 或环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `MULTIJ_PROVIDER` | `demo` | `demo` 或 `openai` |
| `MULTIJ_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容 `/v1` 地址；若已包含 `/chat/completions` 会直接使用 |
| `MULTIJ_MODEL` | `deepseek-chat` | 真实模型名 |
| `MULTIJ_API_KEY` | 空 | 仅服务端读取；不写数据库/日志/前端。本地免密网关可留空 |
| `MULTIJ_TEMPERATURE` | `0.2` | 采样温度 |
| `MULTIJ_MAX_TURNS` | `16` | 每个阶段每次尝试最多工具调用轮次（最小 4） |
| `MULTIJ_MAX_REWORK_CYCLES` | `2` | 每次运行的返工预算（可为 0） |
| `MULTIJ_REQUEST_TIMEOUT` | `180` | Provider 单次 HTTP 超时秒数 |
| `MULTIJ_HOST` / `MULTIJ_PORT` | `127.0.0.1` / `8787` | 控制台监听 |
| `MULTIJ_DEPLOY_HOST` / `MULTIJ_DEPLOY_PORT` | `127.0.0.1` / `8765` | 示例应用首选监听地址与端口；端口被占用时自动在后续 30 个端口选择，再不行自动分配 |
| `MULTIJ_HOME` | 当前目录 | 数据/运行根目录（`data/`、`runs/` 相对其解析） |
| `MULTIJ_DATA_DIR` / `MULTIJ_RUNS_DIR` | `data` / `runs` | 可单独覆盖 |

`.env` 只在启动时加载一次，修改 Provider 等配置后需要重启控制台；已创建运行的 `provider/model` 记录不会被改写。

---

## 8. 项目结构

```text
Multi-JAgent/
├─ src/multijagent/
│  ├─ pipeline.py             # 7 阶段定义、顺序、交付物、工具白名单
│  ├─ models.py               # TaskBrief、AgentResult、Defect、Gate 类型
│  ├─ config.py               # env/.env 设置（Key 不进公开输出）
│  ├─ db.py                   # SQLite runs/stages/artifacts/events、恢复
│  ├─ storage.py              # ArtifactStore + Workspace 路径沙箱/权限
│  ├─ gates.py                # 40 项独立阶段门禁与失败证据
│  ├─ orchestrator.py         # 状态机、门禁、返工路由、恢复、审计
│  ├─ service.py              # RunService：后台线程、API 服务层、冲突语义
│  ├─ agents/                 # base 工具循环、七角色提示词
│  ├─ providers/              # base、OpenAI 兼容、DemoProvider
│  ├─ tools/                  # ToolBox 白名单、JUnit 测试器、本地部署器
│  ├─ web/                    # FastAPI 控制台 + 无依赖 SPA 静态资源
│  └─ demo_scenario/          # 内置示例的 brief、文档产物、源码/测试/部署夹具
├─ tests/                     # 25 个根项目测试（单元 + 真实集成）
├─ examples/sample-run/       # 已跑通的示例快照（源码 + 13 产物 + 摘要）
├─ docs/                      # 架构、安全、截图
├─ scripts/                   # demo.ps1/.sh、verify.ps1/.sh
├─ Dockerfile / docker-compose.yml / .dockerignore
├─ .github/workflows/ci.yml
├─ pyproject.toml / .env.example / LICENSE (MIT)
└─ README.md
```

本地运行时（默认不提交）：

```text
data/multijagent.db                 # 控制台与 CLI 共享的 SQLite
runs/<run_id>/artifacts/<stage>/vN/ # 版本化产物
runs/<run_id>/workspace/            # 被交付工程（可独立运行）
runs/<run_id>/runtime/              # server.log、deskflow.db、JUnit XML、deployment.json
```

---

## 9. 测试与验证

### 自动化测试（根项目，25 个）

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

| 文件 | 数量 | 覆盖 |
| --- | --- | --- |
| `tests/test_core_units.py` | 16 | 阶段契约/最小权限、角色提示词、brief 校验、config、DB 生命周期/恢复、产物版本、工作区越界与权限、Demo 剧本、OpenAI 协议（工具调用/重试/401/坏 JSON）、CLI 解析 |
| `tests/test_gates_and_web.py` | 6 | 缺省门禁必须失败、frontend 实质内容、QA 必须有可信报告、devops 不健康必须失败、控制台静态自包含与安全、内置夹具存在 |
| `tests/test_orchestrator_rework.py` | 2（集成） | QA 模拟 UI 契约回归 → 反馈确实进入 frontend → frontend/backend/qa 重跑通过并部署；预算为 0 时运行失败且无 deployment |
| `tests/test_service_api_e2e.py` | 1（集成） | 完整 HTTP API 启动 demo → 7 阶段/46 测试/13 产物/5 冒烟 → 停止并确认端口拒绝 → 模拟 DevOps 中断 → API 恢复仅重跑 devops（attempt 2）→ 新实例健康；completed resume 409、自定义 demo brief 400、404 等 |

上述数量在实测中为 `25 passed`（单个第三方 TestClient 弃用警告不阻塞）。集成测试会在 `tmp_path` 下多次真实启动 uvicorn 进程并在 `finally` 中停止，不触碰你的 `data/` 与 `runs/`。

### 本次验证记录（2026-12-29，Windows / Python 3.11.9 / Node 22）

| 验证 | 结果 |
| --- | --- |
| `ruff check src tests` | All checks passed |
| `python -m compileall -q src` | 成功 |
| `node --check` 控制台 JS 与示例 JS | 成功 |
| `pytest -q`（根项目） | **25 passed**（单元 22 + 集成 3） |
| `multijagent run --demo --port 8765` | exit 0；7/7 阶段；13 产物；51 事件；部署 5/5 冒烟 |
| 示例 `pytest tests -q` | **46 passed / 8.52s**；报告与 JUnit 在 `examples/sample-run/artifacts/qa/v1/` |
| 示例 `deploy/smoke_test.py` | 5 项 PASS（health/ui/tickets/stats/openapi） |
| Playwright + Chrome 实机走查 | 控制台与 DeskFlow 主要路径通过；新建/流转/评论/搜索/我的请求；0 console error；控制台 390px 溢出 0px，DeskFlow 375px 溢出 0px |
| wheel 打包检查 | 60 个文件；`web/static`、全部 demo artifacts、`.dockerignore`、`.github/workflows/ci.yml` 均包含；无 `__pycache__` |
| `docker compose config -q`（根与示例） | 均 exit 0（语法/插值有效） |
| `docker build` | **未在本机执行**：Docker daemon 当时未运行；两项目的 Dockerfile 与 CI 均包含镜像构建与容器健康验证步骤，本地 Python 运行/部署路径已实测 |

### 浏览器走查说明

Playwright 走查使用本机 Chrome（非 CI 依赖），脚本只用于验证，不随包分发。截图均为真实渲染：

- 控制台：总览 → 运行列表 → 运行详情 → 选择 QA 阶段 → 预览测试报告 Markdown → 角色矩阵 → 系统配置 → 新建弹窗；检查 `pageerror`/console error 与移动端横向溢出。
- 已部署 DeskFlow：总览 → 列表 → 新建（真实提交 `TK-1043`）→ 开始处理 → 标记已解决 → 评论 → 关闭 → 我的请求 → 搜索 VPN；验证返回结果与截图；该次走查在独立测试数据库完成，不写入示例的种子库（运行中的示例数据库之后可能包含通过界面新增的工单）。

### 已知边界（请先读）

- 这是本地/受控环境的多 Agent 交付系统，不是有认证的多租户平台；控制台与示例没有登录，默认回环监听，Docker 发布到宿主时仍无鉴权，不能直接暴露公网。
- DemoProvider 只支持内置 DeskFlow 场景；其他需求必须用真实 LLM。真实第三方模型调用未在本机（无 Key）验证，只通过 MockTransport 测试了协议；模型输出质量/成本/时延取决于你选择的模型。
- 平台交付契约面向 **Python FastAPI + SQLite + 静态原生前端 + pytest** 工程。若真实模型生成完全不同的技术栈，`deploy_local`、平台门禁与测试契约可能不适用；要支持其他栈需扩展工具/门禁/部署器。
- 真实 LLM 生成的工程会被测试/运行（等于执行模型生成的代码）；应在隔离环境/低权限用户中运行，并人工审阅。
- 内置示例约 11–15 秒是 Demo 剧本的重放耗时，不代表真实模型端到端耗时；真实模式通常需要数分钟并消耗 Token。
- 中断恢复不会持久化尚未消费的返工反馈队列；若进程在返工轮次中被杀，恢复相当于无反馈重试该阶段，可再次失败/返工。
- 部署的本地实例是脱离父进程的 uvicorn，机器重启后不会自动拉起；重新运行/恢复会重新部署（若端口仍被旧实例占用会自动避让）。
- Docker 镜像本机未构建（daemon 未运行）；`docker compose config` 已验证。
- SQLite 适合单机；生产化请按 [docs/security.md](docs/security.md) 的加固路线。

---

## 10. 故障排查

| 现象 | 处理 |
| --- | --- |
| 运行 demo 命令找不到 `multijagent` | 使用 `.\.venv\Scripts\python.exe -m multijagent ...`，或先激活 venv（`.\.venv\Scripts\Activate.ps1`） |
| `demo` 下 `--task` 报错“仅支持内置示例” | 预期行为。复制 `.env.example` 为 `.env`，设置 `MULTIJ_PROVIDER=openai` 与对应网关信息并重启 |
| 真实模型 401 / 404 | 401 检查 `MULTIJ_API_KEY`；404 检查 Base URL 是否包含正确版本（如 `/v1`）与模型名是否可用；Ollama 等本地网关可不填 Key |
| 运行详情显示 `interrupted` 或 failed | 修复环境/配置后在控制台点“恢复运行”或 `multijagent resume <run_id>`；已完成阶段会被跳过。返工预算耗尽的失败可再次 resume 重新获得预算 |
| 8765 被占用 | 平台会自动选后续空闲端口，实际 URL 写在 `deployment.json`、CLI 摘要与控制台部署卡片；也可 `--port N` 或 `--port 0` |
| 控制台启动提示端口占用 | `multijagent dashboard --port 8788`；或关闭已有实例（`multijagent doctor` 可看占用） |
| 部署卡片“实例已停止” | 之前执行过 `stop` 或机器休眠/重启；重新运行或恢复该运行即可重新部署 |
| 中文输出在 PowerShell 重定向时乱码 | 脚本已设置 `PYTHONUTF8=1`；手动命令可先执行 `$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'` 或 `chcp 65001` |
| Docker 命令连不上 daemon | 本机 Docker Desktop 未启动；不影响本地 Python 运行。启动 Docker Desktop 后可 `docker compose up -d --build`（根或示例工作区） |
| `pip install -e ".[dev]"` 失败 | 检查网络/PyPI；本项目依赖仅 fastapi、uvicorn[standard]、httpx、pydantic、python-dotenv，开发额外 pytest、pytest-cov、ruff |
| 离线时界面缺字体/图标 | 设计即使用系统字体栈与内联 SVG，无外链；不同系统字形略有差异属预期 |

查看某次运行：

```powershell
.\.venv\Scripts\python.exe -m multijagent status
.\.venv\Scripts\python.exe -m multijagent status run-20261229-150437-88f4d3
```

---

## 11. 文档与许可

- [架构与工程说明](docs/architecture.md)：状态机、门禁、返工、沙箱、数据库、Provider、恢复、扩展指南
- [安全与可信边界](docs/security.md)：密钥、Prompt injection、生成代码执行风险、生产化加固
- [示例运行快照说明](examples/sample-run/README.md)（源码、13 个产物、测试报告）
- [示例工程运行手册](examples/sample-run/workspace/deploy/runbook.md)
- [截图目录](docs/screenshots/)
- `.env.example` 配置模板 · `scripts/` 快捷脚本 · `.github/workflows/ci.yml` CI

MIT License。欢迎把它当作多 Agent 工程化交付的起点，而不是终点。

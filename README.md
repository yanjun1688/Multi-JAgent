<div align="center">

# Multi-JAgent

**透明、可控、可回滚的本地多智能体 AI 工程团队与可视化控制台**

[![Version](https://img.shields.io/badge/version-2.0.0-111827?style=flat-square)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Node](https://img.shields.io/badge/Node.js-20+-339933?style=flat-square&logo=node.js&logoColor=white)](frontend/package.json)
[![License](https://img.shields.io/badge/License-MIT-10B981?style=flat-square)](LICENSE)

[核心能力](#-核心能力) · [3 分钟上手](#-3-分钟快速上手) · [界面预览](#-界面预览) · [技术附录](#-技术附录按需展开) · [深入文档](#-深入文档)

<br />

<img src="docs/screenshots/dashboard-current.png" alt="Multi-JAgent 可视化控制台与执行轨迹" width="920" />

</div>

---

## 💡 为什么需要 Multi-JAgent？

市面上的 Agent 工具往往像一个“黑盒”：你把任务丢进去，不知道它派了谁、上下文有没有膨胀、缓存为什么突然失效、改坏了文件怎么回滚、甚至不知道它声称的“已完成”是不是幻觉。

**Multi-JAgent 为工程团队而生**，把多智能体协作变成像现代 IDE 一样**看得见、管得住、测得准、可审计**的工作流：

| 常见痛点 | Multi-JAgent 的解法 |
|---|---|
| **黑盒消耗，费用失控** | 每步 LLM 调用实时记录上下文压力、缓存命中率、四色 Token 构成与人民币费用，提供 **Context X-Ray** 缓存归因透视。 |
| **长任务越跑越慢 / 忘掉前面目标** | 采用 **DSH 官方级上下文引擎**：追加式 Event Log + In-History 前缀缓存复用 + 超大输出自动溢出到 **Spill Store**。 |
| **后台空转轮询、失败只能重来** | **事件驱动 Actor 邮箱 + Turn Yield 休眠唤醒**，后台任务完成后 `<task-notification>` 自动推送；失败子代理保留历史原地续跑。 |
| **AI 幻觉虚报、误删本地文件** | **反虚报三道硬门禁**（任务账本 / 实测验证 / 产物核验）+ **Agent Harness 安全熔断** + 每次写改删自动 Diff 快照一键回滚。 |

---

## 🚀 核心能力

### 1. 动态 AI 工程团队（事件驱动协作）
- **专精角色模板开箱即用**：内置 `explorer`（只读探索）、`architect`（方案架构）、`coder`（编码实现）、`reviewer`（代码评审）、`devops`（测试部署）、`analyst`、`writer`、`general`，也支持运行时通过 `define_subagent` 动态创建专精角色。
- **真正并行的事件驱动调度**：主 Agent 可一次派发多个子代理（支持独立 Git Worktree 隔离后自动合并），无轮询等待；主 Agent 挂起让出轮次（Turn Yield）后，后台子代理完成或用户实时纠偏（Steering）立即唤醒。
- **断点与失败原地续跑**：子代理遇到瞬时故障或步数耗尽时，保留上下文与已改文件，直接通过 `send_subagent_message(..., extra_turns=...)` 从断点恢复，拒绝重复冷启动烧 Token。

### 2. DSH 官方级上下文管理与 Spill Store
- **追加式 Event Log 为单一事实来源**：所有对话消息、压缩边界（`compaction/start` / `summary` / `end`）与 `surfaceOp: replace` 均以不可变 JSONL 追加落盘，原始记忆永不丢失。
- **In-History 缓存友好压缩**：达到阈值时复用热前缀与相同工具 Schema 发起摘要，不破坏服务端 KV-Cache。
- **Spill Store 自动溢出落盘**：遇到超大工具返回或超长日志时自动裁剪为紧凑预览并落盘，Agent 可用 `read_spilled_output` 按偏移量精准分段读取关键片段。

### 3. 全景透明的 Web 控制台与交互式 CLI
- **执行轨迹与 Context X-Ray**：双轨/融合图表直观展示每次调用的 Context 占用、缓存断层（Cache Break）与成本归因。
- **工程化工作区治理**：独立拆分**用量账单**（按部门/模型统计与人民币计费）、**工程回归评测**（一键收集历史失败任务重跑对比）、**记忆管理**（全局 vs 项目目录隔离）、**项目规则**（直接编辑 `AGENTS.md`）与 **MCP 扩展**（端点配置、鉴权与一键真实连通性探测）。
- **双端一致体验**：既可在现代化 Web 控制台操作，也可在终端直接使用 `multijagent chat` 交互式会话或 `multijagent run` 自动化交付。

### 4. 纵深安全护栏与可控交付
- **三态权限边界**：`read_only`（只读零写入）、`workspace_write`（工作区内按子代理 `write_scope` 隔离）、`full_access`（本地全权限），配合 Plan 模式先出方案、用户审批后再动手。
- **Agent Harness 安全拦截**：拦截高危破坏性命令、管道执行脚本、敏感路径与越权外发，连续违规自动熔断；关键命令支持人工审批放行。
- **一键 Diff 回滚与归档导出**：每次文件修改自动生成 Snapshot 与 Unified Diff，支持单步回滚与整次运行 `.zip` 证据包导出。

---

## ⚡ 3 分钟快速上手

### 环境要求
- **Python 3.11+**
- **Node.js 20+**（仅运行/构建 Web 控制台时需要）

### 第一步：安装与配置

```powershell
git clone https://github.com/yanjun1688/Multi-JAgent.git
cd Multi-JAgent

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env   # 填入你的 LLM_BASE_URL / LLM_MODEL_NAME / LLM_API_KEY
```

### 第二步：启动控制台（推荐）

打开两个终端分别启动后端服务与前端控制台：

```powershell
# 终端 1：启动后端控制面 API（默认端口 8787）
.\.venv\Scripts\python.exe -m multijagent dashboard --port 8787
```

```powershell
# 终端 2：启动前端控制台（默认访问 http://127.0.0.1:5173）
cd frontend
npm ci
npm run dev
```

打开浏览器访问 **`http://127.0.0.1:5173`**，即可直接新建对话、切换工作区目录并实时观察 AI 团队协作。

### 第三步：命令行直接使用（可选）

```powershell
# 交互式终端对话
.\.venv\Scripts\python.exe -m multijagent chat

# 一键下达工程任务
.\.venv\Scripts\python.exe -m multijagent run --task "为项目新增用户审计日志模块并补充 pytest 单元测试"

# 离线体验 Demo 模式（不消耗真实模型 Token）
.\.venv\Scripts\python.exe -m multijagent run --demo --provider demo --port 0

# 续跑 / 恢复 / 导出证据包
.\.venv\Scripts\python.exe -m multijagent followup <run_id> "补充边界测试"
.\.venv\Scripts\python.exe -m multijagent resume <run_id> --note "修复评审意见"
.\.venv\Scripts\python.exe -m multijagent export <run_id> -o exports\<run_id>.zip
```

---

## 🖼 界面预览

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/dashboard-current.png" alt="对话工作台与执行轨迹" />
      <br /><sub><b>对话工作台与执行轨迹</b> · 实时流式输出与双轨缓存图表</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/dashboard-agents.png" alt="角色模板与协同成员" />
      <br /><sub><b>AI 团队角色模板</b> · 按职责与写权限隔离的多代理协作</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/dashboard-artifact.png" alt="代码 Diff 与证据产物" />
      <br /><sub><b>Diff 快照与产物预览</b> · 每次修改自动留痕并支持一键回滚</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/dashboard-mobile.png" alt="移动端响应式适配" />
      <br /><sub><b>响应式设计</b> · 桌面与移动端（390px）均无横向溢出</sub>
    </td>
  </tr>
</table>

---

## 🔧 技术附录（按需展开）

<details>
<summary><b>关键环境变量速查（完整配置见 .env.example）</b></summary>

| 变量 | 说明 | 默认值 |
|---|---|---|
| `LLM_BASE_URL` / `LLM_MODEL_NAME` / `LLM_API_KEY` | OpenAI 兼容网关配置 | — |
| `MULTIJ_PROVIDER` | `openai` 或 `demo` | 自动检测 |
| `LLM_CONTEXT_WINDOW` | 模型上下文窗口大小（token） | `524288` |
| `LLM_COMPACTION_THRESHOLD_RATIO` | 触发上下文压缩的比例阈值 | `0.8` |
| `MULTIJ_MAX_SUBAGENT_DEPTH` | 子代理嵌套深度（`1` = 两层团队） | `1` |
| `MULTIJ_ALLOW_SHELL` | 非完全权限下是否允许 `run_command` | `false` |
| `MULTIJ_ACCESS_TOKEN` | 可选控制台共享访问令牌 | 关闭 |
| `MULTIJ_HOST` / `MULTIJ_PORT` | 后端 API 监听地址与端口 | `127.0.0.1:8787` |

</details>

<details>
<summary><b>模块化工程结构</b></summary>

```text
frontend/                          独立 Vite 前端控制台（原生 JS/CSS）
  src/main.js                      模块入口
  src/js/app_*.js                  核心状态、渲染、流式同步与交互动作
  src/js/inspector*.js             执行轨迹、上下文压力指标与双轨 SVG 图表
  src/js/views_*.js                用量账单、回归评测、记忆、规则、MCP 与设置页
  src/js/users*.js                 多用户与权限管理视图
  src/styles/*.css                 分域样式与设计令牌

src/multijagent/                   Python 后端核心
  cli/                             CLI 入口与交互式 REPL（multijagent chat）
  web/                             纯 JSON/SSE FastAPI 控制面（schemas / routes_* / app）
  service/                         RunService 生命周期、工作区与流式中心
  db/                              SQLite 持久化分层（runs / tasks / memory / events / usage）
  storage/                         沙盒工作区边界、.gitignore 过滤、代码检索与产物存储
  policy/                          三态命令策略词法解析与评估引擎
  users/                           多用户认证、RBAC 权限与审计
  subagents/
    runtime/                       事件驱动 Actor 邮箱、Turn Yield、并发子代理池与执行循环
    context_event_log.py           DSH 追加式上下文事件日志与 surfaceOp 重放
    spill_store.py                 超大工具输出溢出落盘与分段读取
    context_mgmt.py                Token 锚点计量与 In-History 摘要压缩
    harness.py / profiles.py       安全宪法护栏与动态角色提示词分层
```

</details>

<details>
<summary><b>本地全量校验与 Docker 部署</b></summary>

```powershell
# 一键全量校验（ruff、compileall、前端语法/构建/预算校验、pytest）
.\scripts\verify.ps1

# 真实 Chrome Playwright UI 冒烟测试（35 项核心交互与无溢出检查）
.\.venv\Scripts\python.exe -m pip install -e ".[browser]"
.\.venv\Scripts\python.exe scripts\browser_smoke.py --channel chrome --dashboard-url http://127.0.0.1:5173
```

生产环境支持 Docker Compose（`Dockerfile` + `deploy/nginx/frontend.conf`），通过同源 `/api/*` 反向代理同时托管静态前端与 FastAPI 控制面。

</details>

---

## 📚 深入文档

- [上下文管理与压缩实测](docs/context-management.md)
- [提示词分层与 Agent 评测调研](docs/prompt-and-eval-research.md)
- [前后端分离架构说明](docs/frontend-backend-separation.md)
- [安全边界与 Harness 设计](docs/security.md)
- [产品演进路线（Backlog）](docs/product-backlog.md)
- [更新日志](CHANGELOG.md)

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。

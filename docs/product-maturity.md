# 产品成熟度对标：DeepSeek Harness 0.3.0-rc.5

> 日期：2026-12-29 · 对标对象：本机运行的 DeepSeek Harness（DSH）`0.3.0-rc.5` · 被评估产品：Multi-JAgent `2.0.0`

## 1. 结论先行

**Multi-JAgent 2.0.0 已经成为一款可交付的、面向“需求 → 本地可运行软件”的垂直多 Agent 交付产品；但它不是通用 Agent Harness，不能诚实地宣称在全部能力上达到 DeepSeek Harness 的同等水平。**

- 在**垂直交付闭环**上，本产品具备通用 Harness 不一定直接提供的深度：固定的七角色职责与最小权限、40 项独立门禁、真实 pytest/JUnit、真实本地部署与冒烟、缺陷驱动的有界返工、可恢复的阶段状态、决策/工具审计、交付包导出。
- 在**模型接入、上下文与成本治理、实时控制、持久化与恢复、可选访问保护、验证与打包**等产品核心维度，v2.0 已从“演示工程”提升到“可交付产品”水平，并完成了一次真实的 `deepseek-flash` 端到端交付验证（证据见 README 第 1 节与 CHANGELOG）。
- 在**通用 Agent 平台**维度，DSH 的插件系统、MCP 客户端、技能、计划/目标、日程、子代理/工作流/团队、桌面与 Web 客户端、多预设、完整 shell/文件/搜索/网页工具与系统级沙箱，是 Multi-JAgent 当前没有对等实现的；这不是几个补丁能补齐的差距。任何“已达到 DSH 水平”的整体宣称都需要先补齐第 4 节的 P0/P1 差距并逐项验证。

因此本文用“能力矩阵 + 实测证据 + 剩余差距”的方式给出可复核的成熟度结论，而不是用营销语言代替事实。

### 1.1 对标依据

- DSH 运行版本：通过 `cordis_inspect` 查询 Host `Runtime.getVersion` 得到 `0.3.0-rc.5`。
- DSH 能力清单来源：本机安装的 `@deepseek-ai/dsh` CLI 清单 `D:\DeepSeek\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh\package.json`（版本 `0.3.0-rc.5`）及其依赖包名称，例如 `dsh-plugin-manager`、`dsh-mcp-client`、`dsh-skill`、`dsh-schedule`、`dsh-tool-pwsh`、`dsh-tool-subagent`、`dsh-tool-workflow`、`dsh-web-app`、`dsh-session-persistence-sqlite`、`dsh-compaction-*`、`dsh-token-meter`、`dsh-official-bundles` 等。这是对“已安装产品面”的清单级取证，不是对 DSH 每个插件做黑盒功能验收。
- 没有修改 DSH 安装、profile、预设或插件；仅只读查看运行时版本与安装清单。
- Multi-JAgent 的验证方式是代码测试 + 真实模型运行 + 真实浏览器走查，详见 README 与 CHANGELOG。

## 2. 能力矩阵

图例：**● 可对标**（在所述产品定位下有对等或更深的可交付实现）；**◐ 部分具备**（核心能力存在，但范围/深度明显较小）；**○ 未具备**（结构性差距）。

| # | 能力域 | DeepSeek Harness 0.3.0-rc.5（通用 Harness） | Multi-JAgent 2.0.0（垂直交付产品） | 判断 |
| --- | --- | --- | --- | --- |
| 1 | 真实模型与工具调用循环 | 多 Provider、DeepSeek 原生支持、工具、子代理等 | OpenAI 兼容 `/chat/completions` + function calling；`deepseek-flash` 真实对话与工具调用已实测；max_tokens、temperature、reasoning_content、finish_reason、Retry-After 处理、重试与错误诊断 | ●（单一协议） |
| 2 | 多角色协作 | 子代理、团队、工作流、Agent 预设等通用能力 | 固定 7 角色流水线；角色最小权限；结构化产物/交接；QA 缺陷路由与有界返工；阶段尝试与 evidence | ●（垂直场景；通用性远低） |
| 3 | 持久化与恢复 | SQLite/JSONL 会话、checkpoint、自动恢复、目标等 | SQLite runs/stages/artifacts/events；每次尝试版本化产物；失败/中断/取消后从最早未完成阶段恢复；按 worker PID 判定归属，避免多进程互相误伤 | ●（运行恢复）/ ◐（无会话分支/目标） |
| 4 | 上下文与成本治理 | compaction 包、token meter、长会话机制 | 写文件内容不回灌历史；字符预算压缩旧轮次（`context_compacted` 审计）；`max_output_tokens`、每运行硬 Token 预算；真实运行中已观测到压缩生效 | ◐（有效但为字符预算，不是精确 token 策略） |
| 5 | 实时性与运行控制 | Web/Desktop 客户端、会话交互、计划/目标等 | SSE `/events/stream` + 轮询降级；取消、停止部署、恢复、再运行；阶段/工具/门禁事件实时刷新 | ●（运行控制）/ ◐（无交互式中途指令/暂停） |
| 6 | 工具生态 | shell/pwsh、文件与搜索、str replace、web、schedule、skills、MCP、CUA、office 等 | 8 个专用工具：产物/文件读写、列表、pytest、本地部署、交接；无通用 shell、无文件搜索/局部编辑、无 web/MCP | ○ |
| 7 | 扩展与插件 | 插件管理器、官方 bundle、预设、组合补丁、MCP、技能 | Provider 可用环境变量切换任意兼容网关；角色/门禁/工具通过源码扩展（有扩展指南）；没有安装式插件/技能市场/热加载 | ○（重大差距） |
| 8 | 安全与治理 | 凭据、沙箱、策略、审批、工具面控制 | API Key 仅环境变量且不回显/落盘/进日志；工作区路径沙箱 + 角色写入白名单；无通用 shell；证据门禁；可选 `MULTIJ_ACCESS_TOKEN`（HttpOnly+SameSite=Strict Cookie 或 Bearer）、安全响应头；HTML 产物 sandbox iframe | ◐（本地产品级；无 OS 级沙箱、RBAC、审批） |
| 9 | 用户体验 | 完整的通用 Agent 桌面/Web 体验、会话与工作区管理 | 定制化交付控制台：总览、运行账本、七阶段详情、门禁逐项、Markdown/HTML 产物查看、SSE、取消/恢复/导出、模板、认证门、响应式 375/390px、系统页；浏览器实机走查 | ●（垂直任务 UI）/ ○（通用 Agent UI） |
| 10 | 可验证质量 | 大型产品自身的工程质量（本次未审计其测试/覆盖率） | 根项目自动化测试（单元 + 真实集成，含真实 pytest/uvicorn/取消/导出/鉴权/SSE/重试路由）；内置示例 46 个真实测试；ruff、compileall、Node check、wheel 内容检查、Compose 配置检查、浏览器实机走查 | ●（本产品可复核证据充分） |
| 11 | 分发与运维 | npm 安装、Desktop、插件生态；版本 0.3.0-rc.5 | PEP 517 wheel、pip `-e`、Dockerfile/Compose、GitHub Actions（3.11–3.13 + wheel 打包任务）、PowerShell/Bash 脚本、runbook、smoke、doctor | ◐（无桌面应用/签名安装器；本机 Docker daemon 未启动） |
| 12 | 数据可携带 | 会话数据/导出（通用） | `multijagent export` / `/api/runs/{id}/export`：zip 含运行摘要、所有产物版本与工作区；排除 `.env`、DB、日志、缓存 | ●（垂直运行级导出） |
| 13 | 调度与长期自治 | `dsh-schedule`、目标驱动循环、长期任务、定时/重复执行 | 单次运行内的目标式交付状态机与有界返工；没有跨运行调度、定时任务、后台常驻 worker | ○ |
| 14 | 模型/凭据管理 | 多 Provider、凭据存储/登录、插件配置 | `.env`/环境变量 + OpenAI 兼容网关；不持久化 Key；无凭据管理器/多账号轮换 | ◐ |
| 15 | 部署目标验证 | 通用工具可在用户环境中执行 | 固定交付契约：Python/FastAPI/SQLite/原生静态前端/pytest/uvicorn；真实部署与健康/首页/OpenAPI/tickets/stats 冒烟；已实测 | ●（契约内）/ ○（其他技术栈） |

## 3. v2.0 本轮实际完成的升级

来自真实模型试跑和与 DSH 的差距盘点，按“对可交付性影响最大”排序：

1. **真实模型接入**：`LLM_API_KEY` / `LLM_MODEL_NAME` / `LLM_BASE_URL`；`.env` 已配置 `deepseek-flash`（Key 只存在被忽略的 `.env`，不提交、不返回、不落日志）。`doctor --live` 只读验证网关与模型列表。
2. **修复真实运行暴露的上下文膨胀**：试跑发现写文件参数被完整回灌历史，一个阶段内输入 Token 从 4.8k 膨胀到 51k+；v2 在模型历史中省略已落盘的内容，并对旧轮次做有预算的压缩，记录 `context_compacted` 事件。真实主运行中压缩多次生效。
3. **输出 Token 控制**：`LLM_MAX_OUTPUT_TOKENS`、`finish_reason=length` 的截断提示、reasoning_content 兼容、Retry-After。
4. **硬预算与可控停止**：`LLM_MAX_TOTAL_TOKENS` 达限即失败且不走返工；取消请求是协作式的（当前模型调用/工具执行结束后安全停止），停止已部署实例、持久化 `cancelled`、可继续运行。
5. **真实性的多进程安全**：运行记录写入 `worker_pid`；启动时恢复仅处理 owner 已不存在的 stale run，CLI 正在跑时再开控制台不会误标中断。
6. **实时体验**：SSE 事件流 + 轮询兜底；仪表盘的阶段/工具/门禁状态在百毫秒级刷新。
7. **可交付导出**：`multijagent export` 与 API 导出 zip（摘要 + 所有版本产物 + 工作区，自动排除敏感/本机运行时文件）。
8. **访问保护与 HTTP 加固**：可选访问令牌、HttpOnly/SameSite Cookie 登录门、Bearer 支持、退出登录；`/api/ready`、`nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy`、API `no-store`。
9. **领域通用化**：前端/后端/QA/DevOps 提示词不再硬编码 DeskFlow 的工单/SLA/DOM 标记，而是要求实现该次 `contracts.md` 的领域；只保留平台交付契约。演示夹具与离线示例不受影响。
10. **体验补全**：控制台的取消/继续/导出按钮、取消状态、真实模型空白模板（OKR、客户拜访、活动报名）、系统页新预算与认证信息、访问令牌登录页与退出。
11. **工程护栏**：v2 新测试覆盖导出、鉴权、SSE、取消、恢复归属、迁移、Token 预算、上下文压缩、网关协议；`scripts/browser_smoke.py` 提供可选的浏览器检查入口；版本号 2.0.0；CHANGELOG。

详细的文件级变化见 [CHANGELOG](../CHANGELOG.md)，运行说明见 [README](../README.md)，实现细节见 [architecture](architecture.md) 和 [security](security.md)。

## 4. 与 DSH 的结构性差距（未解决）

以下不是“没时间做”的轻描淡写，而是会影响“是否能被称作通用 Agent Harness”的差距：

### P0 — 若产品定位是“通用 Agent Harness”，必须补齐

- **插件/扩展生态**：DSH 有可安装 bundle、preset、配置组合补丁、插件市场实验；本产品只有源码级扩展点，无安装、启用、升级、版本兼容检查或第三方扩展隔离。
- **系统级执行沙箱**：DSH 有受控 pwsh/shell、sandbox policy、工具审批与策略；本产品为了安全没有通用执行能力，生成代码只能经 pytest/uvicorn 在宿主执行。真实模型生成的任意应用仍属于“执行不可信代码”，需要 VM/容器/低权限隔离。这既限制能力也限制安全成熟度。
- **MCP / 技能 / 子代理 / 工作流 / 调度**：DSH 的依赖清单覆盖 MCP 客户端、技能、子代理/团队/工作流、计划/目标、日程；本产品是线性的固定交付流水线。
- **多 Provider 原生生态与凭据管理**：DSH 有原生 DeepSeek 登录/凭据、多 Provider 抽象（Pi 等）；本产品仅 OpenAI 兼容 HTTP 协议（虽然覆盖多数网关）。

### P1 — 生产级交付仍需要

- 多用户/多租户、RBAC、审计账号、SSO/OIDC 与企业级会话管理；当前只有单共享访问令牌或回环免鉴权。
- 可观测性：结构化运行日志、指标导出（Prometheus）、追踪、告警与集中日志；当前有 SQLite 审计账本与 `/api/ready`，但没有 metrics/tracing 后端。
- 目标技术栈泛化：目前契约绑定 Python/FastAPI/SQLite/原生前端；DSH 是通用工具型 Agent，不绑定技术栈。React/Vue、Node/Java/Go 后端、容器构建的真实生成流水线尚不支持。
- 群集/HA/任务队列：SQLite + 进程内 daemon 线程适合单机；没有 Redis/队列/多副本、租约、心跳与故障转移。
- 产物级安全审查：真实模型生成的代码还可能含漏洞/密钥/恶意依赖；当前门禁只验证结构与测试，不替代 SAST/SCA/DAST/人工审阅。
- 分发成熟度：无签名桌面应用/安装器；Docker 构建在本机未验证（daemon 未运行），需要真实 CI 运行与镜像扫描。

### P2 — 体验与规模

- 会话语义：跨运行计划、分支、对比两次运行、逐阶段“从选中阶段重跑”（当前有再次运行、恢复、取消、导出，但没有 DSH 式完整会话树）。
- 运行中追加指令/审批/人工干预；多模态附件；快捷键/命令面板；通知集成。
- 知识库/技能库、自定义模板仓库、团队共享产物；国际化与主题定制。
- 更细的 token 压缩策略（按模型真实 tokenizer 预算、工具结果摘要等级、长时间运行自动摘要）。

## 5. 如何看待“达到 DSH 的程度”

如果“达到 DSH 程度”指：

1. **在某个垂直场景中，端到端真实交付、可验证、可恢复、可导出、可安全配置** —— Multi-JAgent 2.0 已经具备成熟可交付产品的这些特征，且有真实模型与真实浏览器/测试证据。
2. **成为与 DeepSeek Harness 0.3.0-rc.5 同量级的通用 Agent 平台** —— 当前没有达到；差距主要是插件/技能/MCP/通用工具与沙箱/调度/多代理编排生态，需要后续按 P0→P1→P2 的路线分阶段实现与验证。

本项目的建议定位不是“另一个通用 Harness”，而是**“构建在通用模型网关之上的交付控制平面”**：可把 DSH 这类通用 Agent 能力作为上游/旁路（例如未来将一个 `mcp`/`plugin` 作为工具后端），自己聚焦七角色、独立门禁、真实测试、部署证据与返工闭环。选择这个定位，比声称全面对标更符合当前代码与证据。

## 6. 重新评估的客观清单

若未来要声称“达到/超过 DSH 水平”，至少需要逐项给出可复现证据：

- [ ] 插件可安装、启用、禁用、升级，版本冲突/权限有测试；至少 3 个真实第三方扩展样例。
- [ ] 支持 MCP 与技能加载，端到端示例与失败恢复测试。
- [ ] 有系统级沙箱执行（无管理员权限、受限文件/网络），并有越界攻击测试。
- [ ] 多代理编排支持并行/层级/审批/预算，且有真实模型多任务演示。
- [ ] 多租户/RBAC/SSO 与审计、密钥托管达到生产标准。
- [ ] 完整可观测性（metrics/tracing/log）与 HA 部署演练。
- [ ] 500+ 自动化测试、覆盖率目标、跨平台 CI 全绿、至少一次真实第三方大版本发布流程。
- [ ] 有公开用户文档、迁移指南、兼容性承诺与真实用户反馈闭环。

Multi-JAgent 2.0 尚不勾选这些框；它勾选的是 README 中列出的垂直交付、真实运行、测试与部署证据。

## 7. 本轮真实运行的实测结果与边界（2026-12-30 补充）

- **运行**：`run-20261229-152613-3bb0d3`，模型 `deepseek-flash`，23:26:13 → 00:49:53（Asia/Shanghai，约 83 分 40 秒，含恢复/等待），最终 `completed`，7/7 阶段、40/40 门禁通过。
- **生成结果**：47 个真实 pytest 通过；13 个最新产物；781 条审计事件；部署 `http://127.0.0.1:8766` 健康；交付的 `deploy/smoke_test.py` 6/6 通过。
- **成本**：input 11,822,859 + output 1,262,648 = **13,085,507 tokens**，包含多次恢复、返工、重试；这是高成本长跑，不是推荐默认预算。`.env` 为验证临时提高到 output 131072 / turns 45 / total 15,000,000 / timeout 600s；代码默认更保守，按费用预期调整。
- **操作者协助（必须披露）**：真实模型生成了大部分产物与代码，但本次验证不是零干预首跑。操作者多次用 `resume --note` 注入 QA 反馈并调高限制；根据 QA 失败直接修复了四个具体生成缺陷/夹具（错误口令 401、评论活动 `note`、seed=False 演示账号目录为空、test fixture 先初始化 DB）；删除了 QA 临时探针；平台旧部署冒烟把鉴权应用 `/api/tickets` 的 401 误判后，操作者修复平台（业务探针改为 optional）并恢复已完成阶段状态后从 DevOps 继续。完整细节见 README §1.1 与运行快照说明。
- **由真实运行推动的产品修复**：上下文压缩从“省略占位符”改为完整成功轮次替换为 system 摘要（失败轮次保留）；`LLM_MAX_TOTAL_TOKENS`、`LLM_MAX_OUTPUT_TOKENS`、`resolve note`、worker_pid 恢复归属、API 错误与认证 token 可调、后端门禁 APIRouter 风格、部署业务冒烟 optional。根项目最终 42 用例：41 passed / 1 skipped（opt-in live），`scripts/verify.ps1` exit 0。
- **仍然存在的差距**：与第 4 节 P0/P1/P2 相同；尤其没有 OS 级沙箱/插件/MCP/技能/调度、多租户/RBAC、群集 HA。上述真实运行也说明长程模型的上下文/工具行为需要大量弹性重试与费用；本产品还远不是“一次调用即可完全自治”的通用平台。

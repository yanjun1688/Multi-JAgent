# 提示词分层与 Agent 评测：官方做法与 Multi-JAgent 的适配

调研日期：2027-01-01。只引用官方文档/官方仓库或官方技术文章；不把二手博客当权威。

## 一、提示词分层：主流 Agent 怎么做

| 系统 | 分层方式 | 关键点 |
|---|---|---|
| **DeepSeek Harness 0.3.0-rc.5** | `ctx.systemPrompt` 是**有序 segment 注册表**：全局/agent 作用域按名字覆盖，按 `(order,name)` 排序，`complete` segment 可独占整段；工具 guidance 随工具可见性生灭；运行时事实作为独立的 user-role context；工作区指令是持久 `user/message`（`<system-reminder>`），不是 system prompt；每步在 `agent/pre-step` 重新 `assemble`，压缩后会重建系统头 | 插件拥有各自的事实和段落，没有“一个中央大 prompt”；变更按段增量准入，缓存看重前缀稳定性 |
| **Claude Code** | `claude_code` preset 是基础 system prompt；`append` 只追加；**Output styles** 是可保存/切换的指令集，设 `keep-coding-instructions:true/false` 决定保留还是替换内置软件工程指令，也可把角色完全换成写作/分析师；`CLAUDE.md`、output style、skills、subagents 等 context 通过 **system reminders 对话消息**注入（不是 system prompt）；专门任务清单用 skill 按需加载；必须永远执行的规则用 hook | 静态 system prompt 与动态上下文分开；风格/角色用可配置 preset/style 而非把一切塞进主提示；非编码 agent 应使用自定义 system prompt 或可去掉 coding 指引的 style |
| **Codex CLI** | 模型/家族相关的 base instructions；`developer_instructions` 作为 developer 级指令追加在用户上下文之前；`AGENTS.md` / `AGENTS.override.md` 从全局→项目根→CWD 逐层合并成 user instructions（受 `project_doc_max_bytes` 预算限制）；环境/沙箱/技能上下文也是后续 user 级条目；支持 `--profile`/`.codex/config.toml` 覆盖和自定义 agent 的 `developer_instructions`；`model_instructions_file` 可替换 base instructions（高级） | base / developer / user context 的权限层级清晰；项目规则是动态合并上下文而非系统指令；可配置 profile/自定义 agent，不认为所有任务都该用同一种“工程团队”行为 |

参考：
- DSH：[system prompt 子系统](https://deepseek-harness.github.io/deepseek-harness/reference/subsystems/system-prompt)、安装版 `dsh-system-prompt/README.zh.md`、`dsh-agent-instructions/README.zh.md`、`dsh-persona/README.zh.md`
- Claude Code：[Output styles](https://code.claude.com/docs/en/output-styles)、[Modifying system prompts](https://code.claude.com/docs/en/agent-sdk/modifying-system-prompts)、[Memory / CLAUDE.md](https://code.claude.com/docs/en/memory)
- Codex：[Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/)、[Advanced configuration](https://developers.openai.com/codex/config-advanced)、[configuration reference](https://developers.openai.com/codex/config-reference)、[Codex Manual](https://developers.openai.com/codex/codex-manual.md)

### 对 Multi-JAgent 的结论

旧的 prompt 把“主 Agent 角色、子代理目录、工程协作纪律、交付要求、运行环境”拼成一个巨型字符串，所以一个“介绍一下小说”的任务也被当成软件交付工程。临时加一条“信息型/交付型”规则能止血，但仍是把策略写死在单层 prompt 中。

本次改造按官方做法的共同点收敛：

1. 新增 `subagents/prompt_layers.py` 的 `PromptSection(name, order, text)` + `compose_prompt_sections()`；主 Agent prompt 拆成 `main.identity` / `main.task_routing` / `main.subagent_catalog` / `main.collaboration_protocol` / `main.runtime_environment` / `context.project_rules` / `context.persistent_memory` / `context.skills_catalog`。改名/移除/调序不再依赖 f-string 位置。
2. `main.task_routing` 明确：信息型请求直接回答、不派子代理、不写文件；交付型请求才走工作区/子代理协议。**工作区、写工具、子代理是能力，不是任务要求。**
3. 项目规则、记忆、Skills 仍是独立 context 层，不混入核心身份/协作协议；子代理的 files_changed/artifacts 允许空数组，不能为了填字段制造文件。
4. 主 user prompt 的“开始执行”不再一律要求派子代理。以后可以像 Claude Code output style / Codex profile 一样把任务策略做成可选配置；目前保持单进程 Python，不引入 Cordis 插件框架。

## 二、Eval Harness：其他 Agent 怎么做

Anthropic 官方文章 *Demystifying evals for AI agents* 的术语与建议最完整：

- **eval ≠ 跑几条 smoke**：一个任务 = 明确输入 + 成功标准；一次尝试 = trial；多个 grader = 代码断言/LLM rubric/人工；还要记录 transcript/trace 与环境的 **outcome**（最终状态，而不只是最终回复）。
- **Capability vs regression** 分开：capability eval 从低通过率开始指出改进方向；regression eval 应接近 100%，用来防回退。二者不要混成一个“成功率”指标。
- **Coding agent** 首选确定性 grader：fail-to-pass / pass-to-pass 测试、lint/类型/安全静态检查、状态断言；路径与工具调用序列只能作为辅助，不要把具体步骤顺序写死。
- **隔离环境**：每个 trial 从干净环境开始，避免共享文件/缓存/git 历史造成污染或作弊。
- **非确定性**：需要多 trial，区分 pass@k（至少一次成功）与 pass^k（连续 k 次都成功）；报告中不要只给单一成功率。
- **Sample 与维护**：从真实失败中收任务（与 Multi 的“收集失败”一致），但任务必须无歧义、有 reference solution、有 grader 校准；要读 transcript 抽查判分质量；避免 grader 被 hack；capability 饱和后转为 regression。
- 可运行的公开做法：SWE-bench Verified / Terminal-Bench 以隔离环境 + 测试/任务验证为核心；Harbor 是 Terminal-Bench 2.0 的官方 harness，可接 Claude Code、Codex CLI 等 agent；OpenAI Evals 提供 runner/grader 注册表（历史通用框架）。

参考：
- [Anthropic — Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)
- [SWE-bench Verified](https://www.swebench.com/SWE-bench/)、[Terminal-Bench](https://www.tbench.ai/)、Harbor（Terminal-Bench 官方 harness，PyPI/GitHub 的 laude-institute/harbor）
- [OpenAI Evals](https://github.com/openai/evals)

### 当前 Multi Eval Harness 的定位问题

当前 `evals.py` 是**本机工程回归冒烟**，不是模型能力基准：

- 它有价值的检查（安全拦截、只读零写入、checkpoint 回滚、熔断、环境变量脱敏）是确定性 **regression/security** 检查；
- “coding-e2e”只看 run status completed + 子代理数量≥3；没有 fail-to-pass 测试或独立 grader，容易把“多跑了子代理”当成成功；
- 记录的是单次 trial，没有 pass@k/pass^k、grader 明细、独立失败归因；
- 失败回放只用 run status==completed 判过，容易把“换了一句话就完成”当修复，未验证原缺陷是否消失；
- 前端把它称为“基准评测”“全量评测”“成功率提升”，会误导为外部可比 benchmark。成本/缓存/耗时统计在单次、无重复 trial 下也不具有统计意义。

### 建议的最小改造顺序（未在本轮冒充已完成）

1. **先更名与说明**：页面标为“工程回归评测”，明确它不是 SWE-bench/Terminal-Bench 类模型能力基准；显示 trial 数、grader 类型、测试环境与成本口径。
2. **给失败回放加可验证 grader**：从原 run 的失败事件保留测试命令/断言/期望状态；回放不仅看 completed，还要运行失败时的 fail-to-pass 测试或状态断言；无法验证的旧失败明确标“仅冒烟”。
3. **内置用例逐项写 grader 明细**：例如 coding e2e 断言生成模块的指定测试真通过，而不是子代理数量；安全类继续确定性检查。
4. **任务集分离**：`regression suite`（应接近100%，每次 CI 跑）与 `capability suite`（难题、低通过率、可多 trial 的 pass@k/pass^k）分库存放。
5. **记录 transcript/成本**：每个 case 保存 run id、trial 数、输入/tool calls/tokens/费用/耗时、grader 结果；展示 fail 原因与可读轨迹。
6. 若要接入公开 benchmark，用 Harbor 等现成 harness 在隔离环境跑，不在 Multi 自建“大而全”的评分平台；Multi 自己先做好回归集与 grader。

本轮只完成上面的第一层认知与提示词/图表/术语修复；Eval 的重构应按以上顺序，先给失败回放加真实 grader，再谈能力 benchmark。

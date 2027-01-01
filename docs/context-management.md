# 上下文管理：DSH 0.3 适配版

本轮把 Multi-JAgent 运行时原先的「JSON 字符预算 + 删除旧轮次」替换为
**DeepSeek Harness 风格的 token 计量 + 摘要 checkpoint + 工具结果修剪**。
实现是 Python 侧的因地制宜适配，不是引入 Cordis / TypeScript 运行时。

## 1. 参考的 DSH 设计

参考运行中的 DeepSeek Harness 0.3.0-rc.5 源码文档与官网：

- [会话（Session）](https://deepseek-harness.github.io/deepseek-harness/reference/subsystems/session)：仅追加日志是事实源，模型上下文是由事件派生的可替换表层；压缩只改变后续模型可见上下文，不改写原始记录。
- [Token 计量](https://deepseek-harness.github.io/deepseek-harness/reference/subsystems/token-meter)：用最近一次供应商 `usage` 作为锚点，再对表层增量做启发式重定价。
- [压缩（Compaction）](https://deepseek-harness.github.io/deepseek-harness/reference/subsystems/compaction)：日志锁、摘要、被遮蔽范围；摘要本身作为一条替换原有范围的消息进入表层。
- 安装包的 `dsh-compaction-basic`：触发阈值 `floor(min(W × thresholdRatio, W − O − headroom))`，默认 `thresholdRatio=0.8`、`headroom=65,536`、`retainRatio=0.16`；先修剪，再摘要最旧的平衡范围，保留近期尾部；溢出后恢复重试。
- 安装包的 `dsh-compaction-tool-result-pruner`：只在压缩触发后，把超预算工具结果的文本替换为“头部 + middle pruned 标记 + 尾部”，默认阈值 8,192、头部 4,096、尾部 1,024 个 Unicode 码点；原始结果留在日志。

官网没有可直接复用的 Python 上下文管理器；这里保留 DSH 的不变量和预算算法，替换 Multi 自己的消息列表与审计存储。

## 2. 新数据流（`SubAgentRuntime.run_loop`）

每次模型调用前（主 Agent 与子 Agent 各自独立 meter，不共享消息）：

1. **测压**：`ContextMeter.measure()` 给出 token 估计。
   - 有上一次成功调用的 `usage.prompt_tokens` 锚点时：`压力 = 锚点 + 当前消息启发式 − 锚点时的消息启发式`；
   - 首次调用、锚点失效或工具 schema hash 变化时：用完整启发式（消息 + 工具 schema）。
   - 启发式来自 `estimate_message_tokens()`；图片按固定 `IMAGE_TOKEN_ESTIMATE=1024` 计，**不再把 base64 当作文本字符计数**。
2. **超过阈值**：`min(W × threshold_ratio, W − O − headroom)`（W=`context_window_tokens`，O=`max_output_tokens`）。
3. **先修剪工具结果**：超过 `context_tool_prune_threshold_chars` 的 `role=tool` 文本变成长度受限的 head + `[..., tool result middle pruned ...]` + tail；只改文本，不改 tool id/name/语义。若压力已缓解，**不调用摘要模型**。
4. **仍超阈值 → 摘要压缩**：
   - 选“最有价值的旧平衡范围”：`select_summary_cut(messages, retain_tokens)` 找最早的非 `tool` 切点，使保留尾部 ≤ `(W−O) × retain_ratio`；切点不会拆开 assistant `tool_calls` 与它的 tool 结果。如果最后一段尾部本身也超预算，仍保留这个不可分尾段。
   - 用**同一 provider / 模型、同一 tools schema、同一前缀**发一次辅助摘要请求（`tools` 也带上，以最大化 KV prefix 复用）；尾部追加 DSH 的 `CONTEXT CHECKPOINT COMPACTION` 指令。
   - 摘要必须让估算 token 减少（缩减验证）；生成 `user` 消息：
     `检查点前导 + <compacted-summary>…</compacted-summary>`，替换 `messages[1:cut]`。
   - `messages[0]`（system prompt）不动。之后近期尾部保持逐字。
   - 最多尝试 `1 + context_compaction_retries` 次摘要；摘要失败保留原上下文并继续正常调用（与 DSH 的“step 前失败继续”一致）。摘要调用的 usage 也计入 run 的 `max_total_tokens` 和成本。
5. **溢出恢复**：provider 识别 `CONTEXT_WINDOW_EXCEEDED` 后抛出 `ContextWindowExceeded`。最多 `context_overflow_retries`（默认 1）次恢复：先确定性的修剪，再选能放进摘要输入预算的**最长平衡前缀**（`select_overflow_cut`），摘要后重试原请求。恢复不动阈值保留策略。

## 3. 新增配置

| 环境变量 | 默认 | 含义 |
| --- | ---: | --- |
| `LLM_CONTEXT_WINDOW` / `MULTIJ_CONTEXT_WINDOW` | `524288` | 模型上下文窗口 W（token）。默认取 DeepSeek `deepseek-flash` 的窗口；其他模型/网关请设置 |
| `LLM_COMPACTION_THRESHOLD_RATIO` | `0.8` | 窗口中触发压缩的比例 |
| `LLM_COMPACTION_HEADROOM_TOKENS` | `65536` | 输出与安全余量之外的额外余量 B |
| `LLM_COMPACTION_RETAIN_RATIO` | `0.16` | 逐字保留近期尾部占 `W−O` 的比例；必须小于触发比例 |
| `LLM_TOOL_PRUNE_THRESHOLD_CHARS` | `8192` | 工具结果文本超过多少 Unicode 码点才修剪 |
| `LLM_TOOL_PRUNE_HEAD_CHARS` | `4096` | 修剪后保留头部字符数 |
| `LLM_TOOL_PRUNE_TAIL_CHARS` | `1024` | 修剪后保留尾部字符数 |
| `LLM_COMPACTION_RETRIES` | `1` | 超阈值后首次摘要失败/仍超阈值时的额外尝试数 |
| `LLM_CONTEXT_OVERFLOW_RETRIES` | `1` | 供应商确认上下文溢出后的恢复重试数；`0` 禁用 |
| `MULTIJ_CONTEXT_COMPACTION` | `true` | 总开关 |

`LLM_MAX_OUTPUT_TOKENS` 同时是公式里的 O（请求的 max tokens），必须与模型能力匹配。若 `W−O−B ≤ 0`、保留预算不小于阈值、修剪三段长度超过阈值，`ContextPolicy` 在运行时构造时快速失败，避免配置静默失效。

旧的 `LLM_HISTORY_CHAR_BUDGET` 和 `compaction.py` 中的旧函数只为兼容旧测试/直接调用保留；**运行时不再使用字符预算或 `prune_successful_write_rounds`**。

## 4. 审计与可观测性

- 每次修剪或摘要写 `runs/<run_id>/runtime/context_compactions/NNNN_<agent>.json`，包含时间、原因（`pressure` / `overflow`）、前后 token、阈值、摘要、摘要 usage，以及被替换消息原文（`records[].original` 或 `shadowed_messages`）。这是 Multi 对 DSH 仅追加原日志的简化版。
- `context_compacted` 事件的 `data.phase` 为 `tool_prune` / `summary` / `summary_failed`；带 `reason`、`before_tokens`、`after_tokens`、`archive` 等。
- 原有 `llm_call` 事件及 `runs/<run_id>/runtime/llm_calls/<step>.json` 快照不变；下一次调用的 `system_hash` / messages hashes 会自然反映摘要替换造成的缓存 break。
- 原 `conversation_turns` 仍是 UI 可见对话，不参与模型上下文。

## 5. 未迁入的部分与边界

- 不引入 DSH 的完整事件溯源 Session / surfaceOp / lock 状态机；Multi 仍以 `runs.messages_json`、`subagents.messages_json` 为模型窗口，压缩档案是本地透明 JSON 文件。
- 没有做 image offload 插件、模型切换的跨路由摘要重定价、/compact 手动命令、跨会话记忆与 compaction 的互通。
- “用 usage 锚点 + 启发式增量”是估算，不是精确 tokenizer；DSH 本身也标注精确 tokenizer 暂缓。摘要 / system / tools 的确切 token 仍以模型网关 usage 为准。
- 压缩不能拆分 system prompt、工具 schema、单个不可分的 user/assistant 大消息（除已修剪的 tool 文本）。这类膨胀需增大窗口或模型/工具侧限流。
- `max_total_tokens` 仍然是整趟 run 累计 input+output 的硬预算，与“单次上下文窗口”是两件事。

## 6. 验证

`tests/test_context_management_dsh.py` 覆盖：阈值/保留数学、图片 base64 不计文本 token、usage 锚点增量、head+tail 修剪、平衡切点、工具修剪后不调用摘要、摘要替换与归档、溢出后摘要重试、HTTP 上下文溢出分类。运行全量测试与 `ruff` 见交付记录。

## 7. 真实任务实测（2027-01-01）

试验对象是同一趟真实运行 `run-20270101-074018-6aa0ee`（让 Multi-JAgent 自己把 `web/static` 拆成独立 Vite 前端）。主任务在默认配置 W=524288、O=131072、headroom=65536 下完成首轮时，136 次 `llm_call` 的最大单次 prompt 为 86,319 tokens，低于阈值 327,680，所以没有触发压缩（符合预期）。

随后在同一 run 上用两次 follow-up 收尾；为了在可接受成本内实测压缩，后端临时用 W=160000、O=131072、headroom=2000（阈值 26,928，逐字保留尾部 4,628 tokens）重启，再发 follow-up。真实触发：

- 3 次 `tool_prune`：共修剪 7 条超大工具结果（75,347→69,570、32,104→27,395、30,844→27,835 tokens）。
- 5 次 `summary`：77/11/15/31/29 条旧消息被替换为 checkpoint，估算压力分别从 69,570→13,014、27,395→18,110、27,835→18,855、30,594→18,519、28,221→17,129。全部 `context_compactions/*.json` 归档共 8 个。
- 5 次摘要调用合计 prompt 174,615、completion 24,840、cached 104,320，成本 $0.018257；摘要后普通调用的 prompt 实际回落到约 14k–18k，5 次 `cache_break` 与 5 次摘要一一对应。
- 整个 run 184 次普通 `llm_call` + 5 次摘要调用：normal prompt 4,599,287、summary prompt 174,615 → run 的 `input_tokens` 4,773,902；输出 144,848+24,840=169,688；加权缓存命中 (4,367,872 cached / 4,773,902 prompt)=91.5%。开销合计 $0.1655、缓存节省 $0.5504。

实测暴露并修复的统计问题：

1. 摘要调用只写入 `context_compacted.data.usage`、没有进入 `llm_call` 事件；修复前 `/api/analytics/usage` 的 `total_tokens` 已含摘要（来自 runs 累计）但 `by_model.tokens` 不含，成本/缓存节省/平均命中率也漏掉摘要。`db.get_usage_analytics()` 现在同时归集 `phase=summary` 的 usage（`summary_model` 也写入新事件）；修复后 calls=189、tokens=4,943,590、cost=$0.1655、cached_savings=$0.5504、avg_cache_hit=91.5%，与 `llm_call + summary usage` 逐项对上。前端 `inspector.js` 的费用也加回摘要调用，并把上下文百分比里的硬编码 128k 改为 `meta.provider.context_window_tokens`。
2. 缓存归因文案把“追加系统提醒”也说成“系统提示词未变”，并把压缩导致 system 集合变化误归因为“系统提示词引起前缀失效”。现在先按“旧消息前缀是否完全复用 / 工具 hash 是否变化”归因：旧前缀完整复用+命中轻微稀释→`cache_hit`（注明追加的系统提醒）；前缀被摘要/裁剪替换→`cache_break`，原因指向压缩。修后用 184 个快照复核：cold_start 8、cache_hit 167、large_append 4、cache_break 5，`cache_hit` 中没有前缀不完整的假命中。

**精度边界（真实观测）**：usage 锚点丢失的进程重启后首次测压只能用启发式（实测 pre-anchor 估 75,347 vs 真实上一轮 86,319）；摘要后估算与下一轮真实 prompt 误差 −18.8%～+14.3%；48 次后续主 Agent 调用中有 3 次实际 prompt 略高于逻辑阈值（最大 30,335 vs 26,928），随即在后续轮次压回。也就是说阈值是“提前压缩的软目标”，不是硬门；真实请求 token 仍以网关 usage 和模型真实窗口为准。本次没有触发 `ContextWindowExceeded` 的供应商溢出路径（测试覆盖在 fake provider 用例中）。

**图表修正**：同一条 run 的 follow-up 期间我们临时改过 W（160k），完成后又恢复 524k。旧图表用“当前全局 W”回算历史所有点，导致前置 86k 的 16.5% 后面紧跟压缩后的 3% 左右、后续小峰看起来异常低。现在 `llm_call` 事件和 llm_calls 快照都记录当次调用的 `context_window_tokens` / `context_threshold_tokens` / `context_retain_tokens`，前端按每个点自己的窗口计算 `ctxPct`；本条实测 run 的旧事件/快照也按当时的 1–136=524288、137–184=160000 回填。另有前端 `cacheBreaks` 的旧公式把 follow-up 的 `turn=1` 当冷启动忽略，少算一次；现在同 agent 连续缓存命中大降即计数，界面从“×4”变为与后端 5 个 `cache_break` 一致的“×5”，Context 峰值也变为按当时窗口的 19.0%。

## 8. Turn / Step 术语对齐（2027-01-01）

Multi 旧名里的 `max_turns` / `turns_done` / `llm_call.data.turn` 实际都是“模型调用 + 工具执行”的循环计数，对应 DSH 的 **step**；DSH 的 **turn** 是一次外层用户任务/follow-up。现在明确拆开：

- `llm_call.data.turn_index`：当前 agent 的第几次外层 turn（1 开始）；同一 run 的初始任务、follow-up、resume 或 `send_subagent_message` 会开启新 turn。`run_loop` 从该 agent 最新持久快照的 `turn_index` 推下一个值，进程重启不丢。
- `llm_call.data.step_in_turn`：本 turn 内的第几次模型调用（1 开始）；当前实现每个 turn 的上限仍是 `main_agent_max_turns=24` / subagent 默认 16，语义是“每 turn 最大 step 数”。
- `llm_call.data.step`：保留为跨主/子代理的全局快照/调用序号（并非 turn 内 step 数）。
- 旧 `llm_call.data.turn` 保留为 `step_in_turn` 的兼容别名，不再作为主展示语义。
- 前端图表点标签改为 `T{turn}·S{step}`（例如 `T2·S24`）；`warmCacheHit` 用 `step_in_turn > 1`；子代理统计从“16 轮”改为“16 步”；上下文透视顶部显示 `Turn X · Step Y · 快照 #N` 和该步的窗口/阈值。
- 本条真实 run 已回填：主 Agent `turn 1/2/3` 各 24 步（共 72 次普通调用）；7 个子代理均为 `turn 1` 各 16 步；事件文字从“第 24 轮模型调用”改为“第 3 轮 · 第 24 步模型调用”，最后一次上限提示也改为“达到本轮最大步数（24）”。

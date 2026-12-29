"""The generic tool-calling agent loop shared by all seven delivery roles."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..errors import RunCancelled, TokenBudgetExceeded
from ..models import AgentResult
from ..pipeline import StageSpec, stage_spec
from ..providers.base import LLMProvider, LLMResponse
from ..tools.toolbox import ToolBox
from .prompts import build_system_prompt

MAX_TOOL_MESSAGE_CHARS = 32_000
WRITE_TOOLS = {"write_file", "write_artifact"}
WRITE_PRUNE_MIN_CHARS = 3_000
COMPACT_NOTE_PREFIX = "[context-compaction]"


@dataclass
class AgentContext:
    """Everything a role needs besides its toolbox and provider."""

    run_id: str
    run: dict[str, Any]
    stage: StageSpec
    attempt: int
    feedback: str = ""
    artifact_manifest: list[dict[str, Any]] = field(default_factory=list)
    is_cancelled: Callable[[], bool] | None = None


def _serialize_tool_result(content: Any) -> str:
    text = json.dumps(content, ensure_ascii=False, default=str)
    if len(text) > MAX_TOOL_MESSAGE_CHARS:
        return text[:MAX_TOOL_MESSAGE_CHARS] + "\n...[结果过长，已截断；请缩小读取范围]"
    return text


def _assistant_message(response: LLMResponse) -> dict[str, Any]:
    message = {
        "role": "assistant",
        "content": response.content or "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, ensure_ascii=False),
                },
            }
            for call in response.tool_calls
        ],
    }
    if response.reasoning_content:
        message["reasoning_content"] = response.reasoning_content
    return message


def _history_size(messages: list[dict[str, Any]]) -> int:
    return sum(len(json.dumps(message, ensure_ascii=False)) for message in messages)


def _tool_payload(raw: Any) -> dict[str, Any] | None:
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def prune_successful_write_rounds(messages: list[dict[str, Any]], start_index: int) -> bool:
    """Replace a fully successful, write-heavy tool round with a plain system note.

    Why not edit the assistant's tool_call arguments? A real `deepseek-flash` run
    copied an omitted-content placeholder from such a tool call back into a file
    it was trying to repair. Keeping real tool calls intact is also what the
    OpenAI tool protocol expects; instead we remove the *complete* successful
    round (assistant tool call + matching tool results) and leave a system note
    with paths and sizes. Failed writes are never pruned, so the model can see
    and fix the actual error. Anything omitted is still on disk and readable.
    """
    if start_index < 2 or start_index >= len(messages):
        return False
    assistant = messages[start_index]
    if assistant.get("role") != "assistant" or not assistant.get("tool_calls"):
        return False
    end = start_index + 1
    while end < len(messages) and messages[end].get("role") == "tool":
        end += 1
    tool_messages = messages[start_index + 1 : end]
    by_id = {str(message.get("tool_call_id") or ""): message for message in tool_messages}
    group_chars = len(json.dumps(assistant, ensure_ascii=False)) + sum(
        len(json.dumps(message, ensure_ascii=False)) for message in tool_messages
    )
    if group_chars < WRITE_PRUNE_MIN_CHARS:
        return False
    details: list[str] = []
    total_written = 0
    has_large_write = False
    for call in assistant["tool_calls"]:
        function = call.get("function") or {}
        name = str(function.get("name") or "")
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except (TypeError, ValueError):
            arguments = {}
        if not isinstance(arguments, dict):
            arguments = {}
        tool_message = by_id.get(str(call.get("id") or ""))
        result = _tool_payload(tool_message.get("content")) if tool_message is not None else None
        if result is None or result.get("ok") is False:
            return False  # keep failures verbatim so the model can actually fix them
        if name in WRITE_TOOLS and isinstance(arguments.get("content"), str):
            content = arguments["content"]
            total_written += len(content)
            if len(content) > 1200:
                has_large_write = True
            target = arguments.get("path") or arguments.get("name") or "?"
            details.append(f"{name}({target}, {len(content)} 字符)")
        elif name in {"read_file", "read_artifact", "list_files"}:
            details.append(f"{name}(成功)")
        else:
            details.append(f"{name}(成功)")
    if not has_large_write:
        return False
    note = (
        f"{COMPACT_NOTE_PREFIX} 上一轮工具调用已成功完成，为控制上下文，完整参数与结果已从历史中移除："
        + "；".join(details[:12])
        + f"。写入内容共 {total_written} 字符，已真实落盘；如需检查或重写任何文件，请先使用 read_file/read_artifact 读取实际内容，"
        "不要凭记忆、工具参数或占位符重写。"
    )
    messages[start_index:end] = [{"role": "system", "content": note}]
    return True


def compact_history(messages: list[dict[str, Any]], budget: int, *, keep_recent: int = 4) -> tuple[bool, int, int]:
    """Drop the oldest complete tool rounds until the prompt fits the char budget.

    Only whole rounds are removed (never half of a tool-call/result pair), and a
    plain system note is inserted in their place. System prompt and the initial
    user brief are intentionally never modified.
    """
    before = _history_size(messages)
    if before <= budget or len(messages) <= 3:
        return False, before, before
    candidates = [i for i in range(2, len(messages)) if messages[i].get("role") != "tool"]
    chosen: int | None = None
    for cut in candidates:
        tail_size = _history_size(messages[:2]) + _history_size(messages[cut:])
        if tail_size <= budget:
            chosen = cut
            break
    if chosen is None:
        # Even keeping only the final complete round is over budget; retain it
        # (protocol validity) and drop everything older.
        chosen = next((index for index in range(len(messages) - 1, 1, -1) if messages[index].get("role") != "tool"), None)
    if chosen is None or chosen >= len(messages):
        return False, before, before
    dropped = len(messages[2:chosen])
    if dropped <= 0:
        return False, before, before
    note = {
        "role": "system",
        "content": (
            f"{COMPACT_NOTE_PREFIX} 较早的 {dropped} 条消息（工具调用与结果）已从上下文省略。"
            "已落盘的文件与 SQLite 状态仍是权威；需要内容时请使用 list_files/read_file/read_artifact 读取，不要假设或复用被省略的内容。"
        ),
    }
    messages[2:chosen] = [note]
    after = _history_size(messages)
    return after < before, before, after


def build_user_prompt(context: AgentContext, toolbox: ToolBox) -> str:
    stage = context.stage
    brief = context.run.get("brief") or {}
    lines: list[str] = [
        f"【任务】{context.run.get('title') or brief.get('title', '')}",
        "【业务需求 brief】",
        json.dumps(brief, ensure_ascii=False, indent=2),
        "",
        f"【当前阶段】{stage.order}/7 · {stage.name}（{stage.id}）",
        f"【阶段使命】{stage.mission}",
    ]
    if stage.required_artifacts:
        lines.append("【必须交付的文档产物】" + "、".join(f"`{name}`" for name in stage.required_artifacts))
    if stage.required_files:
        lines.append("【必须交付的工作区文件】" + "、".join(f"`{path}`" for path in stage.required_files))
    lines.append("【可用工具】" + "、".join(f"`{name}`" for name in stage.tools))
    lines.append("")

    # Upstream hand-offs (only completed stages before the current one).
    handoffs: list[str] = []
    for item in context.run.get("stages", []):
        if item.get("position", 0) >= stage.order - 1 or item.get("status") != "completed":
            continue
        upstream = stage_spec(item["stage_id"])
        handoffs.append(
            f"- {upstream.name}（{upstream.agent_name}）：{item.get('summary') or '（无摘要）'}"
            + (f"\n  交接：{item['handoff']}" if item.get("handoff") else "")
        )
    if handoffs:
        lines.extend(["【上游交接】", *handoffs, ""])

    if context.artifact_manifest:
        lines.append("【已登记的上游产物】")
        for artifact in context.artifact_manifest:
            lines.append(
                f"- `{artifact['stage_id']}/{artifact['name']}` · {artifact.get('title', '')} · "
                f"{artifact.get('size', 0)} 字节 · 可用 read_artifact 读取"
            )
        lines.append("")

    files = toolbox.workspace.list_files(limit=100)
    if files:
        shown = ", ".join(f"{item['path']}（{item['size']}B）" for item in files[:80])
        more = f" … 另有 {len(files) - 80} 个文件" if len(files) > 80 else ""
        lines.extend(["【工作区现有文件】", shown + more, ""])

    if context.feedback:
        lines.extend(
            [
                "【返工缺陷 / 必须逐条修复】",
                context.feedback.strip(),
                "请先确认缺陷对应的文件与证据，再修复并重新验证；不要只修改摘要来声称已修复，也不要削弱测试。",
                "",
            ]
        )

    lines.extend(
        [
            "【现在开始】",
            "先调用读取工具取得你需要的上游产物/工作区文件；按角色提示把全部交付物写入，再调用阶段要求的验证工具。",
            "全部完成后调用 `finish_stage`（且只调用一次）。若无法完成，使用 status=blocked 并在 defects 中指明责任阶段与证据，不要伪造完成。",
        ]
    )
    return "\n".join(lines)


class DeliveryAgent:
    """One role instance: role prompt + tool loop + bounded turns."""

    def __init__(self, stage: StageSpec) -> None:
        self.stage = stage
        self.slug = f"{stage.id}-agent"
        self.name = stage.agent_name

    def run(self, context: AgentContext, toolbox: ToolBox, provider: LLMProvider) -> AgentResult:
        system_prompt = build_system_prompt(self.stage)
        user_prompt = build_user_prompt(context, toolbox)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        tools = toolbox.schemas()
        provider.begin_stage(self.stage.id)
        final_result: AgentResult | None = None
        nudged = False
        max_turns = toolbox.settings.max_turns

        for _turn in range(max_turns):
            if context.is_cancelled is not None and context.is_cancelled():
                raise RunCancelled("用户已请求取消运行")
            if toolbox.token_budget_exceeded():
                raise TokenBudgetExceeded(
                    f"运行 Token 预算已用尽（{toolbox.settings.max_total_tokens} tokens）；"
                    "可在 .env 调整 LLM_MAX_TOTAL_TOKENS 后重试。"
                )
            compacted, before, after = compact_history(messages, toolbox.settings.history_char_budget)
            if compacted:
                toolbox.note(
                    "context_compacted",
                    f"上下文历史已压缩：{before} → {after} 字符，保留系统提示、需求与最近轮次。",
                    {"before_chars": before, "after_chars": after, "budget": toolbox.settings.history_char_budget},
                )
            response = provider.chat(messages, tools)
            if context.is_cancelled is not None and context.is_cancelled():
                raise RunCancelled("用户已请求取消运行")
            toolbox.add_usage(response.usage)
            if toolbox.token_budget_exceeded():
                raise TokenBudgetExceeded(
                    f"运行 Token 预算已用尽（{toolbox.settings.max_total_tokens} tokens）；"
                    "可在 .env 调整 LLM_MAX_TOTAL_TOKENS 后重试。"
                )

            if not response.tool_calls:
                plain = response.content or ""
                if len(plain) > 4000:
                    plain = plain[:4000] + "\n…[响应过长，历史中仅保留开头 4000 字符]"
                messages.append({"role": "assistant", "content": plain})
                if not nudged:
                    nudged = True
                    if response.finish_reason == "length":
                        nudge_text = (
                            "上一轮输出达到 max_tokens 被截断，且没有形成完整工具调用。请缩短内容、把实现拆成更小的文件/模块，"
                            "用完整参数的 write_file/write_artifact 工具重新提交；不要只返回文字或代码块，不要复用被省略的历史参数。"
                        )
                    else:
                        nudge_text = "仅返回文字不会被接受为完成。请继续调用提供的工具完成交付物，并以 finish_stage 结束。"
                    messages.append(
                        {
                            "role": "user",
                            "content": nudge_text,
                        }
                    )
                    continue
                summary = (response.content or "模型没有调用任何工具").strip()[:1000]
                return AgentResult(
                    status="blocked",
                    summary=f"模型只返回了自然语言，没有通过工具提交交付物：{summary}",
                    handoff="未完成工具交接。",
                )

            assistant_index = len(messages)
            messages.append(_assistant_message(response))
            for call in response.tool_calls:
                if context.is_cancelled is not None and context.is_cancelled():
                    raise RunCancelled("用户已请求取消运行")
                if call.parse_error:
                    error = call.parse_error
                    if response.finish_reason == "length":
                        error += "；模型输出触及 max_tokens 上限而被截断，请缩短内容或拆分写入"
                    content = toolbox.audit_rejected(call.name, error)
                    finish = None
                else:
                    content, finish = toolbox.call(call.name, call.arguments)
                if finish is not None and final_result is None:
                    final_result = finish
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": _serialize_tool_result(content),
                    }
                )

            if final_result is not None:
                return final_result
            if prune_successful_write_rounds(messages, assistant_index):
                toolbox.note(
                    "context_compacted",
                    "上一轮成功写入的工具参数与结果已压缩为路径/长度摘要，文件仍可读取。",
                    {"phase": "write_prune"},
                )

        return AgentResult(
            status="blocked",
            summary=f"超过最大工具调用轮数（{max_turns}），未能在预算内提交 finish_stage。",
            handoff="阶段未完成，请检查模型工具调用行为或提高 MULTIJ_MAX_TURNS 后恢复运行。",
        )


def build_agent(stage_id: str) -> DeliveryAgent:
    """Factory used by the orchestrator and tests."""
    return DeliveryAgent(stage_spec(stage_id))

"""The generic tool-calling agent loop shared by all seven delivery roles."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..models import AgentResult
from ..pipeline import StageSpec, stage_spec
from ..providers.base import LLMProvider, LLMResponse
from ..tools.toolbox import ToolBox
from .prompts import build_system_prompt

MAX_TOOL_MESSAGE_CHARS = 32_000


@dataclass
class AgentContext:
    """Everything a role needs besides its toolbox and provider."""

    run_id: str
    run: dict[str, Any]
    stage: StageSpec
    attempt: int
    feedback: str = ""
    artifact_manifest: list[dict[str, Any]] = field(default_factory=list)


def _serialize_tool_result(content: Any) -> str:
    text = json.dumps(content, ensure_ascii=False, default=str)
    if len(text) > MAX_TOOL_MESSAGE_CHARS:
        return text[:MAX_TOOL_MESSAGE_CHARS] + "\n...[结果过长，已截断；请缩小读取范围]"
    return text


def _assistant_message(response: LLMResponse) -> dict[str, Any]:
    return {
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
            response = provider.chat(messages, tools)
            toolbox.add_usage(response.usage)

            if not response.tool_calls:
                messages.append({"role": "assistant", "content": response.content or ""})
                if not nudged:
                    nudged = True
                    messages.append(
                        {
                            "role": "user",
                            "content": "仅返回文字不会被接受为完成。请继续调用提供的工具完成交付物，并以 finish_stage 结束。",
                        }
                    )
                    continue
                summary = (response.content or "模型没有调用任何工具").strip()[:1000]
                return AgentResult(
                    status="blocked",
                    summary=f"模型只返回了自然语言，没有通过工具提交交付物：{summary}",
                    handoff="未完成工具交接。",
                )

            messages.append(_assistant_message(response))
            for call in response.tool_calls:
                if call.parse_error:
                    content = toolbox.audit_rejected(call.name, call.parse_error)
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

        return AgentResult(
            status="blocked",
            summary=f"超过最大工具调用轮数（{max_turns}），未能在预算内提交 finish_stage。",
            handoff="阶段未完成，请检查模型工具调用行为或提高 MULTIJ_MAX_TURNS 后恢复运行。",
        )


def build_agent(stage_id: str) -> DeliveryAgent:
    """Factory used by the orchestrator and tests."""
    return DeliveryAgent(stage_spec(stage_id))

"""Context compaction and OpenAI tool-protocol message helpers."""

from __future__ import annotations

import json
from typing import Any

from ..providers.base import LLMResponse

MAX_TOOL_MESSAGE_CHARS = 32_000
WRITE_TOOLS = {"write_file", "write_artifact", "edit_file"}
WRITE_PRUNE_MIN_CHARS = 3_000
IMAGE_EQUIVALENT_CHARS = 1_500
COMPACT_NOTE_PREFIX = "[context-compaction]"


def _serialize_tool_result(content: Any) -> str:
    text = json.dumps(content, ensure_ascii=False, default=str)
    if len(text) > MAX_TOOL_MESSAGE_CHARS:
        return text[:MAX_TOOL_MESSAGE_CHARS] + "\n...[结果过长，已截断；请缩小读取范围]"
    return text


def _assistant_message(response: LLMResponse) -> dict[str, Any]:
    message: dict[str, Any] = {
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


def _message_char_size(message: dict[str, Any]) -> int:
    """Fast O(parts) char-budget estimator without json.dumps or counting image base64 blobs."""
    total = 24
    content = message.get("content")
    if isinstance(content, str):
        total += len(content)
    elif isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                total += len(str(block))
                continue
            btype = block.get("type")
            if btype in {"image_url", "image"}:
                total += IMAGE_EQUIVALENT_CHARS
            else:
                text = block.get("text")
                if isinstance(text, str):
                    total += len(text)
    reasoning = message.get("reasoning_content")
    if isinstance(reasoning, str):
        total += len(reasoning)
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            fn = call.get("function")
            if isinstance(fn, dict):
                name = fn.get("name")
                args = fn.get("arguments")
                total += 32 + (len(name) if isinstance(name, str) else 0) + (len(args) if isinstance(args, str) else 0)
    return total


def _history_size(messages: list[dict[str, Any]]) -> int:
    return sum(_message_char_size(message) for message in messages)


def history_size(messages: list[dict[str, Any]]) -> int:
    return _history_size(messages)


def _tool_payload(raw: Any) -> dict[str, Any] | None:
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def prune_successful_write_rounds(
    messages: list[dict[str, Any]],
    start_index: int,
    *,
    min_history_chars: int = 0,
) -> bool:
    """Replace a fully successful, write-heavy tool round with a plain system note."""
    if min_history_chars > 0 and _history_size(messages) < min_history_chars:
        return False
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
    group_chars = _message_char_size(assistant) + sum(_message_char_size(message) for message in tool_messages)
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
            return False
        if name in WRITE_TOOLS:
            content = arguments.get("content") or arguments.get("new_text") or ""
            if isinstance(content, str):
                total_written += len(content)
                if len(content) > 1200:
                    has_large_write = True
                target = arguments.get("path") or arguments.get("name") or "?"
                details.append(f"{name}({target}, {len(content)} 字符)")
            else:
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


def compact_history(
    messages: list[dict[str, Any]],
    budget: int,
    *,
    keep_recent: int = 4,
    target_ratio: float = 0.65,
) -> tuple[bool, int, int]:
    """Drop the oldest complete tool rounds in O(N) with hysteresis headroom to preserve KV prefix cache."""
    if len(messages) <= 3:
        size = _history_size(messages)
        return False, size, size
    sizes = [_message_char_size(m) for m in messages]
    before = sum(sizes)
    if before <= budget:
        return False, before, before
    prefix_size = sizes[0] + sizes[1]
    suffix = [0] * (len(messages) + 1)
    for idx in range(len(messages) - 1, -1, -1):
        suffix[idx] = suffix[idx + 1] + sizes[idx]
    target = max(1, int(budget * min(1.0, max(0.3, target_ratio))))
    candidates = [i for i in range(2, len(messages)) if messages[i].get("role") != "tool"]
    chosen: int | None = None
    for cut in candidates:
        if prefix_size + suffix[cut] <= target:
            chosen = cut
            break
    if chosen is None:
        for cut in candidates:
            if prefix_size + suffix[cut] <= budget:
                chosen = cut
                break
    if chosen is None:
        chosen = candidates[-1] if candidates else None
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

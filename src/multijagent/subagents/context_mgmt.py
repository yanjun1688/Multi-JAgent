"""DSH-inspired token-metered context management for Multi-JAgent.

Adapted (not copied) from the DeepSeek Harness context subsystem:

* ``TokenMeter``: use the provider-reported prompt token count as an anchor and
  re-price only the heuristic delta since that anchor.
* ``compaction-basic``: trigger on ``min(W * thresholdRatio, W - O - headroom)``
  token pressure, keep a recent tail within a token budget, and replace the
  oldest balanced span with a model-written ``<compacted-summary>`` checkpoint.
* ``compaction-tool-result-pruner``: before asking the model for a summary,
  deterministically prune oversized tool-result text to a head + marker + tail.
* ``session``: originals stay available in an append-only archive; only the
  derived model-visible surface is replaced.

The old character-budget helpers in ``compaction.py`` are intentionally left
untouched for backward compatibility.  Runtime code uses this module.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from dataclasses import dataclass
from typing import Any

from .telemetry import _estimate_tokens

TOOL_PRUNE_MARKER = "\n\n[... tool result middle pruned ...]\n\n"
IMAGE_TOKEN_ESTIMATE = 1024
MESSAGE_FRAME_TOKENS = 4

CHECKPOINT_PREAMBLE = (
    "This is an automatically generated checkpoint condensing an earlier span of the conversation "
    "to free up context. Treat the captured context as established background and build on it "
    "without restating it. Continue the task directly from the messages that follow, without "
    "acknowledging this checkpoint."
)

# The official DSH compaction instruction (dsh-compaction-basic README, "压缩指令").
COMPACTION_INSTRUCTION = """You are performing a CONTEXT CHECKPOINT COMPACTION. Create a handoff summary for another LLM that will resume the task.

Include:
- Current progress and key decisions made
- Important context, constraints, or user preferences
- What remains to be done (clear next steps)
- Any critical data, examples, or references needed to continue

Be concise, structured, and focused on helping the next LLM seamlessly continue the work.

- Output only the checkpoint text: do not call any tool.
- If the conversation contains an earlier <compacted-summary> block, preserve facts that are still true and merge newer information into this summary instead of copying it forward.
"""


@dataclass(frozen=True)
class ContextPolicy:
    """Resolved per-route token policy (the Python-side analogue of DSH config)."""

    context_window: int
    output_reserve: int
    headroom_tokens: int = 65_536
    threshold_ratio: float = 0.8
    retain_ratio: float = 0.16
    tool_prune_threshold_chars: int = 8192
    tool_prune_head_chars: int = 4096
    tool_prune_tail_chars: int = 1024
    compaction_retries: int = 1
    overflow_retries: int = 1
    enabled: bool = True

    def __post_init__(self) -> None:
        if not self.enabled:
            return
        if self.context_window <= 0:
            raise ValueError("context_window_tokens 必须为正整数")
        if self.output_reserve < 0 or self.headroom_tokens < 0:
            raise ValueError("output reserve / headroom tokens 不能为负")
        if not (0 < self.threshold_ratio <= 1):
            raise ValueError("context_threshold_ratio 必须在 (0, 1] 内")
        if not (0 < self.retain_ratio < self.threshold_ratio):
            raise ValueError("context_retain_ratio 必须大于 0 且小于 threshold_ratio")
        if self.tool_prune_tail_chars + self.tool_prune_head_chars + len(TOOL_PRUNE_MARKER) > self.tool_prune_threshold_chars:
            raise ValueError("工具结果修剪的 head + marker + tail 必须不大于 thresholdChars")
        if self.retain_tokens >= self.threshold_tokens:
            raise ValueError(
                "上下文保留预算必须小于触发阈值；请增大 context_window_tokens 或调整 headroom/threshold"
            )

    @property
    def threshold_tokens(self) -> int:
        if not self.enabled:
            return 0
        window_cap = self.context_window - self.output_reserve - self.headroom_tokens
        min_healthy_cap = math.floor(self.context_window * 0.6)
        if window_cap < math.floor(self.context_window * 0.5):
            window_cap = min_healthy_cap
        return max(1, min(math.floor(self.context_window * self.threshold_ratio), window_cap))

    @property
    def retain_tokens(self) -> int:
        if not self.enabled:
            return 0
        budget = int(max(0, self.context_window - self.output_reserve) * self.retain_ratio)
        return max(1, min(budget, self.threshold_tokens - 1))

    @classmethod
    def from_settings(cls, settings: Any) -> ContextPolicy:
        return cls(
            context_window=int(settings.context_window_tokens),
            output_reserve=int(settings.max_output_tokens),
            headroom_tokens=int(settings.context_headroom_tokens),
            threshold_ratio=float(settings.context_threshold_ratio),
            retain_ratio=float(settings.context_retain_ratio),
            tool_prune_threshold_chars=int(settings.context_tool_prune_threshold_chars),
            tool_prune_head_chars=int(settings.context_tool_prune_head_chars),
            tool_prune_tail_chars=int(settings.context_tool_prune_tail_chars),
            compaction_retries=int(settings.context_compaction_retries),
            overflow_retries=int(settings.context_overflow_retries),
            enabled=bool(settings.context_compaction_enabled),
        )


def estimate_message_tokens(message: dict[str, Any]) -> int:
    """Heuristic request-pressure estimate for one model-visible message.

    Unlike the legacy ``history_size`` it never counts image base64 bytes as
    text: each image occurrence gets a fixed ``IMAGE_TOKEN_ESTIMATE`` instead.
    """
    content = message.get("content")
    tokens = 0
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                tokens += _estimate_tokens(str(block.get("text") or ""))
            elif kind in {"image_url", "input_image", "image"}:
                tokens += IMAGE_TOKEN_ESTIMATE
            else:
                tokens += _estimate_tokens(json.dumps(block, ensure_ascii=False))
    else:
        tokens += _estimate_tokens(str(content or ""))
    if message.get("tool_calls"):
        tokens += _estimate_tokens(json.dumps(message["tool_calls"], ensure_ascii=False))
    if message.get("reasoning_content"):
        tokens += _estimate_tokens(str(message["reasoning_content"]))
    return max(1, tokens + MESSAGE_FRAME_TOKENS)


def estimate_tools_tokens(tools: list[dict[str, Any]] | None) -> int:
    if not tools:
        return 0
    return sum(_estimate_tokens(json.dumps(tool, ensure_ascii=False)) + 6 for tool in tools)


def _tools_fingerprint(tools: list[dict[str, Any]] | None) -> str:
    raw = json.dumps(tools or [], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class ContextMeasurement:
    tokens: int
    heuristic_tokens: int
    anchored: bool
    threshold_tokens: int
    retain_tokens: int


class ContextMeter:
    """One estimator for every context decision.

    Uses the last provider-reported prompt size as an anchor (including tools)
    and re-prices only the heuristic change to the messages since then.
    Falls back to a full heuristic estimate when no anchor or no same-shape
    tool schema exists.
    """

    def __init__(self, policy: ContextPolicy) -> None:
        self.policy = policy
        self._lock = threading.Lock()
        self._anchors: dict[str, tuple[int, int, str]] = {}

    def heuristic_message_tokens(self, messages: list[dict[str, Any]]) -> int:
        return sum(estimate_message_tokens(message) for message in messages)

    def measure(self, agent_id: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> ContextMeasurement:
        message_tokens = self.heuristic_message_tokens(messages)
        tools_tokens = estimate_tools_tokens(tools)
        tools_sig = _tools_fingerprint(tools)
        with self._lock:
            anchor = self._anchors.get(agent_id)
        if anchor is not None and anchor[2] == tools_sig:
            pressure = anchor[0] + (message_tokens - anchor[1])
            anchored = True
        else:
            pressure = message_tokens + tools_tokens
            anchored = False
        return ContextMeasurement(
            tokens=max(0, int(pressure)),
            heuristic_tokens=message_tokens + tools_tokens,
            anchored=anchored,
            threshold_tokens=self.policy.threshold_tokens,
            retain_tokens=self.policy.retain_tokens,
        )

    def invalidate(self, agent_id: str) -> None:
        with self._lock:
            self._anchors.pop(agent_id, None)

    def record_usage(self, agent_id: str, prompt_tokens: int, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> None:
        if prompt_tokens <= 0:
            return
        with self._lock:
            self._anchors[agent_id] = (
                int(prompt_tokens),
                self.heuristic_message_tokens(messages),
                _tools_fingerprint(tools),
            )


def prune_tool_results(messages: list[dict[str, Any]], policy: ContextPolicy) -> list[dict[str, Any]]:
    """Deterministically replace over-budget tool-result text with head + marker + tail.

    Returns the original text records (for the append-only compaction archive).
    Only called after the pressure trigger has been reached.
    """
    if not policy.enabled:
        return []
    records: list[dict[str, Any]] = []
    threshold = policy.tool_prune_threshold_chars
    for index, message in enumerate(messages):
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        if not isinstance(content, str) or len(content) <= threshold:
            continue
        head = content[: policy.tool_prune_head_chars]
        tail = content[-policy.tool_prune_tail_chars :] if policy.tool_prune_tail_chars else ""
        replacement = head + TOOL_PRUNE_MARKER + tail
        if len(replacement) >= len(content):
            continue
        records.append(
            {
                "index": index,
                "tool_call_id": message.get("tool_call_id"),
                "name": message.get("name"),
                "before_chars": len(content),
                "after_chars": len(replacement),
                "original": content,
            }
        )
        message["content"] = replacement
    return records


def select_summary_cut(messages: list[dict[str, Any]], retain_tokens: int) -> int | None:
    """Return the earliest balanced cut whose suffix fits the retained-tail budget.

    ``messages[0]`` (system) is never included.  Cuts are only made before a
    non-tool role, so an assistant ``tool_calls`` message is never separated
    from its following tool results.  If even the last balanced tail exceeds
    the budget, it is kept anyway (it is the smallest indivisible suffix).
    """
    if len(messages) <= 2:
        return None
    candidates = [i for i in range(2, len(messages)) if messages[i].get("role") != "tool"]
    if not candidates:
        return None
    suffix = [0] * (len(messages) + 1)
    for i in range(len(messages) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + estimate_message_tokens(messages[i])
    for cut in candidates:
        if suffix[cut] <= retain_tokens:
            return cut
    return candidates[-1]


def build_summary_request(messages: list[dict[str, Any]], cut: int) -> list[dict[str, Any]]:
    """The auxiliary summarization prompt: replayed prefix + the frozen instruction.

    Replaying the exact prefix keeps the provider's warm KV prefix usable up
    to the trailing instruction (the same cache-conscious trick DSH uses).
    """
    return [*messages[:cut], {"role": "user", "content": COMPACTION_INSTRUCTION}]


def select_overflow_cut(messages: list[dict[str, Any]], input_budget_tokens: int) -> int | None:
    """Pick the largest balanced head whose summarization request still fits.

    Overflow recovery must not send the same oversized prefix to the summary
    model again.  We therefore pick the longest non-tool-boundary prefix that
    fits the summarizer's input budget; the remaining suffix is kept verbatim.
    """
    if len(messages) <= 2:
        return None
    candidates = [i for i in range(2, len(messages)) if messages[i].get("role") != "tool"]
    if not candidates:
        return None
    instruction_tokens = estimate_message_tokens({"role": "user", "content": COMPACTION_INSTRUCTION})
    prefix = [0] * (len(messages) + 1)
    for i in range(1, len(messages) + 1):
        prefix[i] = prefix[i - 1] + estimate_message_tokens(messages[i - 1])
    affordable = [cut for cut in candidates if prefix[cut] + instruction_tokens <= input_budget_tokens]
    return affordable[-1] if affordable else None


def checkpoint_content(summary: str) -> str:
    return f"{CHECKPOINT_PREAMBLE}\n\n<compacted-summary>\n{summary.strip()}\n</compacted-summary>"


def apply_summary(messages: list[dict[str, Any]], cut: int, summary: str) -> list[dict[str, Any]]:
    """Replace ``messages[1:cut]`` with one DSH-style compacted summary user message."""
    return [messages[0], {"role": "user", "content": checkpoint_content(summary)}, *messages[cut:]]

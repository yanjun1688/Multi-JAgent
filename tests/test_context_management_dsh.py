"""Tests for the DSH-inspired token-metered context management.

These cover the new path used by ``SubAgentRuntime.run_loop``: usage-anchored
measurement, head/tail tool-result pruning, summary checkpoints, and context
window overflow recovery.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from multijagent.models import TaskBrief
from multijagent.providers.base import ContextWindowExceeded, LLMProvider, LLMResponse
from multijagent.providers.openai_compat import OpenAICompatibleProvider
from multijagent.service import RunService
from multijagent.storage import Workspace
from multijagent.subagents.context_mgmt import (
    COMPACTION_INSTRUCTION,
    TOOL_PRUNE_MARKER,
    ContextMeter,
    ContextPolicy,
    estimate_message_tokens,
    estimate_tools_tokens,
    prune_tool_results,
    select_summary_cut,
)
from multijagent.subagents.runtime import SubAgentRuntime


class _ListProvider(LLMProvider):
    """Captures chat calls and returns a fixed summary/text response."""

    def __init__(self, content: str = "handoff checkpoint") -> None:
        self.content = content
        self.calls: list[tuple[list[dict], list[dict]]] = []

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.calls.append((json.loads(json.dumps(messages)), json.loads(json.dumps(tools))))
        return LLMResponse(content=self.content, usage={"prompt_tokens": 50, "completion_tokens": 20, "cached_tokens": 0})


class _NoCallProvider(LLMProvider):
    model = "should-not-be-called"

    def __init__(self) -> None:
        self.calls = 0

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.calls += 1
        raise AssertionError("summarizer must not be called when pruning is enough")


def _make_runtime(settings, tmp_path: Path):
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="DSH context test", description="验证 DSH 风格上下文压缩与预算。"))
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    events: list[tuple[str, str, str | None, dict | None]] = []
    runtime = SubAgentRuntime(
        settings=settings,
        db=service.db,
        artifacts=service.artifacts,
        workspace=Workspace(ws_dir),
        test_runner=None,  # type: ignore[arg-type]
        deployment_manager=None,  # type: ignore[arg-type]
        run_id=run["id"],
        provider_factory=lambda _model=None: _NoCallProvider(),
        emit=lambda et, msg, aid, data: events.append((et, msg, aid, data)),
    )
    return runtime, events, service, run


def test_context_policy_math_and_token_estimator_ignores_image_base64(tmp_path: Path) -> None:
    policy = ContextPolicy(
        context_window=100_000,
        output_reserve=10_000,
        headroom_tokens=20_000,
        threshold_ratio=0.8,
        retain_ratio=0.16,
    )
    assert policy.threshold_tokens == min(80_000, 70_000)
    assert policy.retain_tokens == int((100_000 - 10_000) * 0.16)

    giant_base64 = "A" * 500_000
    msg = {
        "role": "user",
        "content": [
            {"type": "text", "text": "look at this"},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{giant_base64}"}},
        ],
    }
    tokens = estimate_message_tokens(msg)
    assert tokens < 2_000, "image base64 must not be counted as text tokens"
    assert tokens > estimate_message_tokens({"role": "user", "content": "look at this"})


def test_context_meter_uses_usage_anchor_and_reprices_delta() -> None:
    policy = ContextPolicy(context_window=10_000, output_reserve=1_000, headroom_tokens=2_000, retain_ratio=0.16)
    meter = ContextMeter(policy)
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hello"}]
    tools = [{"type": "function", "function": {"name": "read_file", "description": "read a file"}}]

    before = meter.measure("main-agent", messages, tools)
    assert before.anchored is False
    assert before.tokens == before.heuristic_tokens == estimate_message_tokens(messages[0]) + estimate_message_tokens(messages[1]) + estimate_tools_tokens(tools)

    meter.record_usage("main-agent", 1234, messages, tools)
    anchored = meter.measure("main-agent", messages, tools)
    assert anchored.anchored is True
    assert anchored.tokens == 1234

    messages.append({"role": "assistant", "content": "new answer " * 50})
    grown = meter.measure("main-agent", messages, tools)
    assert grown.anchored is True
    assert grown.tokens == 1234 + estimate_message_tokens(messages[-1])

    # Changing the tool schema invalidates the anchor → full heuristic re-estimate.
    changed_tools = [*tools, {"type": "function", "function": {"name": "write_file", "description": "write"}}]
    assert meter.measure("main-agent", messages, changed_tools).anchored is False


def test_tool_result_pruner_is_head_tail_only(tmp_path: Path) -> None:
    policy = ContextPolicy(context_window=4_000, output_reserve=1_000, headroom_tokens=1_000)
    original = "HEAD" + ("x" * 20_000) + "TAIL"
    messages = [
        {"role": "system", "content": "S" * 400},
        {"role": "user", "content": "U" * 400},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": original},
    ]
    records = prune_tool_results(messages, policy)
    assert len(records) == 1
    changed = messages[3]["content"]
    assert len(changed) <= policy.tool_prune_threshold_chars
    assert changed.startswith("HEAD") and changed.endswith("TAIL")
    assert TOOL_PRUNE_MARKER in changed
    assert records[0]["original"] == original
    assert messages[0]["content"] == "S" * 400

    # Values under threshold are untouched.
    small = [{"role": "tool", "tool_call_id": "c1", "content": "x" * 100}]
    assert prune_tool_results(small, policy) == []
    assert small[0]["content"] == "x" * 100


def test_summary_cut_keeps_tool_groups_and_recent_tail() -> None:
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "A" * 4000},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "B" * 4000},
        {"role": "assistant", "content": "recent answer"},
    ]
    retain = estimate_message_tokens(messages[4]) + 20
    cut = select_summary_cut(messages, retain)
    assert cut == 4, "the whole tool round should stay in the retained tail"
    assert messages[cut]["role"] != "tool"


def test_prepare_context_prunes_huge_tool_result_without_summarizer(make_settings, tmp_path: Path) -> None:
    cfg = make_settings(
        context_window_tokens=4_000,
        max_output_tokens=1_000,
        context_headroom_tokens=1_000,
    )
    runtime, events, _service, _run = _make_runtime(cfg, tmp_path)
    huge = "x" * 20_000
    messages = [
        {"role": "system", "content": "S" * 400},
        {"role": "user", "content": "U" * 400},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": huge},
    ]
    provider = _NoCallProvider()
    runtime._prepare_context_before_call(
        agent_id="main-agent",
        agent_label="主 Agent",
        messages=messages,
        tools=[],
        provider=provider,
        is_subagent=False,
    )
    assert provider.calls == 0, "pruning alone should have brought pressure below threshold"
    assert TOOL_PRUNE_MARKER in messages[3]["content"]
    assert len(messages[3]["content"]) <= cfg.context_tool_prune_threshold_chars
    assert messages[3]["content"].startswith("x" * 100)
    assert messages[3]["content"].endswith("x" * 100)
    ctx_events = [e for e in events if e[0] == "context_compacted"]
    assert [e[3]["phase"] for e in ctx_events] == ["tool_prune"]
    archive = Path(ctx_events[0][3]["archive"])
    assert archive.is_file()
    archived = json.loads(archive.read_text(encoding="utf-8"))
    assert archived["records"][0]["original"] == huge


def test_prepare_context_summarizes_old_span_and_archives(make_settings, tmp_path: Path) -> None:
    cfg = make_settings(
        context_window_tokens=4_000,
        max_output_tokens=1_000,
        context_headroom_tokens=1_000,
        context_retain_ratio=0.25,
    )
    runtime, events, service, run = _make_runtime(cfg, tmp_path)
    messages = [
        {"role": "system", "content": "S" * 800},
        {"role": "user", "content": "A" * 4_000},
        {"role": "assistant", "content": "B" * 4_000},
        {"role": "user", "content": "C" * 400},
        {"role": "assistant", "content": "D" * 200},
    ]
    original = json.loads(json.dumps(messages))
    provider = _ListProvider("handoff checkpoint")
    runtime._prepare_context_before_call(
        agent_id="main-agent",
        agent_label="主 Agent",
        messages=messages,
        tools=[],
        provider=provider,
        is_subagent=False,
    )
    assert len(provider.calls) == 1
    sent_messages, sent_tools = provider.calls[0]
    assert sent_tools == []
    assert sent_messages[:-1] == original[:3]
    assert sent_messages[-1]["content"] == COMPACTION_INSTRUCTION
    assert len(messages) == 4
    assert messages[0] == original[0]
    assert messages[1]["role"] == "user"
    assert "<compacted-summary>" in messages[1]["content"]
    assert "handoff checkpoint" in messages[1]["content"]
    assert messages[2:] == original[3:]
    ctx_events = [e for e in events if e[0] == "context_compacted"]
    assert [e[3]["phase"] for e in ctx_events] == ["summary"]
    assert ctx_events[0][3]["before_tokens"] > ctx_events[0][3]["after_tokens"]
    archive = Path(ctx_events[0][3]["archive"])
    assert archive.is_file()
    archived = json.loads(archive.read_text(encoding="utf-8"))
    assert len(archived["shadowed_messages"]) == 2
    assert archived["summary"] == "handoff checkpoint"
    assert archived["reason"] == "pressure"
    assert service.db.get_token_totals(run["id"])["total_tokens"] == 70


def test_run_loop_recovers_from_context_window_overflow(make_settings, tmp_path: Path) -> None:
    cfg = make_settings(
        context_window_tokens=8_000,
        max_output_tokens=1_000,
        context_headroom_tokens=1_000,
    )
    runtime, events, _service, _run = _make_runtime(cfg, tmp_path)

    class _OverflowProvider(LLMProvider):
        model = "overflow-test"

        def __init__(self) -> None:
            self.normal_calls = 0
            self.summary_calls = 0

        def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
            last = str(messages[-1].get("content") or "")
            if COMPACTION_INSTRUCTION in last:
                self.summary_calls += 1
                return LLMResponse(content="condensed state", usage={"prompt_tokens": 40, "completion_tokens": 10})
            self.normal_calls += 1
            if self.normal_calls == 1:
                raise ContextWindowExceeded("maximum context length exceeded")
            return LLMResponse(content="recovered answer", usage={"prompt_tokens": 500, "completion_tokens": 10})

    provider = _OverflowProvider()
    messages = [
        {"role": "system", "content": "S" * 800},
        {"role": "user", "content": "A" * 4_000},
        {"role": "assistant", "content": "B" * 4_000},
        {"role": "user", "content": "C" * 400},
        {"role": "assistant", "content": "D" * 200},
    ]
    executor = SimpleNamespace(schemas=lambda: [], files_changed=[], artifacts_written=[])
    terminal, turns = runtime.run_loop(
        agent_id="main-agent",
        agent_label="主 Agent",
        messages=messages,
        executor=executor,
        provider=provider,
        max_turns=4,
        is_subagent=False,
    )
    assert terminal["kind"] == "finish_task"
    assert terminal["final_response"] == "recovered answer"
    assert turns == 1
    assert provider.normal_calls == 2
    assert provider.summary_calls == 1
    assert any(e[0] == "context_compacted" and e[3].get("reason") == "overflow" for e in events)
    assert any(e[0] == "llm_call" for e in events)
    assert messages[-1]["content"] == "recovered answer"


def test_http_context_overflow_is_classified() -> None:
    response = httpx.Response(
        400,
        text='{"error": {"code": "context_length_exceeded", "message": "This model maximum context length is 8192 tokens"}}',
    )
    error = OpenAICompatibleProvider._http_error(response)
    assert isinstance(error, ContextWindowExceeded)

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
    llm_event = next(e for e in events if e[0] == "llm_call")
    assert llm_event[3]["turn_index"] == 1
    assert llm_event[3]["step_in_turn"] == 1
    assert llm_event[3]["context_window_tokens"] == 8000
    assert llm_event[3]["context_threshold_tokens"] == 6000
    assert llm_event[3]["context_retain_tokens"] == 1120
    snapshot = json.loads((runtime._snapshot_dir / "1.json").read_text(encoding="utf-8"))
    assert snapshot["turn_index"] == 1
    assert snapshot["step_in_turn"] == 1
    assert snapshot["context_window_tokens"] == 8000
    assert snapshot["context_threshold_tokens"] == 6000
    assert messages[-1]["content"] == "recovered answer"


def test_http_context_overflow_is_classified() -> None:
    response = httpx.Response(
        400,
        text='{"error": {"code": "context_length_exceeded", "message": "This model maximum context length is 8192 tokens"}}',
    )
    error = OpenAICompatibleProvider._http_error(response)
    assert isinstance(error, ContextWindowExceeded)


def test_run_loop_increments_turn_index_across_invocations(make_settings, tmp_path: Path) -> None:
    class _PlainProvider(LLMProvider):
        def __init__(self) -> None:
            self.n = 0

        def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
            self.n += 1
            return LLMResponse(content=f"answer {self.n}", usage={"prompt_tokens": 100, "completion_tokens": 10})

    runtime, events, _service, _run = _make_runtime(make_settings(), tmp_path)
    executor = SimpleNamespace(schemas=lambda: [], files_changed=[], artifacts_written=[])
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "first task"}]
    provider = _PlainProvider()
    runtime.run_loop(
        agent_id="main-agent",
        agent_label="主 Agent",
        messages=messages,
        executor=executor,
        provider=provider,
        max_turns=4,
        is_subagent=False,
    )
    first = [e[3] for e in events if e[0] == "llm_call"][-1]
    assert (first["turn_index"], first["step_in_turn"]) == (1, 1)

    # A follow-up is a new outer turn: the counter increments, its step counter resets.
    messages.append({"role": "user", "content": "follow-up task"})
    runtime.run_loop(
        agent_id="main-agent",
        agent_label="主 Agent",
        messages=messages,
        executor=executor,
        provider=provider,
        max_turns=4,
        is_subagent=False,
    )
    second = [e[3] for e in events if e[0] == "llm_call"][-1]
    assert (second["turn_index"], second["step_in_turn"]) == (2, 1)
    assert second["turn"] == 1  # legacy alias for step_in_turn
    assert "第 2 轮 · 第 1 步模型调用" in [e[1] for e in events if e[0] == "llm_call"][-1]


def test_usage_analytics_counts_compaction_summary_usage(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="摘要调用用量测试", description="验证压缩摘要的 token、费用和缓存统计进入用量账本。"))
    rid = run["id"]
    service.db.add_event(
        rid,
        "llm_call",
        "普通调用",
        data={
            "prompt_tokens": 1000,
            "cached_tokens": 400,
            "completion_tokens": 100,
            "cost_usd": 0.001,
            "cost_cny": 0.00725,
            "cached_savings_usd": 0.00042,
        },
    )
    service.db.add_tokens(rid, 1000, 100)
    service.db.add_event(
        rid,
        "context_compacted",
        "摘要调用",
        data={
            "phase": "summary",
            "summary_model": run["model"],
            "usage": {
                "prompt_tokens": 200,
                "cached_tokens": 100,
                "completion_tokens": 50,
                "cost_usd": 0.0002,
                "cost_cny": 0.00145,
                "cached_savings_usd": 0.00001,
            },
        },
    )
    service.db.add_tokens(rid, 200, 50)

    usage = service.get_usage_analytics()
    assert usage["total_tokens"] == 1350
    assert usage["total_cost_usd"] == 0.0012
    assert usage["total_cost_cny"] == 0.0087
    assert usage["total_cached_savings_usd"] == round(0.00042 + 0.00001, 4)
    assert usage["avg_cache_hit_pct"] == 41.7  # 500 cached / 1200 prompt, not just the normal call
    model_row = next(item for item in usage["by_model"] if item["model"] == run["model"])
    assert model_row["calls"] == 2
    assert model_row["tokens"] == 1350
    assert model_row["avg_cache_hit_pct"] == 41.7


def _write_snapshot(service, run_id: str, step: int, messages: list[dict], **overrides) -> None:
    snap_dir = service.settings.runs_dir / run_id / "runtime" / "llm_calls"
    snap_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "step": step,
        "agent_id": "main-agent",
        "agent_label": "主 Agent",
        "model": "deepseek-flash",
        "system_hash": "sys-a",
        "tools_hash": "tools-a",
        "prompt_tokens": 1000,
        "cached_tokens": 800,
        "cache_hit_rate": 0.8,
        "messages": messages,
        "system_messages": [],
        "tools": [],
    }
    payload.update(overrides)
    (snap_dir / f"{step}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_cache_attribution_handles_appended_system_note_truthfully(make_settings) -> None:
    service = RunService(make_settings())
    run = service.create_run(TaskBrief(title="缓存归因文案测试", description="验证追加系统提醒不会被误称为系统提示词未变。"))
    old_messages = [
        {"index": 1, "role": "system", "hash": "h1"},
        {"index": 2, "role": "user", "hash": "u1"},
    ]
    _write_snapshot(service, run["id"], 1, old_messages, prompt_tokens=1000, cached_tokens=800, cache_hit_rate=0.8)
    # Same old prefix, appended tail system reminder. Hit rate dips slightly (0.8 -> 0.7) but the prefix is fully reused.
    _write_snapshot(
        service,
        run["id"],
        2,
        [*old_messages, {"index": 3, "role": "system", "hash": "reminder"}],
        system_hash="sys-b",
        prompt_tokens=1143,
        cached_tokens=800,
        cache_hit_rate=0.7,
    )
    snap = service.get_context_snapshot(run["id"], 2)
    assert snap["prefix_fully_reused"] is True
    assert snap["attribution"]["kind"] == "cache_hit"
    assert "系统消息追加" in snap["attribution"]["detail"]
    assert "系统提示词与工具声明未变" not in snap["attribution"]["detail"]


def test_cache_attribution_counts_prefix_change_even_below_old_drop_threshold(make_settings) -> None:
    service = RunService(make_settings())
    run = service.create_run(TaskBrief(title="缓存归因前缀测试", description="验证前缀已变时即使命中率降幅不足 15 个百分点也不会被谎报为完全命中。"))
    _write_snapshot(
        service,
        run["id"],
        1,
        [{"index": 1, "role": "system", "hash": "h1"}, {"index": 2, "role": "user", "hash": "u1"}],
        prompt_tokens=1000,
        cached_tokens=800,
        cache_hit_rate=0.8,
    )
    _write_snapshot(
        service,
        run["id"],
        2,
        [{"index": 1, "role": "system", "hash": "h1"}, {"index": 2, "role": "user", "hash": "u-CHANGED"}],
        prompt_tokens=1000,
        cached_tokens=700,
        cache_hit_rate=0.7,
    )
    snap = service.get_context_snapshot(run["id"], 2)
    assert snap["prefix_fully_reused"] is False
    assert snap["attribution"]["kind"] == "cache_break"

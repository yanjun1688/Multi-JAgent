from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from multijagent.models import TaskBrief
from multijagent.providers.base import LLMProvider, LLMResponse, ToolCall
from multijagent.service import RunService
from multijagent.subagents import SubAgentOrchestrator


def _make_orchestrator(settings, provider: LLMProvider) -> tuple[RunService, Any, SubAgentOrchestrator, str]:
    service = RunService(settings)
    brief = TaskBrief(title="DSH 上下文事件日志测试", description="验证 Event Log、surfaceOp、In-History 摘要与 Spill Store。")
    run_id = f"run-dsh-{time.time_ns()}"
    service.db.create_run(
        run_id=run_id,
        brief=brief,
        provider="mock",
        model="mock-1",
        workspace_path=str(settings.runs_dir / run_id / "workspace"),
    )
    orch = SubAgentOrchestrator(
        settings=settings,
        db=service.db,
        artifacts=service.artifacts,
        provider_factory=lambda _m=None: provider,
    )
    return service, service.db, orch, run_id


# ---------------------------------------------------------------------------
# 1. ContextEventLog append-only & surfaceOp replay tests
# ---------------------------------------------------------------------------


def test_context_event_log_append_only_and_disk_reload(tmp_path: Path) -> None:
    from multijagent.subagents.context_event_log import ContextEventLog

    log_path = tmp_path / "main-agent.jsonl"
    log = ContextEventLog(log_path)

    m0 = {"role": "system", "content": "system prompt"}
    m1 = {"role": "user", "content": "hello"}
    m2 = {"role": "assistant", "content": "hi there"}
    log.append_message(m0)
    log.append_message(m1)
    log.append_message(m2)

    assert log.replay_surface() == [m0, m1, m2]
    assert len(log.all_events()) == 3

    # Reload from disk
    reloaded = ContextEventLog(log_path)
    assert reloaded.replay_surface() == [m0, m1, m2]
    assert [e.seq for e in reloaded.all_events()] == [1, 2, 3]


def test_context_event_log_compaction_lifecycle_and_surface_op_replace(tmp_path: Path) -> None:
    from multijagent.subagents.context_event_log import ContextEventLog

    log_path = tmp_path / "agent.jsonl"
    log = ContextEventLog(log_path)

    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "turn 1"},
        {"role": "assistant", "content": "resp 1"},
        {"role": "user", "content": "turn 2"},
        {"role": "assistant", "content": "resp 2"},
    ]
    for m in msgs:
        log.append_message(m)

    line_count_before = len(log_path.read_text(encoding="utf-8").splitlines())

    # Failed compaction (no summary) must NOT alter replay_surface()
    log.append("compaction/start", {"compaction_id": "cmp-fail", "cut_index": 3})
    log.append("compaction/end", {"compaction_id": "cmp-fail", "ok": False, "error": "empty"})
    assert log.replay_surface() == msgs

    # Successful compaction replacing messages[1:3] with checkpoint
    checkpoint = {"role": "user", "content": "<compacted-summary>done 1</compacted-summary>"}
    log.append("compaction/start", {"compaction_id": "cmp-ok", "cut_index": 3})
    log.append(
        "compaction/summary",
        {"compaction_id": "cmp-ok", "summary": "done 1"},
        surface_op={"op": "replace", "span": [1, 3], "messages": [checkpoint]},
    )
    log.append("compaction/end", {"compaction_id": "cmp-ok", "ok": True})

    expected = [msgs[0], checkpoint, msgs[3], msgs[4]]
    assert log.replay_surface() == expected

    # Append-only invariant: file only grew, original messages still in all_events()
    line_count_after = len(log_path.read_text(encoding="utf-8").splitlines())
    assert line_count_after > line_count_before
    orig_msgs = [e.data["message"] for e in log.list_events({"message"})]
    assert orig_msgs == msgs

    # New message after compaction + replace_at + full replace
    m5 = {"role": "tool", "tool_call_id": "t1", "name": "read_file", "content": "huge"}
    log.append_message(m5)
    assert log.replay_surface() == [*expected, m5]

    pruned_m5 = {"role": "tool", "tool_call_id": "t1", "name": "read_file", "content": "pruned"}
    log.append(
        "compaction/summary",
        {"compaction_id": "cmp-prune"},
        surface_op={"op": "replace_at", "index": 4, "message": pruned_m5},
    )
    assert log.replay_surface() == [*expected, pruned_m5]

    # Disk reload preserves everything
    reloaded = ContextEventLog(log_path)
    assert reloaded.replay_surface() == [*expected, pruned_m5]


def test_context_event_log_sync_messages_idempotent(tmp_path: Path) -> None:
    from multijagent.subagents.context_event_log import ContextEventLog

    log = ContextEventLog(tmp_path / "sync.jsonl")
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "u1"}]
    assert log.sync_messages(msgs) == 2
    assert log.sync_messages(msgs) == 0
    msgs.append({"role": "assistant", "content": "a1"})
    assert log.sync_messages(msgs) == 1
    assert log.replay_surface() == msgs


# ---------------------------------------------------------------------------
# 2. In-History prefix-reusing compaction integration test
# ---------------------------------------------------------------------------


def test_in_history_compaction_reuses_warm_prefix_and_persists_event_log(settings) -> None:
    tight = settings.with_overrides(
        context_window_tokens=1600,
        max_output_tokens=200,
        context_headroom_tokens=100,
        context_threshold_ratio=0.5,
        context_retain_ratio=0.15,
        context_tool_prune_threshold_chars=8192,
        context_tool_prune_head_chars=4096,
        context_tool_prune_tail_chars=1024,
    )

    class _InHistoryCompactProvider(LLMProvider):
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self.step = 0
            self.compaction_requests: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
            self.last_normal_messages_before_compact: list[dict[str, Any]] | None = None
            self.last_normal_tools: list[dict[str, Any]] | None = None

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            # Detect compaction summary request by trailing COMPACTION_INSTRUCTION
            last_content = str(messages[-1].get("content") or "") if messages else ""
            if "CONTEXT CHECKPOINT COMPACTION" in last_content:
                self.compaction_requests.append(([dict(m) for m in messages], list(tools)))
                return LLMResponse(
                    content="已读取并分析阶段一数据，下一步调用 finish_task 汇总。",
                    usage={"prompt_tokens": 300, "completion_tokens": 30, "cached_tokens": 250},
                )

            with self._lock:
                cur = self.step
                self.step += 1

            self.last_normal_messages_before_compact = [dict(m) for m in messages]
            self.last_normal_tools = list(tools)

            if cur < 3:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id=f"lf-{cur}",
                            name="list_files",
                            arguments={},
                        )
                    ],
                    # Report growing prompt_tokens so ContextMeter crosses threshold_tokens (~800)
                    usage={"prompt_tokens": 350 + cur * 260, "completion_tokens": 25, "cached_tokens": 200},
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="fin-1",
                        name="finish_task",
                        arguments={"summary": "In-History 压缩验证完成", "final_response": "已完成。"},
                    )
                ],
                usage={"prompt_tokens": 420, "completion_tokens": 20, "cached_tokens": 300},
            )

    provider = _InHistoryCompactProvider()
    _svc, _db, orch, run_id = _make_orchestrator(tight, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed", res.get("error")
    assert len(provider.compaction_requests) >= 1

    req_msgs, req_tools = provider.compaction_requests[0]
    assert provider.last_normal_tools is not None
    assert req_tools == provider.last_normal_tools
    assert len(req_msgs) >= 3
    assert req_msgs[0]["role"] == "system"

    # Verify JSONL context event log contains compaction/start, compaction/summary (surfaceOp replace), compaction/end
    log_path = tight.runs_dir / run_id / "runtime" / "context_events" / "main-agent.jsonl"
    assert log_path.exists()
    from multijagent.subagents.context_event_log import ContextEventLog

    reloaded = ContextEventLog(log_path)
    events = reloaded.all_events()
    types = [e.type for e in events]
    assert "compaction/start" in types
    assert "compaction/summary" in types
    assert "compaction/end" in types

    summary_evts = [e for e in events if e.type == "compaction/summary"]
    assert summary_evts[0].surface_op is not None
    assert summary_evts[0].surface_op.get("op") == "replace"
    end_evts = [e for e in events if e.type == "compaction/end"]
    assert end_evts[0].data.get("ok") is True

    # Prefix before COMPACTION_INSTRUCTION in req_msgs must match the logged messages[:cut] byte-for-byte
    cut = int(summary_evts[0].data["cut_index"])
    orig_msgs = [e.data["message"] for e in events if e.type == "message"]
    assert json.dumps(req_msgs[:-1], sort_keys=True, ensure_ascii=False) == json.dumps(
        orig_msgs[:cut], sort_keys=True, ensure_ascii=False
    )


# ---------------------------------------------------------------------------
# 3. SpillStore unit tests
# ---------------------------------------------------------------------------


def test_spill_store_threshold_read_and_traversal_guard(tmp_path: Path) -> None:
    from multijagent.subagents.spill_store import SpillStore

    store = SpillStore(tmp_path / "spills", threshold_chars=100, head_chars=25, tail_chars=15)

    small = "short output"
    r_small = store.maybe_spill(small, tool_name="read_file", tool_call_id="c1")
    assert r_small.spilled is False
    assert r_small.text == small
    assert r_small.spill_id is None

    big = ("A" * 40) + "MIDDLE_MARKER_XYZ" + ("Z" * 80)
    r_big = store.maybe_spill(big, tool_name="read_file", tool_call_id="c2")
    assert r_big.spilled is True
    assert r_big.spill_id is not None
    assert r_big.spill_id in r_big.text
    assert "read_spilled_output" in r_big.text
    assert r_big.original_chars == len(big)
    assert len(r_big.text) < len(big) + 500

    # Read exact middle slice
    slice_res = store.read(r_big.spill_id, offset=40, limit=17)
    assert slice_res["ok"] is True
    assert slice_res["content"] == "MIDDLE_MARKER_XYZ"
    assert slice_res["total_chars"] == len(big)
    assert slice_res["has_more"] is True

    # Path traversal blocked
    with pytest.raises(ValueError):
        store.read("../secret", offset=0, limit=100)


# ---------------------------------------------------------------------------
# 4. End-to-end Spill + read_spilled_output tool test
# ---------------------------------------------------------------------------


def test_end_to_end_tool_output_spill_and_read_spilled_output(settings) -> None:
    class _SpillReaderProvider(LLMProvider):
        def __init__(self) -> None:
            self.turn = 0
            self.found_secret = False

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            cur = self.turn
            self.turn += 1
            if cur == 0:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="gs1",
                            name="grep_search",
                            arguments={"pattern": "ROW_", "max_matches": 200},
                        )
                    ]
                )
            if cur == 1:
                tool_msg = [m for m in messages if m.get("role") == "tool"][-1]
                text = str(tool_msg.get("content") or "")
                assert "read_spilled_output" in text
                m = re.search(r"spill-[0-9]+-[a-f0-9]+", text)
                assert m is not None, f"spill_id missing in: {text}"
                spill_id = m.group(0)
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="rs1",
                            name="read_spilled_output",
                            arguments={"spill_id": spill_id, "offset": 20000, "limit": 16000},
                        )
                    ]
                )
            tool_msg2 = [m for m in messages if m.get("role") == "tool"][-1]
            if "MIDDLE_SECRET_TOKEN_98765" in str(tool_msg2.get("content") or ""):
                self.found_secret = True
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="fin1",
                        name="finish_task",
                        arguments={"summary": "已从 Spill 读取中段密文", "final_response": "MIDDLE_SECRET_TOKEN_98765"},
                    )
                ]
            )

    provider = _SpillReaderProvider()
    service, db, orch, run_id = _make_orchestrator(settings, provider)
    ws_dir = settings.runs_dir / run_id / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        f"ROW_{i:04d}_" + ("MIDDLE_SECRET_TOKEN_98765_" if i == 100 else "X" * 24) + ("Y" * 200)
        for i in range(200)
    ]
    (ws_dir / "huge.txt").write_text("\n".join(lines), encoding="utf-8")

    res = orch.run(run_id)
    assert res["status"] == "completed", res.get("error")
    assert provider.found_secret is True
    events = (db.get_run(run_id) or {}).get("events", [])
    assert any(e.get("type") == "tool_output_spilled" for e in events)


# ---------------------------------------------------------------------------
# 5. Strengthened edge-case & concurrency tests
# ---------------------------------------------------------------------------


def test_overflow_recovery_persists_dsh_event_log_and_succeeds(settings) -> None:
    from multijagent.providers import ContextWindowExceeded

    tight = settings.with_overrides(
        context_window_tokens=3600,
        max_output_tokens=200,
        context_headroom_tokens=100,
        context_threshold_ratio=0.85,
        context_retain_ratio=0.15,
        context_overflow_retries=1,
    )

    class _OverflowRecoverProvider(LLMProvider):
        def __init__(self) -> None:
            self.step = 0
            self.raised_once = False

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            last_content = str(messages[-1].get("content") or "") if messages else ""
            if "CONTEXT CHECKPOINT COMPACTION" in last_content:
                return LLMResponse(
                    content="溢出恢复摘要：已完成前期文件检查，继续完成任务。",
                    usage={"prompt_tokens": 180, "completion_tokens": 25, "cached_tokens": 100},
                )
            cur = self.step
            self.step += 1
            if cur < 2:
                return LLMResponse(
                    tool_calls=[ToolCall(id=f"lf-{cur}", name="list_files", arguments={})],
                    usage={"prompt_tokens": 220, "completion_tokens": 20, "cached_tokens": 100},
                )
            if not self.raised_once:
                self.raised_once = True
                raise ContextWindowExceeded("context length exceeded")
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="fin-ovf",
                        name="finish_task",
                        arguments={"summary": "溢出恢复完成", "final_response": "已触发溢出恢复并完成。"},
                    )
                ],
                usage={"prompt_tokens": 240, "completion_tokens": 20, "cached_tokens": 150},
            )

    provider = _OverflowRecoverProvider()
    _svc, _db, orch, run_id = _make_orchestrator(tight, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed", res.get("error")
    assert provider.raised_once is True

    from multijagent.subagents.context_event_log import ContextEventLog

    log_path = tight.runs_dir / run_id / "runtime" / "context_events" / "main-agent.jsonl"
    events = ContextEventLog(log_path).all_events()
    summaries = [e for e in events if e.type == "compaction/summary"]
    assert len(summaries) >= 1
    assert summaries[0].surface_op is not None
    assert summaries[0].surface_op.get("op") == "replace"
    ends = [e for e in events if e.type == "compaction/end" and e.data.get("ok") is True]
    assert len(ends) >= 1


def test_tool_result_prune_persists_replace_at_surface_op(settings) -> None:
    tight = settings.with_overrides(
        context_window_tokens=1800,
        max_output_tokens=200,
        context_headroom_tokens=100,
        context_threshold_ratio=0.55,
        context_retain_ratio=0.15,
        context_tool_prune_threshold_chars=1200,
        context_tool_prune_head_chars=300,
        context_tool_prune_tail_chars=200,
    )

    class _PruneTriggerProvider(LLMProvider):
        def __init__(self) -> None:
            self.step = 0

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            last_content = str(messages[-1].get("content") or "") if messages else ""
            if "CONTEXT CHECKPOINT COMPACTION" in last_content:
                return LLMResponse(
                    content="已修剪并摘要。",
                    usage={"prompt_tokens": 200, "completion_tokens": 20, "cached_tokens": 100},
                )
            cur = self.step
            self.step += 1
            if cur == 0:
                return LLMResponse(
                    tool_calls=[ToolCall(id="rf-prune", name="read_file", arguments={"path": "medium.txt"})],
                    usage={"prompt_tokens": 300, "completion_tokens": 20, "cached_tokens": 100},
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="fin-prune",
                        name="finish_task",
                        arguments={"summary": "修剪测试完成", "final_response": "ok"},
                    )
                ],
                usage={"prompt_tokens": 320, "completion_tokens": 20, "cached_tokens": 150},
            )

    provider = _PruneTriggerProvider()
    _svc, _db, orch, run_id = _make_orchestrator(tight, provider)
    ws_dir = tight.runs_dir / run_id / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    (ws_dir / "medium.txt").write_text("M" * 4000, encoding="utf-8")

    res = orch.run(run_id)
    assert res["status"] == "completed", res.get("error")

    from multijagent.subagents.context_event_log import ContextEventLog

    log_path = tight.runs_dir / run_id / "runtime" / "context_events" / "main-agent.jsonl"
    reloaded = ContextEventLog(log_path)
    replace_at_evts = [
        e
        for e in reloaded.all_events()
        if e.type == "compaction/summary" and (e.surface_op or {}).get("op") == "replace_at"
    ]
    assert len(replace_at_evts) >= 1
    surface = reloaded.replay_surface()
    assert any("[... tool result middle pruned ...]" in str(m.get("content") or "") for m in surface)


def test_spill_store_pagination_eof_missing_and_thread_safety(tmp_path: Path) -> None:
    from multijagent.subagents.spill_store import SpillStore

    store = SpillStore(tmp_path / "spills", threshold_chars=50, head_chars=10, tail_chars=10)

    missing = store.read("spill-9999-deadbeef")
    assert missing["ok"] is False

    sample = "0123456789" * 12  # 120 chars
    sp = store.maybe_spill(sample, tool_name="run_command", tool_call_id="c1")
    assert sp.spilled is True and sp.spill_id is not None

    p0 = store.read(sp.spill_id, offset=0, limit=50)
    assert p0["ok"] is True and p0["has_more"] is True and len(p0["content"]) == 50

    eof = store.read(sp.spill_id, offset=9999, limit=100)
    assert eof["ok"] is True and eof["content"] == "" and eof["has_more"] is False

    # 8 concurrent threads spilling distinct payloads
    results: list[tuple[int, str, str]] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        payload = f"WORKER_{idx}_" + ("Z" * 100)
        res = store.maybe_spill(payload, tool_name="grep_search", tool_call_id=f"t-{idx}")
        assert res.spilled is True and res.spill_id is not None
        with lock:
            results.append((idx, res.spill_id, payload))

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    assert len({r[1] for r in results}) == 8
    for _idx, sid, orig in results:
        got = store.read(sid, offset=0, limit=500)
        assert got["ok"] is True and got["content"] == orig


def test_context_event_log_resilient_to_corrupted_trailing_line(tmp_path: Path) -> None:
    from multijagent.subagents.context_event_log import ContextEventLog

    log_path = tmp_path / "corrupt.jsonl"
    log = ContextEventLog(log_path)
    m0 = {"role": "system", "content": "sys"}
    m1 = {"role": "user", "content": "hello"}
    log.append_message(m0)
    log.append_message(m1)

    with log_path.open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 99, "broken_json": ')  # simulated crash mid-write

    reloaded = ContextEventLog(log_path)
    assert reloaded.replay_surface() == [m0, m1]

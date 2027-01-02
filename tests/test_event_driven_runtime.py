from __future__ import annotations

import ast
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from multijagent.db import Database
from multijagent.errors import RunCancelled
from multijagent.models import TaskBrief
from multijagent.providers.base import LLMProvider, LLMResponse, ToolCall
from multijagent.service import RunService
from multijagent.storage import ArtifactStore, Workspace
from multijagent.subagents import SubAgentOrchestrator, SubAgentRuntime


def _make_orchestrator(settings, provider: LLMProvider) -> tuple[RunService, Database, SubAgentOrchestrator, str]:
    service = RunService(settings)
    brief = TaskBrief(title="事件驱动测试", description="验证邮箱唤醒、Turn Yield、任务通知与失败子代理恢复。")
    run_id = f"run-test-{time.time_ns()}"
    run = service.db.create_run(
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
    return service, service.db, orch, run["id"]


# ---------------------------------------------------------------------------
# 1. AgentMailbox & TaskNotification unit tests
# ---------------------------------------------------------------------------


def test_agent_mailbox_fifo_and_instant_wakeup() -> None:
    from multijagent.subagents.runtime.mailbox import AgentMailbox, TaskNotification

    mb = AgentMailbox()
    assert not mb.has_unread()

    n1 = TaskNotification(
        notification_id="n-1",
        kind="subagent_completed",
        source_id="sa-01-coder-aaaa",
        role="后端工程师",
        status="completed",
        summary="已完成 API 实现",
    )
    n2 = TaskNotification(
        notification_id="n-2",
        kind="bg_command_exited",
        source_id="cmd-1234",
        role="主 Agent",
        status="completed",
        summary="后台命令完成",
    )
    mb.post(n1)
    mb.post(n2)
    assert mb.has_unread()

    drained = mb.drain()
    assert [n.notification_id for n in drained] == ["n-1", "n-2"]
    assert not mb.has_unread()

    # wait_any timeout returns empty list cleanly
    assert mb.wait_any(timeout=0.03) == []

    # wait_any wakes immediately when another thread posts
    def _delayed_post() -> None:
        time.sleep(0.03)
        mb.post(n1)

    t = threading.Thread(target=_delayed_post, daemon=True)
    t.start()
    t0 = time.perf_counter()
    got = mb.wait_any(timeout=2.0)
    elapsed = time.perf_counter() - t0
    t.join(timeout=1.0)
    assert len(got) == 1
    assert got[0].source_id == "sa-01-coder-aaaa"
    assert elapsed < 0.35


def test_agent_mailbox_predicate_wake_and_consume_source() -> None:
    from multijagent.subagents.runtime.mailbox import AgentMailbox, TaskNotification

    mb = AgentMailbox()
    flag = {"ready": False}

    def _delayed_wake() -> None:
        time.sleep(0.03)
        flag["ready"] = True
        mb.wake()

    t = threading.Thread(target=_delayed_wake, daemon=True)
    t.start()
    t0 = time.perf_counter()
    got = mb.wait_any(timeout=2.0, predicate=lambda: flag["ready"])
    elapsed = time.perf_counter() - t0
    t.join(timeout=1.0)
    assert got == []
    assert elapsed < 0.35

    # consume_source removes only matching source_id
    mb.post(
        TaskNotification(
            notification_id="n-a",
            kind="subagent_completed",
            source_id="sa-01",
            role="A",
            status="completed",
            summary="ok A",
        )
    )
    mb.post(
        TaskNotification(
            notification_id="n-b",
            kind="subagent_completed",
            source_id="sa-02",
            role="B",
            status="completed",
            summary="ok B",
        )
    )
    removed = mb.consume_source("sa-01")
    assert removed == 1
    remaining = mb.drain()
    assert [n.source_id for n in remaining] == ["sa-02"]


def test_task_notification_xml_formatting_and_escaping() -> None:
    from multijagent.subagents.runtime.mailbox import TaskNotification, format_notifications_message

    note = TaskNotification(
        notification_id="notif-xml-1",
        kind="subagent_failed",
        source_id='sa-01-"bad"',
        role="测试 <Engineer> & Reviewer",
        status="failed",
        summary="断言 <1 & 2> 失败",
        payload={
            "files_changed": ["src/a.py", "tests/test_a.py"],
            "error": "ValueError: bad <tag>",
            "reply": "详细回执 & 栈信息",
        },
    )
    xml_text = note.to_xml()
    assert '<task-notification id="notif-xml-1" kind="subagent_failed"' in xml_text
    assert "<role>测试 &lt;Engineer&gt; &amp; Reviewer</role>" in xml_text
    assert "<summary>断言 &lt;1 &amp; 2&gt; 失败</summary>" in xml_text
    assert "<files_changed>src/a.py, tests/test_a.py</files_changed>" in xml_text
    assert "<error>ValueError: bad &lt;tag&gt;</error>" in xml_text
    assert "<reply>详细回执 &amp; 栈信息</reply>" in xml_text
    assert "</task-notification>" in xml_text

    msg = format_notifications_message([note])
    assert "<task-notification" in msg


# ---------------------------------------------------------------------------
# 2. Zero time.sleep in pool_mixin.py + condition-based wait()
# ---------------------------------------------------------------------------


def test_pool_mixin_has_zero_time_sleep() -> None:
    pool_path = Path(__file__).resolve().parents[1] / "src" / "multijagent" / "subagents" / "runtime" / "pool_mixin.py"
    source = pool_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    sleep_calls = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "sleep"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "time"
        ):
            sleep_calls.append(node.lineno)
    assert sleep_calls == [], f"pool_mixin.py 不得再使用 time.sleep 轮询，发现于行: {sleep_calls}"


def test_runtime_wait_wakes_on_completion_and_cancel(settings, tmp_path) -> None:
    class _SlowProvider(LLMProvider):
        def __init__(self) -> None:
            self._local = threading.local()

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self._local.agent_id = agent_id

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            time.sleep(0.05)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="r1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "done", "reply": "ok"},
                    )
                ]
            )

    db = Database(settings.db_path)
    artifacts = ArtifactStore(db, settings.runs_dir)
    brief = TaskBrief(title="wait 条件唤醒", description="测试 wait() 条件变量唤醒与取消响应")
    run = db.create_run(
        run_id="run-wait-test",
        brief=brief,
        provider="mock",
        model="mock-1",
        workspace_path=str(tmp_path / "ws"),
    )
    db.mark_run_running(run["id"])
    ws = Workspace(tmp_path / "ws")
    from multijagent.models import SpawnSubAgentArgs
    from multijagent.tools.deployment import DeploymentManager
    from multijagent.tools.testing import TestRunner

    rt = SubAgentRuntime(
        settings=settings,
        db=db,
        artifacts=artifacts,
        workspace=ws,
        test_runner=TestRunner(artifacts, settings.runs_dir),
        deployment_manager=DeploymentManager(settings, artifacts),
        run_id=run["id"],
        provider_factory=lambda _m=None: _SlowProvider(),
        emit=lambda et, msg, aid, data: db.add_event(run["id"], et, msg, stage_id=aid, agent=aid, data=data),
    )
    try:
        spawned = rt.spawn(
            SpawnSubAgentArgs(agent_type="explorer", role="探索者", task="检查工作区", background=True),
            parent_id="main-agent",
            parent_label="主 Agent",
            depth=1,
        )
        sid = spawned["subagent_id"]
        res = rt.wait(subagent_ids=[sid], timeout_seconds=3.0)
        assert res["ok"] is True
        assert res["results"][sid]["status"] == "completed"

        # Cancel path
        db.request_cancel(run["id"])
        spawned2 = rt.spawn(
            SpawnSubAgentArgs(agent_type="explorer", role="探索者2", task="将被取消的后台任务", background=True),
            parent_id="main-agent",
            parent_label="主 Agent",
            depth=1,
        )
        with pytest.raises(RunCancelled):
            rt.wait(subagent_ids=[spawned2["subagent_id"]], timeout_seconds=1.0)
    finally:
        rt.shutdown()


# ---------------------------------------------------------------------------
# 3. Auto <task-notification> without wait_subagents
# ---------------------------------------------------------------------------


def test_auto_task_notification_without_wait_subagents(settings) -> None:
    class _AutoNotifyProvider(LLMProvider):
        def __init__(self) -> None:
            self._local = threading.local()
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.saw_notification = False

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self._local.agent_id = agent_id
            self._local.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            key = "main" if is_main else "sub"
            with self._lock:
                turn = self._turns.get(key, 0)
                self._turns[key] = turn + 1

            if is_main:
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp1",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "后台侦察兵",
                                    "task": "快速返回侦察结果",
                                    "background": True,
                                },
                            )
                        ]
                    )
                if turn == 1:
                    # Do a fast independent tool call; by turn 2 the subagent will be done
                    time.sleep(0.06)
                    return LLMResponse(tool_calls=[ToolCall(id="lf1", name="list_files", arguments={})])
                joined = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                if "<task-notification" in joined and "后台侦察兵" in joined:
                    self.saw_notification = True
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin1",
                            name="finish_task",
                            arguments={"summary": "收到通知并完成", "final_response": "已自动收到后台侦察兵通知。"},
                        )
                    ]
                )

            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-r1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "侦察完成", "reply": "工作区正常"},
                    )
                ]
            )

    provider = _AutoNotifyProvider()
    _svc, db, orch, run_id = _make_orchestrator(settings, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed"
    assert provider.saw_notification is True
    events = (db.get_run(run_id) or {}).get("events", [])
    assert any(e.get("type") == "task_notification_delivered" for e in events)


# ---------------------------------------------------------------------------
# 4. Deduplication when wait_subagents IS called
# ---------------------------------------------------------------------------


def test_wait_subagents_consumes_mailbox_notification_no_duplicate(settings) -> None:
    class _WaitDedupeProvider(LLMProvider):
        def __init__(self) -> None:
            self._local = threading.local()
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.notification_count_at_finish = 0

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self._local.agent_id = agent_id
            self._local.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            key = "main" if is_main else "sub"
            with self._lock:
                turn = self._turns.get(key, 0)
                self._turns[key] = turn + 1

            if is_main:
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp1",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "去重侦察兵",
                                    "task": "完成任务",
                                    "background": True,
                                },
                            )
                        ]
                    )
                if turn == 1:
                    return LLMResponse(tool_calls=[ToolCall(id="w1", name="wait_subagents", arguments={})])
                self.notification_count_at_finish = sum(
                    1
                    for m in messages
                    if m.get("role") == "user" and "<task-notification" in str(m.get("content") or "")
                )
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin1",
                            name="finish_task",
                            arguments={"summary": "完成", "final_response": "wait_subagents 已消费通知。"},
                        )
                    ]
                )

            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-r1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "ok", "reply": "done"},
                    )
                ]
            )

    provider = _WaitDedupeProvider()
    _svc, _db, orch, run_id = _make_orchestrator(settings, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed"
    assert provider.notification_count_at_finish == 0


# ---------------------------------------------------------------------------
# 5. Turn Yield (Sleep/Wake without polling or nudge)
# ---------------------------------------------------------------------------


def test_turn_yield_sleeps_until_background_subagent_completes(settings) -> None:
    class _TurnYieldProvider(LLMProvider):
        def __init__(self) -> None:
            self._local = threading.local()
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.saw_nudge = False
            self.saw_notification = False

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self._local.agent_id = agent_id
            self._local.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            key = "main" if is_main else "sub"
            with self._lock:
                turn = self._turns.get(key, 0)
                self._turns[key] = turn + 1

            if is_main:
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp1",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "异步分析员",
                                    "task": "分析系统状态",
                                    "background": True,
                                },
                            )
                        ]
                    )
                if turn == 1:
                    # Plain text, no tool calls -> triggers Turn Yield sleep/wake!
                    return LLMResponse(content="已派发后台分析员，先让出轮次等待结果。")
                joined_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                if "请先调用 `wait_subagents`" in joined_user:
                    self.saw_nudge = True
                if "<task-notification" in joined_user and "异步分析员" in joined_user:
                    self.saw_notification = True
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin1",
                            name="finish_task",
                            arguments={"summary": "Turn Yield 完成", "final_response": "唤醒后收到结果并完成。"},
                        )
                    ]
                )

            time.sleep(0.12)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-r1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "分析完成", "reply": "核心指标正常"},
                    )
                ]
            )

    provider = _TurnYieldProvider()
    _svc, db, orch, run_id = _make_orchestrator(settings, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed"
    assert provider.saw_nudge is False
    assert provider.saw_notification is True
    events = (db.get_run(run_id) or {}).get("events", [])
    assert any(e.get("type") == "agent_turn_yielded" for e in events)
    assert any(e.get("type") == "task_notification_delivered" for e in events)


# ---------------------------------------------------------------------------
# 6. Turn Yield + Live Steering immediate wakeup
# ---------------------------------------------------------------------------


def test_turn_yield_wakes_immediately_on_steering(settings) -> None:
    yield_entered = threading.Event()

    class _SteeringYieldProvider(LLMProvider):
        def __init__(self) -> None:
            self._local = threading.local()
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.woke_with_steering = False

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self._local.agent_id = agent_id
            self._local.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            key = "main" if is_main else "sub"
            with self._lock:
                turn = self._turns.get(key, 0)
                self._turns[key] = turn + 1

            if is_main:
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp1",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "慢速子代理",
                                    "task": "慢速执行后台分析任务",
                                    "background": True,
                                },
                            )
                        ]
                    )
                if turn == 1:
                    yield_entered.set()
                    return LLMResponse(content="等待后台任务中。")
                joined_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                if "立即切换方案" in joined_user:
                    self.woke_with_steering = True
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin1",
                            name="finish_task",
                            arguments={"summary": "纠偏唤醒完成", "final_response": "已按用户实时纠偏切换方案。"},
                        )
                    ]
                )

            time.sleep(0.6)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-r1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "ok", "reply": "done"},
                    )
                ]
            )

    provider = _SteeringYieldProvider()
    _svc, db, orch, run_id = _make_orchestrator(settings, provider)

    def _inject_steer() -> None:
        yield_entered.wait(timeout=2.0)
        time.sleep(0.05)
        orch.push_steering("立即切换方案")

    t = threading.Thread(target=_inject_steer, daemon=True)
    t.start()
    res = orch.run(run_id)
    t.join(timeout=2.0)
    assert res["status"] == "completed"
    assert provider.woke_with_steering is True
    events = (db.get_run(run_id) or {}).get("events", [])
    assert any(e.get("type") == "steering_applied" for e in events)


# ---------------------------------------------------------------------------
# 7. Background shell command exit notification
# ---------------------------------------------------------------------------


def test_bg_command_exit_posts_task_notification(settings, tmp_path) -> None:
    db = Database(settings.db_path)
    artifacts = ArtifactStore(db, settings.runs_dir)
    brief = TaskBrief(title="后台命令通知", description="验证后台命令退出后自动投递 bg_command_exited 通知")
    run = db.create_run(
        run_id="run-bg-cmd-test",
        brief=brief,
        provider="mock",
        model="mock-1",
        workspace_path=str(tmp_path / "ws"),
    )
    ws = Workspace(tmp_path / "ws")
    from multijagent.tools.deployment import DeploymentManager
    from multijagent.tools.testing import TestRunner

    rt = SubAgentRuntime(
        settings=settings,
        db=db,
        artifacts=artifacts,
        workspace=ws,
        test_runner=TestRunner(artifacts, settings.runs_dir),
        deployment_manager=DeploymentManager(settings, artifacts),
        run_id=run["id"],
        provider_factory=lambda _m=None: None,  # type: ignore[arg-type, return-value]
        emit=lambda et, msg, aid, data: None,
    )
    try:
        started = rt.start_bg_command(
            command=f'"{sys.executable}" -c "print(\'bg-done\')"',
            cwd=ws.root,
            env={},
            agent_id="main-agent",
            agent_label="主 Agent",
        )
        assert started["ok"] is True
        notes = rt._mailbox.wait_any(timeout=3.0)
        assert len(notes) >= 1
        note = notes[0]
        assert note.kind == "bg_command_exited"
        assert note.source_id == started["task_id"]
        assert note.status == "completed"
        assert note.payload.get("exit_code") == 0
    finally:
        rt.shutdown()


# ---------------------------------------------------------------------------
# 8. Native failed subagent resume + dangling tool-call sanitization
# ---------------------------------------------------------------------------


def test_failed_subagent_resume_and_dangling_tool_call_sanitization(settings) -> None:
    class _FailThenResumeProvider(LLMProvider):
        def __init__(self) -> None:
            self._local = threading.local()
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.sub_id: str | None = None
            self.resumed_history_len = 0

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self._local.agent_id = agent_id
            self._local.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            key = "main" if is_main else "sub"
            with self._lock:
                turn = self._turns.get(key, 0)
                self._turns[key] = turn + 1

            if is_main:
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp1",
                                name="spawn_subagent",
                                arguments={"agent_type": "coder", "role": "容错编码员", "task": "编写模块文件"},
                            )
                        ]
                    )
                if turn == 1:
                    # Extract subagent_id from tool result
                    last_tool = [m for m in messages if m.get("role") == "tool"][-1]
                    payload = json.loads(str(last_tool["content"]))
                    self.sub_id = payload["subagent_id"]
                    assert payload["status"] == "failed"
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sm1",
                                name="send_subagent_message",
                                arguments={
                                    "subagent_id": self.sub_id,
                                    "message": "修复并完成任务",
                                    "extra_turns": 6,
                                },
                            )
                        ]
                    )
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin1",
                            name="finish_task",
                            arguments={"summary": "失败子代理恢复完成", "final_response": "已原地恢复并完成。"},
                        )
                    ]
                )

            # Subagent: turn 0 fails; turn 1 (after resume) succeeds!
            if turn == 0:
                raise RuntimeError("模拟瞬时崩溃")
            self.resumed_history_len = len(messages)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-ok",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "恢复成功", "reply": "已修复并完成"},
                    )
                ]
            )

    provider = _FailThenResumeProvider()
    _svc, db, orch, run_id = _make_orchestrator(settings, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed"
    assert provider.resumed_history_len >= 3
    events = (db.get_run(run_id) or {}).get("events", [])
    resumed_evts = [e for e in events if e.get("type") == "subagent_resumed"]
    assert len(resumed_evts) >= 1, f"events={[e.get('type') for e in events]}"
    assert resumed_evts[0]["data"]["previous_status"] == "failed"
    assert resumed_evts[0]["data"]["extra_turns"] == 6

    # Also unit-test _sanitize_dangling_tool_calls directly
    from multijagent.subagents.runtime.pool_mixin import _sanitize_dangling_tool_calls

    raw_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call-1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
                {"id": "call-2", "type": "function", "function": {"name": "list_files", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "name": "read_file", "content": "{}"},
        # call-2 is dangling!
    ]
    sanitized = _sanitize_dangling_tool_calls(raw_msgs)
    assert len(sanitized) == len(raw_msgs) + 1
    assert sanitized[-1]["role"] == "tool"
    assert sanitized[-1]["tool_call_id"] == "call-2"
    assert sanitized[-1]["name"] == "list_files"


# ---------------------------------------------------------------------------
# 9. Strengthened edge-case & concurrency tests
# ---------------------------------------------------------------------------


def test_turn_yield_parallel_two_subagents_staggered_completion(settings) -> None:
    class _StaggeredTwoProvider(LLMProvider):
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.received_roles: set[str] = set()

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            if is_main:
                with self._lock:
                    turn = self._turns.get("main", 0)
                    self._turns["main"] = turn + 1
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp-a",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "并发侦察A",
                                    "task": "完成并发侦察任务 A",
                                    "background": True,
                                },
                            ),
                            ToolCall(
                                id="sp-b",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "并发侦察B",
                                    "task": "完成并发侦察任务 B",
                                    "background": True,
                                },
                            ),
                        ]
                    )
                joined_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                if "并发侦察A" in joined_user:
                    self.received_roles.add("A")
                if "并发侦察B" in joined_user:
                    self.received_roles.add("B")
                if len(self.received_roles) < 2:
                    return LLMResponse(content="继续让出轮次等待剩余后台子代理。")
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin-2",
                            name="finish_task",
                            arguments={"summary": "双并发完成", "final_response": "A 和 B 均已通过事件通知送达。"},
                        )
                    ]
                )

            sys_txt = str(messages[0].get("content") or "")
            is_b = "并发侦察B" in sys_txt
            time.sleep(0.14 if is_b else 0.04)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="r-sub",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "done", "reply": "B" if is_b else "A"},
                    )
                ]
            )

    provider = _StaggeredTwoProvider()
    _svc, db, orch, run_id = _make_orchestrator(settings, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed"
    assert provider.received_roles == {"A", "B"}
    events = (db.get_run(run_id) or {}).get("events", [])
    assert any(e.get("type") == "agent_turn_yielded" for e in events)


def test_turn_yield_wakes_on_background_subagent_failure_and_resumes(settings) -> None:
    class _BgFailResumeProvider(LLMProvider):
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._turns: dict[str, int] = {}
            self.saw_failed_notif = False

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            key = "main" if is_main else "sub"
            with self._lock:
                turn = self._turns.get(key, 0)
                self._turns[key] = turn + 1

            if is_main:
                if turn == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp-bg",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "coder",
                                    "role": "后台容错员",
                                    "task": "后台执行并允许失败后恢复",
                                    "background": True,
                                },
                            )
                        ]
                    )
                if turn == 1:
                    return LLMResponse(content="让出轮次等待后台容错员结果。")
                if turn == 2:
                    joined_user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                    assert 'kind="subagent_failed"' in joined_user
                    self.saw_failed_notif = True
                    import re

                    m = re.search(r'source="(sa-[^"]+)"', joined_user)
                    assert m is not None
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sm-res",
                                name="send_subagent_message",
                                arguments={
                                    "subagent_id": m.group(1),
                                    "message": "请原地恢复并完成",
                                    "extra_turns": 5,
                                },
                            )
                        ]
                    )
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="fin-bg",
                            name="finish_task",
                            arguments={"summary": "后台失败恢复完成", "final_response": "已收到失败通知并原地恢复。"},
                        )
                    ]
                )

            time.sleep(0.05)
            if turn == 0:
                raise RuntimeError("后台瞬时故障")
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-ok",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "恢复完成", "reply": "ok"},
                    )
                ]
            )

    provider = _BgFailResumeProvider()
    _svc, _db, orch, run_id = _make_orchestrator(settings, provider)
    res = orch.run(run_id)
    assert res["status"] == "completed"
    assert provider.saw_failed_notif is True


def test_turn_yield_respects_run_cancellation(settings) -> None:
    yield_hit = threading.Event()

    class _CancelWhileYieldProvider(LLMProvider):
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self.main_turn = 0

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            is_main = any(t["function"]["name"] == "finish_task" for t in tools)
            if is_main:
                with self._lock:
                    cur = self.main_turn
                    self.main_turn += 1
                if cur == 0:
                    return LLMResponse(
                        tool_calls=[
                            ToolCall(
                                id="sp-slow",
                                name="spawn_subagent",
                                arguments={
                                    "agent_type": "explorer",
                                    "role": "长耗时侦察",
                                    "task": "执行长耗时检查任务",
                                    "background": True,
                                },
                            )
                        ]
                    )
                yield_hit.set()
                return LLMResponse(content="等待后台检查完成。")

            time.sleep(1.5)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="sub-done",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "ok", "reply": "ok"},
                    )
                ]
            )

    provider = _CancelWhileYieldProvider()
    _svc, db, orch, run_id = _make_orchestrator(settings, provider)

    def _cancel_soon() -> None:
        yield_hit.wait(timeout=2.0)
        time.sleep(0.06)
        db.request_cancel(run_id)

    t = threading.Thread(target=_cancel_soon, daemon=True)
    t.start()
    t0 = time.perf_counter()
    res = orch.run(run_id)
    elapsed = time.perf_counter() - t0
    t.join(timeout=2.0)
    assert res["status"] == "cancelled"
    assert elapsed < 2.2


def test_runtime_wait_timeout_returns_running_status(settings, tmp_path) -> None:
    class _SleepyProvider(LLMProvider):
        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            time.sleep(0.25)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="r1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "done", "reply": "ok"},
                    )
                ]
            )

    db = Database(settings.db_path)
    artifacts = ArtifactStore(db, settings.runs_dir)
    brief = TaskBrief(title="wait 超时测试", description="验证 wait 超时返回 running 且后续可继续等待完成")
    run = db.create_run(
        run_id="run-wait-timeout",
        brief=brief,
        provider="mock",
        model="mock-1",
        workspace_path=str(tmp_path / "ws"),
    )
    db.mark_run_running(run["id"])
    ws = Workspace(tmp_path / "ws")
    from multijagent.models import SpawnSubAgentArgs
    from multijagent.tools.deployment import DeploymentManager
    from multijagent.tools.testing import TestRunner

    rt = SubAgentRuntime(
        settings=settings,
        db=db,
        artifacts=artifacts,
        workspace=ws,
        test_runner=TestRunner(artifacts, settings.runs_dir),
        deployment_manager=DeploymentManager(settings, artifacts),
        run_id=run["id"],
        provider_factory=lambda _m=None: _SleepyProvider(),
        emit=lambda et, msg, aid, data: None,
    )
    try:
        spawned = rt.spawn(
            SpawnSubAgentArgs(agent_type="explorer", role="慢速者", task="等待超时测试任务", background=True),
            parent_id="main-agent",
            parent_label="主 Agent",
            depth=1,
        )
        sid = spawned["subagent_id"]
        res_timeout = rt.wait(subagent_ids=[sid], timeout_seconds=0.05)
        assert res_timeout["results"][sid]["timeout"] is True
        assert res_timeout["results"][sid]["status"] == "running"

        res_done = rt.wait(subagent_ids=[sid], timeout_seconds=3.0)
        assert res_done["results"][sid]["status"] == "completed"
    finally:
        rt.shutdown()

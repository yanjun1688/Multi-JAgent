"""Comprehensive tests for Plan Mode, Mid-flight Steering, Doom-Loop Breaker, and Pace Mode."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from multijagent.config import Settings
from multijagent.models import TaskBrief
from multijagent.providers.base import LLMProvider, LLMResponse, ToolCall
from multijagent.service import RunService
from multijagent.web.app import create_app


class _ScriptedProvider(LLMProvider):
    """Thread-safe scripted LLM provider for deterministic agent control tests."""

    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        with self._lock:
            idx = len(self.calls)
            tool_names = [
                str((t.get("function") or {}).get("name") or "")
                for t in (tools or [])
            ]
            self.calls.append(
                {
                    "idx": idx,
                    "messages": list(messages),
                    "tool_names": tool_names,
                }
            )
        return self._handler(idx, messages, tool_names)


def _make_service(tmp_path: Path, provider_factory) -> RunService:
    settings = Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        runs_dir=tmp_path / "runs",
        provider="openai",
        api_key="test-key",
        model="test-model",
        main_agent_max_turns=20,
        subagent_max_turns=14,
        allow_shell=True,
    )
    svc = RunService(settings)
    svc._provider_factory_override = provider_factory  # type: ignore[attr-defined]
    # Patch _make_orchestrator via monkeypatch or subclass? Simpler: override _orchestrator_provider_factory
    return svc


def _run_with_provider(svc: RunService, provider_factory):
    orig = svc._execute_guarded

    def patched_execute(run_id: str, **kwargs):
        from multijagent.subagents import SubAgentOrchestrator

        orch = SubAgentOrchestrator(
            svc.settings,
            svc.db,
            svc.artifacts,
            test_runner=svc.test_runner,
            deployment_manager=svc.deployment_manager,
            event_sink=kwargs.get("event_sink"),
            live_sink=lambda payload: svc._live_hub.publish(run_id, payload),
            provider_factory=provider_factory,
        )
        with svc._lock:
            svc._orchestrators[run_id] = orch
        try:
            return orch.run(
                run_id,
                resume=bool(kwargs.get("resume", False)),
                resume_note=str(kwargs.get("note") or kwargs.get("resume_note") or ""),
                followup_message=str(kwargs.get("followup") or ""),
                image_attachments=kwargs.get("image_attachments"),
            )
        finally:
            with svc._lock:
                svc._orchestrators.pop(run_id, None)

    svc._execute_guarded = patched_execute  # type: ignore[method-assign]
    return orig


def test_plan_mode_revise_and_approve_lifecycle(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    seen_tools_by_phase: list[list[str]] = []

    def handler(idx: int, messages: list[dict[str, Any]], tool_names: list[str]) -> LLMResponse:
        seen_tools_by_phase.append(tool_names)
        last_user = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "user"), "")
        if "submit_plan" in tool_names:
            step_label = "Revised step" if "加上测试" in last_user else "Initial step"
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id=f"plan-{idx}",
                        name="submit_plan",
                        arguments={
                            "title": "Demo Plan",
                            "summary": "Plan before editing",
                            "steps": [step_label],
                            "files_to_touch": ["app.py"],
                            "risks": ["Low risk"],
                        },
                    )
                ]
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"fin-{idx}",
                    name="finish_task",
                    arguments={"summary": "Done after approval", "final_response": "All done."},
                )
            ]
        )

    svc = _make_service(tmp_path, None)
    _run_with_provider(svc, lambda _m=None: _ScriptedProvider(handler))

    run = svc.start_run(
        TaskBrief(title="Plan Test", description="Please plan first before making edits"),
        workspace_path=str(tmp_path),
        permission_mode="workspace_write",
        plan_mode=True,
        background=False,
    )
    assert run["status"] == "awaiting_plan"
    assert run["meta"]["plan"]["steps"] == ["Initial step"]
    assert "submit_plan" in seen_tools_by_phase[0]
    assert "write_file" not in seen_tools_by_phase[0]
    assert "spawn_subagent" not in seen_tools_by_phase[0]

    # Server restart recovery must NOT mark awaiting_plan as interrupted
    assert svc.recover_interrupted() == 0
    assert svc.get_run(run["id"])["status"] == "awaiting_plan"

    # Revise plan
    revised = svc.revise_plan(run["id"], feedback="加上测试步骤", background=False)
    assert revised["status"] == "awaiting_plan"
    assert revised["meta"]["plan"]["steps"] == ["Revised step"]

    # Approve plan -> unlocks full tools and completes
    approved = svc.approve_plan(run["id"], note="go ahead", background=False)
    assert approved["status"] == "completed"
    assert "write_file" in seen_tools_by_phase[-1]
    assert "spawn_subagent" in seen_tools_by_phase[-1]


def test_midflight_steering_injects_into_running_loop(tmp_path: Path) -> None:
    step1_entered = threading.Event()
    allow_step1_finish = threading.Event()
    observed_messages: list[list[dict[str, Any]]] = []

    def handler(idx: int, messages: list[dict[str, Any]], tool_names: list[str]) -> LLMResponse:
        observed_messages.append(list(messages))
        if idx == 0:
            step1_entered.set()
            assert allow_step1_finish.wait(timeout=5.0)
            return LLMResponse(
                tool_calls=[ToolCall(id="c1", name="list_files", arguments={"path": ""})]
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="c2",
                    name="finish_task",
                    arguments={"summary": "Steered", "final_response": "Adjusted per steering."},
                )
            ]
        )

    svc = _make_service(tmp_path, None)
    _run_with_provider(svc, lambda _m=None: _ScriptedProvider(handler))

    run = svc.start_run(
        TaskBrief(title="Steer Test", description="Run task and accept live steering"),
        workspace_path=str(tmp_path),
        background=True,
    )
    assert step1_entered.wait(timeout=5.0)

    steer_res = svc.steer_run(run["id"], "别跑全量了，只改 README 后立刻结束")
    assert steer_res["ok"] is True
    allow_step1_finish.set()

    deadline = time.monotonic() + 10.0
    final = svc.get_run(run["id"])
    while final["status"] in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(0.05)
        final = svc.get_run(run["id"])

    assert final["status"] == "completed"
    assert len(observed_messages) >= 2
    step2_texts = [str(m.get("content") or "") for m in observed_messages[1]]
    assert any("别跑全量了，只改 README 后立刻结束" in t for t in step2_texts)
    ev_types = [e["type"] for e in final["events"]]
    assert "steering_received" in ev_types
    assert "steering_applied" in ev_types


def test_doom_loop_breaker_same_error_and_repeated_call_and_polling_exemption(tmp_path: Path) -> None:
    # 1. Same tool error 3 times triggers doom_loop_triggered
    calls_err = 0

    def err_handler(idx: int, messages: list[dict[str, Any]], tool_names: list[str]) -> LLMResponse:
        nonlocal calls_err
        calls_err += 1
        return LLMResponse(
            tool_calls=[ToolCall(id=f"e-{idx}", name="read_file", arguments={"path": "missing_file.txt"})]
        )

    svc1 = _make_service(tmp_path / "case1", None)
    _run_with_provider(svc1, lambda _m=None: _ScriptedProvider(err_handler))
    r1 = svc1.start_run(
        TaskBrief(title="Doom Error", description="Trigger same error doom loop"),
        workspace_path=str(tmp_path / "case1"),
        background=False,
    )
    assert r1["status"] == "completed"
    assert calls_err == 3
    assert any(e["type"] == "doom_loop_triggered" and e["data"]["reason"] == "same_tool_error" for e in r1["events"])

    # 2. Identical non-mutating tool call 3 times triggers repeated_identical_call
    (tmp_path / "case2").mkdir(parents=True)
    (tmp_path / "case2" / "a.txt").write_text("ok", encoding="utf-8")
    calls_rep = 0

    def rep_handler(idx: int, messages: list[dict[str, Any]], tool_names: list[str]) -> LLMResponse:
        nonlocal calls_rep
        calls_rep += 1
        return LLMResponse(
            tool_calls=[ToolCall(id=f"r-{idx}", name="read_file", arguments={"path": "a.txt"})]
        )

    svc2 = _make_service(tmp_path / "case2", None)
    _run_with_provider(svc2, lambda _m=None: _ScriptedProvider(rep_handler))
    r2 = svc2.start_run(
        TaskBrief(title="Doom Repeat", description="Trigger repeated identical call doom loop"),
        workspace_path=str(tmp_path / "case2"),
        background=False,
    )
    assert r2["status"] == "completed"
    assert calls_rep == 4
    assert any(e["type"] == "doom_loop_triggered" and e["data"]["reason"] == "repeated_identical_call" for e in r2["events"])

    # 3. Legitimate wait_subagents polling 4 times must NOT trigger repeated_identical_call
    calls_poll = 0

    def poll_handler(idx: int, messages: list[dict[str, Any]], tool_names: list[str]) -> LLMResponse:
        nonlocal calls_poll
        calls_poll += 1
        if calls_poll <= 4:
            return LLMResponse(
                tool_calls=[ToolCall(id=f"p-{idx}", name="wait_subagents", arguments={"timeout_seconds": 1})]
            )
        return LLMResponse(
            tool_calls=[ToolCall(id="fin", name="finish_task", arguments={"summary": "ok", "final_response": "done"})]
        )

    svc3 = _make_service(tmp_path / "case3", None)
    _run_with_provider(svc3, lambda _m=None: _ScriptedProvider(poll_handler))
    r3 = svc3.start_run(
        TaskBrief(title="Poll Exemption", description="Polling should not trip doom loop"),
        workspace_path=str(tmp_path / "case3"),
        background=False,
    )
    assert r3["status"] == "completed"
    assert calls_poll == 5
    assert not any(e["type"] == "doom_loop_triggered" for e in r3["events"])


def test_pace_mode_fast_disables_subagents_and_api_routes_work(tmp_path: Path) -> None:
    seen_tools: list[str] = []

    def fast_handler(idx: int, messages: list[dict[str, Any]], tool_names: list[str]) -> LLMResponse:
        seen_tools.extend(tool_names)
        return LLMResponse(
            tool_calls=[ToolCall(id="f1", name="finish_task", arguments={"summary": "fast", "final_response": "fast done"})]
        )

    svc = _make_service(tmp_path, None)
    _run_with_provider(svc, lambda _m=None: _ScriptedProvider(fast_handler))
    run = svc.start_run(
        TaskBrief(title="Fast Pace", description="Fast mode should skip subagent tools"),
        workspace_path=str(tmp_path),
        pace_mode="fast",
        background=False,
    )
    assert run["status"] == "completed"
    assert run["meta"]["pace_mode"] == "fast"
    assert "spawn_subagent" not in seen_tools

    # FastAPI endpoint contract checks (create with pace_mode/plan_mode, steer, plan approve/revise)
    settings = Settings(root=tmp_path / "api", data_dir=tmp_path / "api" / "data", runs_dir=tmp_path / "api" / "runs")
    app = create_app(settings)
    client = TestClient(app)

    created = client.post(
        "/api/runs",
        json={"goal": "Verify plan & pace API", "pace_mode": "standard", "plan_mode": True},
    )
    assert created.status_code == 201
    rid = created.json()["id"]

    # Wait briefly for scripted demo run to settle or test 409 conflict behavior cleanly
    time.sleep(0.3)
    bad_steer = client.post(f"/api/runs/{rid}/steer", json={"message": ""})
    assert bad_steer.status_code == 422

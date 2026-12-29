"""Integration tests for the bounded rework loop (real tools, real subprocesses)."""

from __future__ import annotations

import json

import pytest

from multijagent.agents import build_agent
from multijagent.gates import evaluate_gate
from multijagent.models import GateCheck, GateResult
from multijagent.orchestrator import Orchestrator
from multijagent.service import RunService

pytestmark = pytest.mark.integration

_FAKE_UI_FAILURE = {
    "version": 1,
    "ok": False,
    "total": 1,
    "passed": 0,
    "failed": 1,
    "errors": 0,
    "skipped": 0,
    "duration_seconds": 0.01,
    "failures": [
        {
            "name": "tests.test_ui::test_ac_007_interface_exposes_accessible_responsive_contract",
            "message": "模拟回归：静态界面缺少响应式与可访问性契约",
        }
    ],
}


class _RecordingAgent:
    def __init__(self, inner, seen: list[str]) -> None:
        self.inner = inner
        self.seen = seen

    def run(self, context, toolbox, provider):
        if self.inner.stage.id == "frontend" and context.feedback:
            self.seen.append(context.feedback)
        return self.inner.run(context, toolbox, provider)


def _write_fake_report(artifacts, run_id: str, version: int) -> None:
    artifacts.write_text(
        run_id=run_id,
        stage_id="qa",
        version=version,
        name="test-results.json",
        content=json.dumps(_FAKE_UI_FAILURE, ensure_ascii=False),
    )


def test_qa_ui_failure_routes_to_frontend_then_recovers(make_settings) -> None:
    settings = make_settings(max_rework_cycles=1)
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    seen_feedback: list[str] = []
    qa_calls = {"count": 0}

    def flaky_gate(stage_id: str, *, run_id: str, artifacts, workspace):
        if stage_id == "qa":
            qa_calls["count"] += 1
            if qa_calls["count"] == 1:
                _write_fake_report(artifacts, run_id, version=1)
                return GateResult(
                    passed=False,
                    checks=[
                        GateCheck(
                            name="tests_passed",
                            label="自动化测试全部通过",
                            passed=False,
                            detail="模拟：UI 契约回归（1 个失败用例）",
                        )
                    ],
                )
        return evaluate_gate(stage_id, run_id=run_id, artifacts=artifacts, workspace=workspace)

    orchestrator = Orchestrator(
        settings,
        service.db,
        service.artifacts,
        test_runner=service.test_runner,
        deployment_manager=service.deployment_manager,
        agent_factory=lambda stage_id: _RecordingAgent(build_agent(stage_id), seen_feedback),
        gate_evaluator=flaky_gate,
    )

    try:
        result = orchestrator.run(run["id"])
        assert result is not None
        assert result["status"] == "completed", result.get("error")
        stages = {stage["stage_id"]: stage for stage in result["stages"]}
        assert stages["frontend"]["attempt"] == 2
        assert stages["backend"]["attempt"] == 2
        assert stages["qa"]["attempt"] == 2
        assert stages["devops"]["attempt"] == 1
        assert stages["ui_design"]["attempt"] == 1
        assert stages["requirements"]["attempt"] == 1
        assert all(stage["status"] == "completed" for stage in result["stages"])

        rework_events = [event for event in result["events"] if event["type"] == "rework_requested"]
        assert len(rework_events) == 1
        assert rework_events[0]["data"]["from_stage"] == "qa"
        assert rework_events[0]["data"]["targets"] == ["frontend"]
        assert rework_events[0]["data"]["budget_left"] == 0

        assert seen_feedback, "the frontend role must receive the QA defect feedback on retry"
        assert any("test_ac_007" in feedback for feedback in seen_feedback)
        assert any("UI 契约" in feedback or "模拟" in feedback for feedback in seen_feedback)

        report = json.loads(service.artifacts.read_latest(run["id"], "qa", "test-results.json"))
        assert report["ok"] is True
        assert report["failed"] == 0
        assert report["total"] == report["passed"]
        assert report["version"] == 2
        deployment = json.loads(service.artifacts.read_latest(run["id"], "devops", "deployment.json"))
        assert deployment["status"] == "healthy"
        assert len(deployment["checks"]) >= 5
    finally:
        try:
            service.stop_run(run["id"])
        except Exception:
            pass


def test_rework_budget_exhaustion_fails_honestly_without_deployment(make_settings) -> None:
    settings = make_settings(max_rework_cycles=0)
    service = RunService(settings)
    run = service.create_run(service.demo_brief())

    def always_fail_qa(stage_id: str, *, run_id: str, artifacts, workspace):
        if stage_id == "qa":
            _write_fake_report(artifacts, run_id, version=1)
            return GateResult(
                passed=False,
                checks=[
                    GateCheck(
                        name="tests_passed",
                        label="自动化测试全部通过",
                        passed=False,
                        detail="模拟：UI 契约回归（返工预算为 0）",
                    )
                ],
            )
        return evaluate_gate(stage_id, run_id=run_id, artifacts=artifacts, workspace=workspace)

    orchestrator = Orchestrator(
        settings,
        service.db,
        service.artifacts,
        test_runner=service.test_runner,
        deployment_manager=service.deployment_manager,
        gate_evaluator=always_fail_qa,
    )
    try:
        result = orchestrator.run(run["id"])
        assert result is not None
        assert result["status"] == "failed"
        assert "返工预算已耗尽" in (result.get("error") or "")
        stages = {stage["stage_id"]: stage for stage in result["stages"]}
        assert stages["qa"]["status"] == "failed"
        assert stages["qa"]["attempt"] == 1
        assert stages["devops"]["status"] == "pending"
        assert stages["devops"]["attempt"] == 0
        assert not any(event["type"] == "rework_requested" for event in result["events"])
        assert service.artifacts.read_latest(run["id"], "devops", "deployment.json") is None
        assert any(event["type"] == "run_failed" for event in result["events"])
    finally:
        try:
            service.stop_run(run["id"])
        except Exception:
            pass

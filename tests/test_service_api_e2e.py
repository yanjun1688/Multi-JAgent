"""End-to-end API test: real agent loop, real pytest, real local deployment."""

from __future__ import annotations

import json
import sqlite3
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from multijagent.service import RunService
from multijagent.web.app import create_app

pytestmark = pytest.mark.integration


def _poll_run(client: TestClient, run_id: str, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    latest: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        latest = response.json()
        if latest["status"] in {"completed", "failed", "interrupted"}:
            return latest
        time.sleep(0.35)
    raise AssertionError(f"run did not finish in {timeout}s; last status={latest.get('status')}, error={latest.get('error')}")


def _assert_server_stopped(url: str) -> None:
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        try:
            with httpx.Client(timeout=0.6, trust_env=False) as client:
                client.get(url + "/api/health")
        except httpx.HTTPError:
            return
        time.sleep(0.25)
    raise AssertionError(f"deployed server still answers after stop: {url}")


def test_demo_delivery_via_http_api_and_resume(make_settings) -> None:
    settings = make_settings(max_rework_cycles=2)
    service = RunService(settings)
    app = create_app(settings, service=service)
    run_id: str | None = None
    try:
        with TestClient(app) as client:
            assert client.get("/api/health").json()["status"] == "ok"
            assert client.get("/api/runs/run-does-not-exist").status_code == 404
            assert client.post("/api/runs/run-does-not-exist/resume").status_code == 404

            # DemoProvider refuses arbitrary briefs with a clear 400 rather than silently faking.
            bad = client.post(
                "/api/runs",
                json={
                    "brief": {
                        "title": "一个不存在的自定义需求",
                        "description": "这不是内置示例，demo provider 必须拒绝它而不是假装交付成功。",
                        "preset": "deskflow",
                    }
                },
            )
            assert bad.status_code == 400
            assert "演示 Provider 仅支持内置示例" in bad.json()["detail"]

            created = client.post("/api/runs", json={})
            assert created.status_code == 201, created.text
            run_id = created.json()["id"]
            assert created.json()["provider"] == "demo"
            assert created.json()["model"] == "scripted-deskflow-v1"

            run = _poll_run(client, run_id)
            assert run["status"] == "completed", run.get("error")
            assert run["title"] == "DeskFlow 内部 IT 服务台"
            assert sum(1 for stage in run["stages"] if stage["status"] == "completed") == 7
            stages = {stage["stage_id"]: stage for stage in run["stages"]}
            assert list(stages) == ["requirements", "product", "ui_design", "frontend", "backend", "qa", "devops"]
            assert all(stage["status"] == "completed" for stage in run["stages"])
            assert all(stage["attempt"] == 1 for stage in run["stages"])
            assert all(len(stage["checks"]) >= 4 for stage in run["stages"])
            assert all(all(check["passed"] for check in stage["checks"]) for stage in run["stages"])
            assert len(run["artifacts"]) == 13

            # The real pytest subprocess produced 46 passing tests inside the generated workspace.
            report_artifact = next(item for item in run["artifacts"] if item["name"] == "test-results.json")
            report_record = client.get(f"/api/artifacts/{report_artifact['id']}")
            assert report_record.status_code == 200
            report_payload = report_record.json()
            assert "path" not in report_payload
            report = json.loads(report_payload["content"])
            assert report["ok"] is True
            assert report["total"] == 46
            assert report["passed"] == 46
            assert report["failed"] == 0
            assert report["errors"] == 0
            assert report["version"] == 1
            assert all(case["status"] == "passed" for case in report["cases"])

            deployment_artifact = next(item for item in run["artifacts"] if item["name"] == "deployment.json")
            deployment = json.loads(client.get(f"/api/artifacts/{deployment_artifact['id']}").json()["content"])
            assert deployment["status"] == "healthy"
            assert deployment["url"].startswith("http://127.0.0.1:")
            passed_checks = [check for check in deployment["checks"] if check["passed"]]
            assert len(passed_checks) == len(deployment["checks"]) >= 5
            assert {"health", "homepage", "openapi", "tickets_api", "stats_api"} <= {check["name"] for check in passed_checks}
            with httpx.Client(timeout=3.0, trust_env=False) as http:
                home = http.get(deployment["url"] + "/")
                assert home.status_code == 200
                assert "DeskFlow" in home.text
                assert http.get(deployment["url"] + "/api/health").json()["status"] == "ok"

            meta = client.get("/api/meta").json()
            assert meta["provider"]["provider"] == "demo"
            assert "api_key" not in meta["provider"]
            assert len(meta["stages"]) == 7
            assert meta["demo_brief"]["preset"] == "deskflow"
            assert meta["stats"]["runs"] == 1
            assert meta["stats"]["completed"] == 1
            assert meta["stats"]["failed"] == 0
            assert meta["stats"]["success_rate"] == 100.0

            runs = client.get("/api/runs").json()
            assert [item["id"] for item in runs] == [run_id]
            assert runs[0]["artifact_count"] == 13
            assert runs[0]["completed_stages"] == 7

            # Completed runs cannot be resumed; conflicts are explicit.
            conflict = client.post(f"/api/runs/{run_id}/resume")
            assert conflict.status_code == 409
            assert "无需恢复" in conflict.json()["detail"]

            # Stop the deployed instance and verify it really stops accepting connections.
            stopped = client.post(f"/api/runs/{run_id}/stop")
            assert stopped.status_code == 200
            assert stopped.json()["status"] == "stopped"
            old_pid = stopped.json()["pid"]
            _assert_server_stopped(stopped.json()["url"])
            stopped_again = client.post(f"/api/runs/{run_id}/stop")
            assert stopped_again.status_code == 200
            assert stopped_again.json()["status"] == "stopped"

            # Simulate a failed DevOps stage from a previous process, then resume through the API.
            with sqlite3.connect(settings.db_path) as conn:
                conn.execute(
                    "UPDATE stages SET status = 'pending', summary = '', handoff = '', started_at = NULL, "
                    "finished_at = NULL, checks_json = '[]' WHERE run_id = ? AND stage_id = 'devops'",
                    (run_id,),
                )
                conn.execute(
                    "UPDATE runs SET status = 'failed', error = '模拟：DevOps 阶段被中断', finished_at = NULL WHERE id = ?",
                    (run_id,),
                )
            resumed = client.post(
                f"/api/runs/{run_id}/resume",
                json={"note": "仅重新执行 DevOps：请部署并确认健康检查，不要改动已完成阶段的产物。"},
            )
            assert resumed.status_code == 200, resumed.text
            assert resumed.json()["status"] in {"queued", "running"}
            final = _poll_run(client, run_id)
            assert final["status"] == "completed", final.get("error")
            final_stages = {stage["stage_id"]: stage for stage in final["stages"]}
            assert final_stages["devops"]["attempt"] == 2
            assert final_stages["devops"]["status"] == "completed"
            assert final_stages["qa"]["attempt"] == 1
            assert final_stages["requirements"]["attempt"] == 1
            resumed_events = [event for event in final["events"] if event["type"] == "run_resumed"]
            assert len(resumed_events) == 1
            assert resumed_events[0]["data"]["start_stage"] == "devops"
            note_events = [event for event in final["events"] if event["type"] == "run_resume_note"]
            assert len(note_events) == 1
            assert "仅重新执行 DevOps" in note_events[0]["data"]["preview"]
            new_deployment_artifact = next(
                item for item in final["artifacts"] if item["name"] == "deployment.json"
            )
            new_deployment = json.loads(
                client.get(f"/api/artifacts/{new_deployment_artifact['id']}").json()["content"]
            )
            assert new_deployment["status"] == "healthy"
            assert new_deployment_artifact["version"] == 2
            assert new_deployment["pid"] != old_pid
            with httpx.Client(timeout=3.0, trust_env=False) as http:
                assert http.get(new_deployment["url"] + "/api/health").status_code == 200
            meta_after = client.get("/api/meta").json()
            assert meta_after["stats"]["runs"] == 1
            assert meta_after["stats"]["completed"] == 1
            assert meta_after["stats"]["success_rate"] == 100.0
            assert client.get("/api/docs").status_code == 200
    finally:
        if run_id:
            try:
                service.wait_for_thread(run_id, timeout=60)
            except Exception:
                pass
            try:
                service.stop_run(run_id)
            except Exception:
                pass

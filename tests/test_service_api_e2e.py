"""End-to-end API test: SubAgent orchestration, workspace files, follow-up, and export."""

from __future__ import annotations

import time
import zipfile
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from multijagent.service import RunService
from multijagent.web.app import create_app

pytestmark = pytest.mark.integration


def _poll_run(client: TestClient, run_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    latest: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        latest = response.json()
        if latest["status"] in {"completed", "failed", "interrupted", "cancelled"}:
            return latest
        time.sleep(0.15)
    raise AssertionError(f"run did not finish in {timeout}s; last status={latest.get('status')}")


def test_subagent_delivery_via_http_api_followup_and_export(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/runs/run-does-not-exist").status_code == 404
        assert client.post("/api/runs/run-does-not-exist/resume").status_code == 404

        created = client.post(
            "/api/runs",
            json={"goal": "设计并实现一个支持优先级排序的任务模块，附带单元测试。"},
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["id"]
        assert created.json()["provider"] == "demo"
        assert created.json()["model"] == "scripted-subagent-v1"

        run = _poll_run(client, run_id)
        assert run["status"] == "completed", run.get("error")
        assert "任务完成汇总" in run["final_response"]
        assert len(run["subagents"]) == 3

        # Workspace file browsing API
        files = client.get(f"/api/runs/{run_id}/files").json()
        paths = {f["path"] for f in files}
        assert {"app/solution.py", "tests/test_solution.py", "README.md"} <= paths

        file_content = client.get(f"/api/runs/{run_id}/files/content", params={"path": "app/solution.py"})
        assert file_content.status_code == 200
        assert "TaskManager" in file_content.json()["content"]

        # Follow-up multi-turn continuation
        fu = client.post(
            f"/api/runs/{run_id}/followup",
            json={"message": "请补充一个按优先级过滤的方法"},
        )
        assert fu.status_code == 200
        run_after = _poll_run(client, run_id)
        assert run_after["status"] == "completed"
        assert "后续追问处理完成" in run_after["final_response"]

        # Export zip
        export_resp = client.get(f"/api/runs/{run_id}/export")
        assert export_resp.status_code == 200
        with zipfile.ZipFile(BytesIO(export_resp.content)) as zf:
            names = set(zf.namelist())
            assert "run-summary.json" in names
            assert "workspace/app/solution.py" in names

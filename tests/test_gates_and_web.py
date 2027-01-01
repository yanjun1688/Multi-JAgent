from __future__ import annotations

from fastapi.testclient import TestClient

from multijagent.service import RunService
from multijagent.web.app import create_app


def test_api_contract_is_intact(settings) -> None:
    """后端为纯 API 服务：前端资源断言已迁往 frontend 工程，此处只校验 API 契约。"""
    service = RunService(settings)
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert client.get("/api/ready").status_code == 200

        meta = client.get("/api/meta").json()
        assert meta["app"] == "Multi-JAgent"
        assert meta["version"] == "2.0.0"
        assert meta["provider"]["provider"] == "demo"
        assert len(meta["subagent_profiles"]) >= 6
        assert client.get("/api/docs").status_code == 200
        schema = client.get("/openapi.json").json()
        assert "/api/runs" in schema["paths"]
        assert "/api/runs/{run_id}/followup" in schema["paths"]
        assert "/api/runs/{run_id}/files" in schema["paths"]
        assert "/api/artifacts/{artifact_id}" in schema["paths"]

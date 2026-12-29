from __future__ import annotations

import json
from importlib import resources

from fastapi.testclient import TestClient

from multijagent.gates import evaluate_gate
from multijagent.service import RunService
from multijagent.storage import Workspace
from multijagent.web.app import create_app


def _new_service_run(settings):
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    return service, run, Workspace(run["workspace_path"])


def test_gates_fail_closed_when_deliverables_are_missing(settings) -> None:
    service, run, workspace = _new_service_run(settings)
    for stage_id in ("requirements", "product", "ui_design", "frontend", "backend", "qa", "devops"):
        result = evaluate_gate(stage_id, run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
        assert result.passed is False, stage_id
        assert result.checks, stage_id
        assert any(not check.passed for check in result.checks), stage_id


def test_frontend_gate_checks_real_files_and_substance(settings) -> None:
    service, run, workspace = _new_service_run(settings)
    workspace.write_text(
        "frontend",
        "app/static/index.html",
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>Gate Fixture</title>'
        '<link rel="stylesheet" href="/static/styles.css"></head><body><div id="app"></div>'
        '<script src="/static/app.js" defer></script></body></html>',
    )
    workspace.write_text("frontend", "app/static/styles.css", "body { color: #111; }\n" * 40)
    workspace.write_text("frontend", "app/static/app.js", "async function boot() { await fetch('/api/tickets'); }\n" * 30)
    failed = evaluate_gate("frontend", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert not failed.passed
    failed_checks = {check.name for check in failed.checks if not check.passed}
    assert "css_substance" in failed_checks  # @media and :focus-visible are still missing

    workspace.write_text(
        "frontend",
        "app/static/styles.css",
        "body { color: #111; }\n@media (max-width: 600px) { body { color: #000; } }\n:focus-visible { outline: 2px solid #000; }\n" * 20,
    )
    passed = evaluate_gate("frontend", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert passed.passed, [(check.name, check.detail) for check in passed.checks if not check.passed]


def test_qa_gate_requires_a_trusted_test_report(settings) -> None:
    service, run, workspace = _new_service_run(settings)
    service.artifacts.write_text(
        run_id=run["id"], stage_id="qa", version=1, name="test-plan.md", content="# 测试计划\n\n" + "覆盖验收标准。" * 60
    )
    workspace.write_text("qa", "tests/test_api.py", "def test_health():\n    assert True\n" * 15)
    workspace.write_text("qa", "tests/test_ui.py", "def test_ui():\n    assert True\n" * 15)
    result = evaluate_gate("qa", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert not result.passed
    by_name = {check.name: check for check in result.checks}
    assert by_name["test_report_valid"].passed is False
    assert "run_tests" in by_name["test_report_valid"].detail

    report = {"ok": True, "total": 2, "passed": 2, "failed": 0, "errors": 0, "skipped": 0, "version": 1}
    service.artifacts.write_text(
        run_id=run["id"], stage_id="qa", version=1, name="test-results.json", content=json.dumps(report)
    )
    passed = evaluate_gate("qa", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert passed.passed, [(check.name, check.detail) for check in passed.checks if not check.passed]


def test_devops_gate_rejects_unhealthy_deployment(settings) -> None:
    service, run, workspace = _new_service_run(settings)
    for path, text in {
        "Dockerfile": "FROM python:3.12-slim\nRUN pip install uvicorn\nHEALTHCHECK CMD true\n",
        "docker-compose.yml": "services:\n  app:\n    build: .\n    environment:\n      DESKFLOW_DB: /data/x.db\nvolumes:\n  app-data:\n",
        ".dockerignore": ".git\n.venv\n",
        ".github/workflows/ci.yml": "run: pytest\nrun: docker build -t app .\n",
        "deploy/runbook.md": "# Runbook\n\n" + "发布、监控与回滚步骤。" * 80,
    }.items():
        workspace.write_text("devops", path, text)
    service.artifacts.write_text(
        run_id=run["id"],
        stage_id="devops",
        version=1,
        name="deployment.json",
        content=json.dumps({"status": "unhealthy", "url": "", "checks": [], "error": "port in use"}),
    )
    result = evaluate_gate("devops", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert not result.passed
    assert {check.name for check in result.checks if not check.passed} == {"deployment_healthy"}


def test_dashboard_assets_are_self_contained_and_safe(settings) -> None:
    service = RunService(settings)
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert 'id="app"' in home.text
        assert "/static/app.js" in home.text and "/static/styles.css" in home.text
        assert 'src="http' not in home.text and 'href="http' not in home.text
        js = client.get("/static/app.js")
        css = client.get("/static/styles.css")
        assert js.status_code == 200 and len(js.text) > 30_000
        assert css.status_code == 200 and len(css.text) > 20_000
        javascript = js.text
        for required in (
            "function escapeHtml",
            "escapeHtml(run.title)",
            "sandbox=\"\"",
            "renderMarkdown",
            "MJBLOCKPLACEHOLDER",
            "role=\"dialog\"",
            "aria-modal=\"true\"",
            "/api/runs",
            "/api/artifacts/",
            "artifact-mode",
            "window.addEventListener('hashchange'",
        ):
            assert required in javascript, required
        for banned in ("eval(", "new Function(", "innerHTML = record.content", "cdn.jsdelivr", "unpkg.com"):
            assert banned not in javascript
        # Literal URLs appear only as documentation/example text, never as fetched or embedded assets.
        assert 'fetch("http' not in javascript and "fetch('http" not in javascript
        assert 'src="http' not in javascript and 'href="http' not in javascript
        assert "cdn." not in javascript.lower()
        stylesheet = css.text
        assert ":focus-visible" in stylesheet
        assert "@media (max-width: 680px)" in stylesheet
        assert "prefers-reduced-motion" in stylesheet
        assert ".artifact-drawer" in stylesheet and ".stage-stepper" in stylesheet
        assert "/api/meta" not in home.text
        meta = client.get("/api/meta").json()
        assert meta["app"] == "Multi-JAgent"
        assert meta["version"] == "2.0.0"
        assert meta["provider"]["provider"] == "demo"
        assert len(meta["stages"]) == 7
        assert all(stage["tools"] and stage["deliverables"] for stage in meta["stages"])
        assert client.get("/api/docs").status_code == 200
        schema = client.get("/openapi.json").json()
        assert "/api/runs" in schema["paths"]
        assert "/api/artifacts/{artifact_id}" in schema["paths"]


def test_bundled_demo_scenario_files_are_present() -> None:
    root = resources.files("multijagent.demo_scenario")
    for name in ("scenario.json",):
        assert root.joinpath(name).is_file()
    for name in ("requirements.md", "requirements.json", "product.md", "backlog.json", "contracts.md", "design-system.json", "ui-spec.md", "wireframe.html", "test-plan.md"):
        assert root.joinpath("artifacts", name).is_file(), name
    for path in ("app/main.py", "app/static/index.html", "app/static/styles.css", "app/static/app.js", "tests/test_api.py", "Dockerfile"):
        *parents, filename = path.split("/")
        assert root.joinpath("files", *parents, filename).is_file(), path

"""Product-hardening features: cancellation, export, readiness and model budgets."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import zipfile
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient

from multijagent.agents.base import _assistant_message, compact_history, prune_successful_write_rounds
from multijagent.export import build_run_export
from multijagent.gates import evaluate_gate
from multijagent.orchestrator import Orchestrator
from multijagent.providers.base import LLMProvider, LLMResponse, ToolCall
from multijagent.providers.openai_compat import OpenAICompatibleProvider
from multijagent.service import ConflictError, RunService
from multijagent.storage import Workspace
from multijagent.tools.deployment import DeploymentManager
from multijagent.tools.toolbox import _content_arg
from multijagent.web.app import create_app


def test_successful_write_rounds_are_pruned_and_old_turns_compact() -> None:
    response = LLMResponse(
        tool_calls=[
            ToolCall(
                id="w1",
                name="write_file",
                arguments={"path": "app/static/app.js", "content": "x" * 5000},
            ),
            ToolCall(id="r1", name="read_file", arguments={"path": "app/main.py"}),
        ]
    )
    assistant = _assistant_message(response)
    first_args = json.loads(assistant["tool_calls"][0]["function"]["arguments"])
    assert first_args["path"] == "app/static/app.js"
    assert first_args["content"] == "x" * 5000  # real protocol arguments stay intact
    assert json.loads(assistant["tool_calls"][1]["function"]["arguments"]) == {"path": "app/main.py"}

    # Two write-heavy generations in a row previously doubled every prompt.
    # A fully successful round is now replaced by a plain system note.
    first_round: list[dict] = [
        {"role": "system", "content": "S" * 100},
        {"role": "user", "content": "U" * 100},
    ]
    start = len(first_round)
    first_round.append(_assistant_message(response))
    first_round.append(
        {
            "role": "tool",
            "tool_call_id": "w1",
            "name": "write_file",
            "content": json.dumps({"ok": True, "path": "app/static/app.js"}),
        }
    )
    first_round.append(
        {
            "role": "tool",
            "tool_call_id": "r1",
            "name": "read_file",
            "content": json.dumps({"ok": True, "path": "app/main.py", "content": "R" * 5000}),
        }
    )
    before_prune = len(json.dumps(first_round, ensure_ascii=False))
    assert prune_successful_write_rounds(first_round, start) is True
    assert len(first_round) == 3
    assert first_round[2]["role"] == "system"
    assert "write_file(app/static/app.js, 5000 字符)" in first_round[2]["content"]
    assert "x" * 50 not in first_round[2]["content"]
    assert len(json.dumps(first_round, ensure_ascii=False)) < before_prune
    assert first_round[0]["content"] == "S" * 100

    # Failed writes are kept verbatim so the model can see and repair them.
    failed: list[dict] = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    failed_response = LLMResponse(
        tool_calls=[ToolCall(id="w2", name="write_file", arguments={"path": "app/x.py", "content": "y" * 5000})]
    )
    failed.append(_assistant_message(failed_response))
    failed.append(
        {
            "role": "tool",
            "tool_call_id": "w2",
            "name": "write_file",
            "content": json.dumps({"ok": False, "error": "permission denied"}),
        }
    )
    assert prune_successful_write_rounds(failed, 2) is False
    assert failed[2]["role"] == "assistant" and json.loads(failed[2]["tool_calls"][0]["function"]["arguments"])["content"] == "y" * 5000

    messages: list[dict] = [
        {"role": "system", "content": "S" * 100},
        {"role": "user", "content": "U" * 100},
    ]
    for index in range(10):
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{index}",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": json.dumps({"path": f"f{index}.py"})},
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": f"c{index}",
                "name": "read_file",
                "content": json.dumps({"ok": True, "path": f"f{index}.py", "content": "Z" * 5000}),
            }
        )
    before = sum(len(json.dumps(message)) for message in messages)
    changed, old_size, new_size = compact_history(messages, budget=8000, keep_recent=4)
    assert changed is True
    assert old_size == before
    assert new_size < old_size
    assert messages[0]["content"] == "S" * 100  # system prompt is never compacted
    assert messages[1]["content"] == "U" * 100  # initial brief is never compacted
    assert len(messages[-1]["content"]) > 5000  # recent turns remain intact
    assert messages[2]["role"] == "system" and "较早的" in messages[2]["content"]
    assert messages[3]["role"] == "assistant"  # no orphan tool result at the cut
    assert new_size <= 8000


def test_backend_gate_accepts_router_prefix_style(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    workspace = Workspace(run["workspace_path"])
    workspace.write_text("backend", "app/__init__.py", '"""package"""\n')
    main_source = (
        "import os\n"
        "from fastapi import APIRouter, FastAPI\n\n"
        "def create_app(db_path=None, *, seed=True):\n"
        "    app = FastAPI()\n"
        "    router = APIRouter(prefix=\"/api\")\n"
        "    @router.get(\"/health\")\n"
        "    def health():\n"
        "        return {\"status\": \"ok\"}\n"
        "    app.include_router(router)\n"
        "    _ = os.getenv(\"DESKFLOW_DB\")\n"
        "    return app\n\n"
        "app = create_app()\n"
        "# " + ("router-style contract padding " * 16) + "\n"
    )
    assert len(main_source) >= 400
    workspace.write_text("backend", "app/main.py", main_source)
    workspace.write_text("backend", "requirements.txt", "fastapi>=0.115\nuvicorn>=0.30\n")
    result = evaluate_gate("backend", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert result.passed, [(check.name, check.detail) for check in result.checks if not check.passed]


def test_legacy_business_smoke_probes_are_optional_for_authenticated_apps() -> None:
    class FakeResponse:
        def __init__(self, status: int, *, json_data: object = None, html: bool = False) -> None:
            self.status_code = status
            self._json = json_data
            self.headers = {"content-type": "text/html; charset=utf-8" if html else "application/json"}
            self.content = (b"<html>" + b"x" * 300 + b"</html>") if html else json.dumps(json_data).encode()

        def json(self) -> object:
            return self._json

    class FakeHTTP:
        def get(self, url: str) -> FakeResponse:
            path = url.removeprefix("http://example.test")
            if path == "/":
                return FakeResponse(200, html=True)
            if path == "/openapi.json":
                return FakeResponse(
                    200,
                    json_data={"paths": {"/api/health": {}, "/api/tickets": {"get": {}}, "/api/stats": {"get": {}}}},
                )
            if path in {"/api/tickets", "/api/stats"}:
                return FakeResponse(401, json_data={"error": {"code": "UNAUTHENTICATED"}})
            raise AssertionError(path)

    checks = DeploymentManager._run_smoke_checks(object.__new__(DeploymentManager), FakeHTTP(), "http://example.test")
    by_name = {check["name"]: check for check in checks}
    assert by_name["homepage"]["passed"] and not by_name["homepage"]["optional"]
    assert by_name["openapi"]["passed"] and not by_name["openapi"]["optional"]
    assert by_name["tickets_api"]["optional"] is True
    assert by_name["tickets_api"]["passed"] is False
    assert by_name["stats_api"]["optional"] is True
    required = [check for check in checks if not check.get("optional")]
    assert len(required) >= 2 and all(check["passed"] for check in required)


def test_devops_gate_accepts_healthy_deployment_with_failed_optional_probes(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    workspace = Workspace(run["workspace_path"])
    for path, text in {
        "Dockerfile": "FROM python:3.12-slim\nRUN pip install uvicorn\nHEALTHCHECK CMD true\n",
        "docker-compose.yml": "services:\n  app:\n    build: .\n    environment:\n      DESKFLOW_DB: /data/x.db\nvolumes:\n  app-data:\n",
        ".dockerignore": ".git\n.venv\n",
        ".github/workflows/ci.yml": "run: pytest\nrun: docker build -t app .\n",
        "deploy/runbook.md": "# Runbook\n\n" + "发布、监控与回滚步骤。" * 80,
    }.items():
        workspace.write_text("devops", path, text)
    checks = [
        {"name": "health", "passed": True},
        {"name": "homepage", "passed": True},
        {"name": "openapi", "passed": True},
        {"name": "tickets_api", "passed": False, "optional": True, "detail": "HTTP 401"},
        {"name": "stats_api", "passed": False, "optional": True, "detail": "HTTP 401"},
    ]
    service.artifacts.write_text(
        run_id=run["id"],
        stage_id="devops",
        version=1,
        name="deployment.json",
        content=json.dumps({"status": "healthy", "url": "http://127.0.0.1:9999", "checks": checks}),
    )
    result = evaluate_gate("devops", run_id=run["id"], artifacts=service.artifacts, workspace=workspace)
    assert result.passed, [(check.name, check.detail) for check in result.checks if not check.passed]


def test_compaction_placeholder_can_never_be_persisted_as_real_content(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    workspace = Workspace(run["workspace_path"])
    placeholder = "<45880 字符已写入磁盘，此处从历史中省略；如确需再次查看，请使用读取工具>"
    with pytest.raises(ValueError, match="占位符"):
        workspace.write_text("backend", "app/main.py", placeholder)
    with pytest.raises(ValueError, match="占位符"):
        service.artifacts.write_text(
            run_id=run["id"], stage_id="requirements", version=1, name="requirements.md", content=placeholder
        )
    # A real, complete file with unrelated content is still accepted.
    workspace.write_text("backend", "app/main.py", "print('real content')\n")
    assert workspace.read_text("app/main.py")["content"] == "print('real content')\n"
    with pytest.raises(ValueError, match="不能直接复用"):
        _content_arg({"path": "app/main.py", "content_chars": 10, "content_omitted": True})


def test_delivery_export_contains_evidence_and_excludes_secrets(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    workspace = Workspace(run["workspace_path"])
    service.artifacts.write_text(
        run_id=run["id"],
        stage_id="requirements",
        version=1,
        name="requirements.md",
        content="# 需求\n\n这是一个用于导出测试的需求文档。\n",
    )
    workspace.write_text("frontend", "app/static/index.html", '<div id="app">hello</div>')
    workspace.write_text("backend", "app/main.py", "print('export me')\n")
    root = workspace.root
    (root / ".env").write_text("LLM_API_KEY=TOP_SECRET_VALUE\n", encoding="utf-8")
    (root / ".env.example").write_text("LLM_API_KEY=\n", encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "local.db").write_text("sqlite-local-secret", encoding="utf-8")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "leak.pyc").write_bytes(b"not-a-real-pyc")

    data, filename = build_run_export(service.db, settings.runs_dir, run["id"])
    assert filename == f"{run['id']}-delivery.zip"
    archive = zipfile.ZipFile(BytesIO(data))
    names = set(archive.namelist())
    assert {"README.txt", "run-summary.json"} <= names
    assert "artifacts/requirements/v1/requirements.md" in names
    assert "workspace/app/static/index.html" in names
    assert "workspace/app/main.py" in names
    assert "workspace/.env.example" in names
    assert "workspace/.env" not in names
    assert "workspace/data/local.db" not in names
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)
    summary = json.loads(archive.read("run-summary.json"))
    assert summary["id"] == run["id"]
    assert "workspace_path" not in summary
    assert summary["workspace_root"] == "workspace"
    export_artifact = next(item for item in summary["artifacts"] if item["name"] == "requirements.md")
    assert export_artifact["archive_path"] == "artifacts/requirements/v1/requirements.md"
    combined = b"".join(archive.read(name) for name in names)
    assert b"TOP_SECRET_VALUE" not in combined
    assert b"sqlite-local-secret" not in combined
    assert archive.read("artifacts/requirements/v1/requirements.md").decode("utf-8").startswith("# 需求")
    with TestClient(create_app(settings, service=service)) as client:
        response = client.get(f"/api/runs/{run['id']}/export")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert "attachment" in response.headers["content-disposition"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert zipfile.ZipFile(BytesIO(response.content)).read("README.txt").startswith(b"Multi-JAgent")
        missing = client.get("/api/runs/run-missing/export")
        assert missing.status_code == 404


def test_readiness_cancel_and_cancel_endpoint(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    app = create_app(settings, service=service)
    run = service.create_run(service.demo_brief())
    with TestClient(app) as client:
        ready = client.get("/api/ready")
        assert ready.status_code == 200
        payload = ready.json()
        assert payload["status"] == "ready"
        assert payload["database"] == "ok"
        assert payload["provider"] == "demo"
        assert payload["version"] == "2.0.0"
        assert ready.headers["x-content-type-options"] == "nosniff"
        assert ready.headers["x-frame-options"] == "DENY"
        assert ready.headers["referrer-policy"] == "no-referrer"
        assert ready.headers["cache-control"] == "no-store"
        assert client.get("/api/health").headers["cache-control"] == "no-store"
        cancelled = client.post(f"/api/runs/{run['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        body = cancelled.json()
        assert body["status"] == "cancelled"
        assert body["cancel_requested"] is True
        assert "取消" in (body["error"] or "")
        refreshed = client.get(f"/api/runs/{run['id']}").json()
        assert refreshed["status"] == "cancelled"
        assert any(event["type"] == "run_cancel_requested" for event in refreshed["events"])
        assert any(event["type"] == "run_cancelled" for event in refreshed["events"])

        again = client.post(f"/api/runs/{run['id']}/cancel")
        assert again.status_code == 409
        unknown = client.post("/api/runs/run-missing/cancel")
        assert unknown.status_code == 404


def test_sse_stream_replays_events_and_ends_for_terminal_run(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    app = create_app(settings, service=service)
    run = service.create_run(service.demo_brief())
    service.db.add_event(run["id"], "stage_completed", "测试事件")
    service.db.finish_run(run["id"], "failed", "模拟失败，用于 SSE 测试")
    with TestClient(app) as client:
        assert client.get("/api/runs/run-missing/events/stream").status_code == 404
        with client.stream("GET", f"/api/runs/{run['id']}/events/stream?after=0") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            body = "\n".join(response.iter_lines())
        assert "run_created" in body
        assert "stage_completed" in body
        assert "event: stream_end" in body
        assert '"status": "failed"' in body


def test_optional_access_token_protects_api_and_supports_login_cookie(make_settings) -> None:
    settings = make_settings(access_token="test-access-token")
    service = RunService(settings)
    service.create_run(service.demo_brief())
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/ready").status_code == 200
        status = client.get("/api/auth/status").json()
        assert status == {"required": True, "authenticated": False}
        protected = client.get("/api/meta")
        assert protected.status_code == 401
        assert "需要访问令牌" in protected.json()["detail"]
        assert client.get("/api/runs").status_code == 401
        assert client.get("/api/docs").status_code == 401
        assert client.get("/static/app.js").status_code == 200  # shell assets remain public

        wrong = client.post("/api/auth/login", json={"token": "not-the-token"})
        assert wrong.status_code == 401
        assert wrong.json()["detail"] == "访问令牌不正确"
        login = client.post("/api/auth/login", json={"token": "test-access-token"})
        assert login.status_code == 200
        assert login.json()["ok"] is True
        assert "httponly" in login.headers["set-cookie"].lower()
        assert "samesite=strict" in login.headers["set-cookie"].lower()
        assert client.get("/api/meta").status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is True

        client.cookies.clear()
        by_header = client.get("/api/runs", headers={"Authorization": "Bearer test-access-token"})
        assert by_header.status_code == 200
        assert len(by_header.json()) == 1
        assert client.get("/api/runs", headers={"Authorization": "Bearer wrong"}).status_code == 401

        assert client.post("/api/auth/login", json={"token": "test-access-token"}).status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/meta").status_code == 401


class _BlockingProvider(LLMProvider):
    name = "test-blocking"
    model = "blocking-model"

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self._stage = ""

    def begin_stage(self, stage_id: str) -> None:
        self._stage = stage_id

    def chat(self, messages, tools):  # noqa: ARG002
        self.started.set()
        if not self.release.wait(5.0):
            raise RuntimeError("test release timeout")
        return LLMResponse(
            content="",
            tool_calls=[ToolCall(id="finish_1", name="finish_stage", arguments={"status": "completed", "summary": "不应被接受：已取消"})],
        )


class _BudgetBurningProvider(LLMProvider):
    name = "test-budget"
    model = "budget-model"

    def chat(self, messages, tools):  # noqa: ARG002
        return LLMResponse(
            content="",
            tool_calls=[ToolCall(id="r1", name="read_artifact", arguments={"name": "does-not-exist.json"})],
            usage={"prompt_tokens": 300, "completion_tokens": 200, "total_tokens": 500},
        )


def test_token_budget_is_a_hard_stop_without_rework(make_settings) -> None:
    settings = make_settings(max_total_tokens=100, max_rework_cycles=2)
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    orchestrator = Orchestrator(
        settings,
        service.db,
        service.artifacts,
        test_runner=service.test_runner,
        deployment_manager=service.deployment_manager,
        provider_factory=lambda: _BudgetBurningProvider(),
    )
    result = orchestrator.run(run["id"])
    assert result["status"] == "failed"
    assert "Token 预算" in (result.get("error") or "")
    stages = {stage["stage_id"]: stage for stage in result["stages"]}
    assert stages["requirements"]["status"] == "failed"
    assert stages["requirements"]["attempt"] == 1
    assert stages["requirements"]["checks"][-1]["name"] == "token_budget"
    assert stages["product"]["status"] == "pending"
    assert not any(event["type"] == "rework_requested" for event in result["events"])
    assert result["input_tokens"] == 300
    assert result["output_tokens"] == 200
    assert any(event["type"] == "run_failed" and event["data"].get("reason") == "token_budget" for event in result["events"])


def test_orchestrator_cancels_cooperatively_between_model_calls(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(service.demo_brief())
    provider = _BlockingProvider()
    orchestrator = Orchestrator(
        settings,
        service.db,
        service.artifacts,
        test_runner=service.test_runner,
        deployment_manager=service.deployment_manager,
        provider_factory=lambda: provider,
    )
    result_box: list[dict] = []

    def worker() -> None:
        result_box.append(orchestrator.run(run["id"]))

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    assert provider.started.wait(5.0), "provider was never called"
    assert service.db.request_cancel(run["id"]) is True
    assert service.db.is_cancel_requested(run["id"]) is True
    provider.release.set()
    thread.join(8.0)
    assert not thread.is_alive(), "orchestrator did not stop after cancellation"

    result = result_box[0]
    assert result["status"] == "cancelled"
    stages = {stage["stage_id"]: stage for stage in result["stages"]}
    assert stages["requirements"]["status"] == "cancelled"
    assert stages["requirements"]["summary"] == "用户已取消运行"
    assert stages["product"]["status"] == "pending"
    assert stages["product"]["attempt"] == 0
    assert service.artifacts.read_latest(run["id"], "devops", "deployment.json") is None
    event_types = [event["type"] for event in result["events"]]
    assert "run_cancelled" in event_types
    assert "run_completed" not in event_types

    service.db.set_run_queued(run["id"])
    assert service.db.is_cancel_requested(run["id"]) is False
    assert service.db.get_run(run["id"])["status"] == "queued"


def test_database_adds_cancel_column_to_legacy_v1_database(tmp_path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE runs (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, task_json TEXT NOT NULL, provider TEXT NOT NULL,
                model TEXT NOT NULL, status TEXT NOT NULL, current_stage TEXT, error TEXT,
                workspace_path TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,
                updated_at TEXT NOT NULL, finished_at TEXT, input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0, meta_json TEXT NOT NULL DEFAULT '{}'
            );
            INSERT INTO runs (id, title, task_json, provider, model, status, workspace_path, created_at, updated_at)
            VALUES ('legacy-run', 'Legacy', '{"title":"Legacy","description":"legacy database row","target_users":[],"constraints":[]}',
                    'demo', 'scripted', 'completed', '/tmp/ws', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
    from multijagent.db import Database

    db = Database(path)
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(runs)").fetchall()}
    assert "cancel_requested" in columns
    legacy = db.get_run("legacy-run")
    assert legacy is not None
    assert legacy["status"] == "completed"
    assert legacy["cancel_requested"] is False


def test_recovery_skips_runs_owned_by_a_live_process(make_settings, monkeypatch) -> None:
    settings = make_settings()
    service = RunService(settings)
    live = service.create_run(service.demo_brief())
    dead = service.create_run(service.demo_brief())
    service.db.start_stage(live["id"], "requirements")
    service.db.start_stage(dead["id"], "requirements")
    service.db.set_worker_pid(live["id"], os.getpid())
    service.db.set_worker_pid(dead["id"], 99999999)
    monkeypatch.setattr("multijagent.db._pid_alive", lambda pid: pid == os.getpid())
    assert service.recover_interrupted() == 1
    live_after = service.db.get_run(live["id"])
    dead_after = service.db.get_run(dead["id"])
    assert live_after["status"] == "running"
    assert live_after["stages"][0]["status"] == "running"
    assert dead_after["status"] == "interrupted"
    assert dead_after["stages"][0]["status"] == "interrupted"


def test_openai_provider_token_budget_reasoning_and_retry_after() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "length", "message": {"content": "partial", "reasoning_content": "hidden reasoning"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            },
        )

    provider = OpenAICompatibleProvider(
        api_key="k",
        base_url="https://example.test/v1",
        model="mock-model",
        max_tokens=12345,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    response = provider.chat([{"role": "user", "content": "hi"}], [])
    assert captured["payload"]["max_tokens"] == 12345
    assert response.finish_reason == "length"
    assert response.reasoning_content == "hidden reasoning"
    provider.close()

    calls = {"n": 0}
    sleeps: list[float] = []

    def rate_limited(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3"}, text="slow down")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = OpenAICompatibleProvider(
        api_key="",
        base_url="https://example.test/v1/chat/completions",
        model="mock-model",
        max_retries=1,
        client=httpx.Client(transport=httpx.MockTransport(rate_limited)),
        sleep=sleeps.append,
    )
    assert provider.chat([{"role": "user", "content": "hi"}], []).content == "ok"
    assert sleeps == [3.0]
    assert calls["n"] == 2
    provider.close()


def test_conflict_error_class_is_stable_for_api_mapping() -> None:
    error = ConflictError("测试冲突")
    assert error.status_code == 409
    assert str(error) == "测试冲突"

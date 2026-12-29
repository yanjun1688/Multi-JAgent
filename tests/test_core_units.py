from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from multijagent.agents.prompts import ROLE_PROMPTS, build_system_prompt
from multijagent.cli import build_parser
from multijagent.config import load_settings
from multijagent.db import Database
from multijagent.models import AgentResult, Defect, TaskBrief
from multijagent.pipeline import STAGE_IDS, STAGES, STAGES_BY_ID
from multijagent.providers.base import LLMResponse, ProviderError, ToolCall
from multijagent.providers.demo import DemoProvider, is_demo_brief, load_demo_brief
from multijagent.providers.openai_compat import OpenAICompatibleProvider
from multijagent.storage import ArtifactStore, StorageError, Workspace
from multijagent.tools.toolbox import TOOL_SPECS


def test_stage_contract_has_seven_ordered_roles() -> None:
    assert STAGE_IDS == ("requirements", "product", "ui_design", "frontend", "backend", "qa", "devops")
    assert [stage.order for stage in STAGES] == [1, 2, 3, 4, 5, 6, 7]
    assert len({stage.monogram for stage in STAGES}) == 7
    for stage in STAGES:
        assert stage.required_artifacts or stage.required_files
        assert "finish_stage" in stage.tools
        assert stage.agent_name and stage.mission


def test_tool_permissions_are_least_privilege() -> None:
    assert STAGES_BY_ID["requirements"].tools == ("read_artifact", "write_artifact", "finish_stage")
    assert "write_file" not in STAGES_BY_ID["product"].tools
    assert "write_file" in STAGES_BY_ID["frontend"].tools
    assert "run_tests" not in STAGES_BY_ID["backend"].tools
    assert "run_tests" in STAGES_BY_ID["qa"].tools
    assert "deploy_local" not in STAGES_BY_ID["qa"].tools
    assert "deploy_local" in STAGES_BY_ID["devops"].tools
    for stage in STAGES:
        for tool in stage.tools:
            assert tool in TOOL_SPECS, f"{stage.id} references missing tool {tool}"
            schema = TOOL_SPECS[tool]["function"]["parameters"]
            assert schema["type"] == "object"
            assert "properties" in schema


def test_every_role_has_a_prompt_mentioning_finish_stage() -> None:
    for stage in STAGES:
        prompt = build_system_prompt(stage)
        assert stage.name in prompt
        assert "finish_stage" in prompt
        assert "不要暴露内部思维链" in prompt or "思维链" in prompt
        assert stage.id in ROLE_PROMPTS


def test_task_brief_strips_whitespace_and_rejects_bad_values() -> None:
    brief = TaskBrief(
        title="  TeamBoard  ",
        description="  Build a lightweight team objective tracker for internal use.  ",
        target_users=["  经理 ", "", "工程师"],
        constraints=["  本地部署  "],
    )
    assert brief.title == "TeamBoard"
    assert brief.target_users == ["经理", "工程师"]
    assert brief.constraints == ["本地部署"]
    with pytest.raises(ValidationError):
        TaskBrief(title="x", description="too short")
    with pytest.raises(ValidationError):
        TaskBrief(title="Valid title", description="This description is long enough.", target_users=["x" * 301])


def test_config_from_environment_and_validation(tmp_path, monkeypatch) -> None:
    for name in (
        "MULTIJ_PROVIDER",
        "MULTIJ_MODEL",
        "MULTIJ_BASE_URL",
        "MULTIJ_API_KEY",
        "LLM_MODEL_NAME",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "MULTIJ_MAX_TURNS",
        "MULTIJ_MAX_REWORK_CYCLES",
        "MULTIJ_PORT",
        "MULTIJ_DEPLOY_PORT",
        "MULTIJ_DATA_DIR",
        "MULTIJ_RUNS_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MULTIJ_PROVIDER", "openai")
    monkeypatch.setenv("MULTIJ_MODEL", "test-model")
    monkeypatch.setenv("MULTIJ_API_KEY", "secret-key")
    monkeypatch.setenv("MULTIJ_BASE_URL", "http://127.0.0.1:11434/v1/")
    monkeypatch.setenv("MULTIJ_MAX_TURNS", "7")
    monkeypatch.setenv("MULTIJ_DATA_DIR", "state")
    settings = load_settings(tmp_path)
    assert settings.provider == "openai"
    assert settings.model == "test-model"
    assert settings.base_url == "http://127.0.0.1:11434/v1"
    assert settings.max_turns == 7
    assert settings.data_dir == (tmp_path / "state").resolve()
    public = settings.public_dict()
    assert "api_key" not in public
    assert "secret-key" not in json.dumps(public)

    monkeypatch.setenv("MULTIJ_PROVIDER", "unknown")
    with pytest.raises(ValueError, match="demo 或 openai"):
        load_settings(tmp_path)
    monkeypatch.setenv("MULTIJ_PROVIDER", "demo")
    monkeypatch.setenv("MULTIJ_MAX_TURNS", "not-a-number")
    with pytest.raises(ValueError, match="整数"):
        load_settings(tmp_path)


def test_llm_generic_names_are_supported_and_take_precedence(tmp_path, monkeypatch) -> None:
    for name in (
        "MULTIJ_PROVIDER",
        "MULTIJ_MODEL",
        "MULTIJ_BASE_URL",
        "MULTIJ_API_KEY",
        "LLM_MODEL_NAME",
        "LLM_BASE_URL",
        "LLM_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_API_KEY", "llm-key")
    monkeypatch.setenv("LLM_MODEL_NAME", "deepseek-flash")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/")
    monkeypatch.setenv("MULTIJ_API_KEY", "legacy-key")
    monkeypatch.setenv("MULTIJ_MODEL", "legacy-model")
    monkeypatch.setenv("MULTIJ_BASE_URL", "https://legacy.example/v1")
    settings = load_settings(tmp_path)
    assert settings.provider == "openai"  # inferred from LLM_* when MULTIJ_PROVIDER is unset
    assert settings.api_key == "llm-key"
    assert settings.model == "deepseek-flash"
    assert settings.base_url == "https://api.deepseek.com"
    assert "llm-key" not in json.dumps(settings.public_dict())
    assert settings.public_dict()["api_key_configured"] is True
    monkeypatch.setenv("MULTIJ_PROVIDER", "demo")
    assert load_settings(tmp_path).provider == "demo"


def test_database_lifecycle_events_and_recovery(tmp_path) -> None:
    db = Database(tmp_path / "state.db")
    brief = load_demo_brief()
    run = db.create_run(run_id="run-unit", brief=brief, provider="demo", model="scripted-deskflow-v1", workspace_path=str(tmp_path / "ws"))
    assert run["status"] == "queued"
    assert len(run["stages"]) == 7
    assert all(stage["status"] == "pending" for stage in run["stages"])

    assert db.start_stage("run-unit", "requirements") == 1
    db.complete_stage("run-unit", "requirements", "ok", "next", [{"name": "x", "label": "x", "passed": True, "detail": ""}])
    db.add_event("run-unit", "stage_completed", "需求完成", stage_id="requirements", agent="requirements-agent")
    assert db.start_stage("run-unit", "product") == 1
    assert db.recover_interrupted() == 1
    recovered = db.get_run("run-unit")
    assert recovered is not None
    assert recovered["status"] == "interrupted"
    stage_status = {stage["stage_id"]: stage["status"] for stage in recovered["stages"]}
    assert stage_status["requirements"] == "completed"
    assert stage_status["product"] == "interrupted"
    assert db.event_count("run-unit") == 1

    db.reset_stages_from("run-unit", 1)
    after_reset = {stage["stage_id"]: stage["status"] for stage in db.get_run("run-unit")["stages"]}
    assert after_reset["requirements"] == "completed"
    assert after_reset["product"] == "pending"
    assert after_reset["devops"] == "pending"
    db.add_tokens("run-unit", 10, 20)
    assert db.get_run("run-unit")["input_tokens"] == 10
    db.finish_run("run-unit", "failed", error="boom")
    assert db.list_runs()[0]["status"] == "failed"


def test_artifact_store_versions_and_invalid_names(tmp_path) -> None:
    db = Database(tmp_path / "state.db")
    store = ArtifactStore(db, tmp_path / "runs")
    brief = load_demo_brief()
    db.create_run(run_id="run-art", brief=brief, provider="demo", model="m", workspace_path=str(tmp_path / "ws"))
    first = store.write_text(run_id="run-art", stage_id="requirements", version=1, name="requirements.json", content='{"v": 1}')
    second = store.write_text(run_id="run-art", stage_id="requirements", version=2, name="requirements.json", content='{"v": 2}')
    assert first["id"] != second["id"]
    assert store.read_latest("run-art", "requirements", "requirements.json") == '{"v": 2}'
    assert second["title"] == "需求结构化契约"
    assert second["media_type"] == "application/json"
    assert len(second["sha256"]) == 64
    for bad_name in ("../evil.json", "sub/evil.json", "", ".hidden", "a b.json"):
        with pytest.raises(StorageError):
            store.write_text(run_id="run-art", stage_id="requirements", version=1, name=bad_name, content="x")


def test_workspace_enforces_role_boundaries_and_path_sandbox(tmp_path) -> None:
    workspace = Workspace(tmp_path / "workspace")
    written = workspace.write_text("frontend", "app/static/index.html", "<div id='app'></div>")
    assert written["path"] == "app/static/index.html"
    assert workspace.read_text("app/static/index.html")["content"].startswith("<div")
    workspace.write_text("backend", "app/main.py", "print('ok')\n")
    workspace.write_text("backend", "requirements.txt", "fastapi\n")
    workspace.write_text("qa", "tests/test_api.py", "def test_ok():\n    assert True\n")
    workspace.write_text("devops", "Dockerfile", "FROM python:3.12-slim\n")
    workspace.write_text("devops", ".github/workflows/ci.yml", "name: ci\n")

    with pytest.raises(StorageError):
        workspace.write_text("frontend", "app/main.py", "hack")
    with pytest.raises(StorageError):
        workspace.write_text("backend", "app/static/app.js", "overwrite")
    with pytest.raises(StorageError):
        workspace.write_text("qa", "app/main.py", "test should not edit app")
    with pytest.raises(StorageError):
        workspace.write_text("requirements", "app/main.py", "docs role cannot write files")
    with pytest.raises(StorageError):
        workspace.read_text("../outside.txt")
    with pytest.raises(StorageError):
        workspace.write_text("frontend", "C:/Windows/win.ini", "x")
    data_dir = workspace.root / "data"
    data_dir.mkdir()
    (data_dir / "ignored.txt").write_text("x", encoding="utf-8")
    paths = {item["path"] for item in workspace.list_files()}
    assert "app/static/index.html" in paths
    assert "data/ignored.txt" not in paths
    assert workspace.exists("app/main.py")
    assert workspace.size("Dockerfile") > 0


def test_demo_provider_replays_all_roles_through_tools() -> None:
    provider = DemoProvider()
    expected = {
        "requirements": {"write_artifact", "finish_stage"},
        "product": {"write_artifact", "finish_stage"},
        "ui_design": {"write_artifact", "finish_stage"},
        "frontend": {"write_file", "finish_stage"},
        "backend": {"write_file", "finish_stage"},
        "qa": {"write_artifact", "write_file", "run_tests", "finish_stage"},
        "devops": {"write_file", "deploy_local", "finish_stage"},
    }
    for stage_id in STAGE_IDS:
        provider.begin_stage(stage_id)
        names = []
        for _ in range(8):
            response = provider.chat([], [])
            assert response.tool_calls or names, stage_id
            names.extend(call.name for call in response.tool_calls)
            if any(call.name == "finish_stage" for call in response.tool_calls):
                break
        assert expected[stage_id] <= set(names)
        assert names.count("finish_stage") == 1
        assert names[-1] == "finish_stage"
        assert set(names) <= set(STAGES_BY_ID[stage_id].tools)
    with pytest.raises(ProviderError):
        provider.begin_stage("unknown")


def test_demo_brief_is_validated_for_demo_provider() -> None:
    brief = load_demo_brief()
    assert brief.preset == "deskflow"
    assert is_demo_brief(brief.model_copy(deep=True)) is True
    assert is_demo_brief(brief.model_copy(update={"title": "另一个需求"})) is False
    assert is_demo_brief(brief.model_copy(update={"constraints": []})) is False


def _mock_openai(handler):
    return OpenAICompatibleProvider(
        api_key="secret",
        base_url="https://example.test/v1",
        model="mock-model",
        max_retries=2,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda _seconds: None,
    )


def test_openai_provider_sends_tools_and_parses_tool_calls() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "我来处理",
                            "tool_calls": [
                                {"id": "call_1", "type": "function", "function": {"name": "finish_stage", "arguments": "{\"status\":\"completed\",\"summary\":\"done\"}"}}
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            },
        )

    provider = _mock_openai(handler)
    tools = [TOOL_SPECS["finish_stage"]]
    result = provider.chat([{"role": "user", "content": "hi"}], tools)
    assert captured["url"] == "https://example.test/v1/chat/completions"
    assert captured["auth"] == "Bearer secret"
    assert captured["payload"]["model"] == "mock-model"
    assert captured["payload"]["tools"] == tools
    assert captured["payload"]["tool_choice"] == "auto"
    assert result.content == "我来处理"
    assert result.tool_calls[0].name == "finish_stage"
    assert result.tool_calls[0].arguments["summary"] == "done"
    assert result.usage["total_tokens"] == 17
    provider.close()


def test_openai_provider_retries_transient_status_then_succeeds() -> None:
    calls = {"count": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] < 3:
            return httpx.Response(503, text="try later")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    provider = OpenAICompatibleProvider(
        api_key="",
        base_url="https://example.test/v1",
        model="mock-model",
        max_retries=2,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    result = provider.chat([{"role": "user", "content": "hi"}], [])
    assert result.content == "ok"
    assert calls["count"] == 3
    assert sleeps == [1.0, 2.0]
    provider.close()


def test_openai_provider_reports_auth_errors_and_invalid_arguments() -> None:
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    provider = _mock_openai(unauthorized)
    with pytest.raises(ProviderError, match="401"):
        provider.chat([{"role": "user", "content": "hi"}], [])
    provider.close()

    def invalid_args(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"tool_calls": [{"id": "c", "type": "function", "function": {"name": "x", "arguments": "{not-json"}}]}}]},
        )

    provider = _mock_openai(invalid_args)
    parsed = provider.chat([{"role": "user", "content": "hi"}], [])
    assert parsed.tool_calls[0].parse_error
    assert parsed.tool_calls[0].arguments == {}
    provider.close()


def test_agent_result_requires_known_defect_shape() -> None:
    defect = Defect(target="backend", description="API 返回 500", evidence="tests.test_api::test_health")
    result = AgentResult(status="blocked", summary="发现后端缺陷", defects=[defect])
    assert result.defects[0].target == "backend"
    with pytest.raises(ValidationError):
        Defect(target="backend", description="")


def test_cli_parser_exposes_expected_commands() -> None:
    parser = build_parser()
    assert parser.parse_args(["run", "--demo"]).command == "run"
    assert parser.parse_args(["run", "--demo"]).demo is True
    assert parser.parse_args(["dashboard", "--port", "9000"]).port == 9000
    assert parser.parse_args(["status"]).run_id is None
    assert parser.parse_args(["resume", "run-x"]).run_id == "run-x"
    assert parser.parse_args(["agents"]).func is not None


def test_custom_llm_response_dataclass_is_importable_for_tests() -> None:
    response = LLMResponse(content="x", tool_calls=[ToolCall(id="1", name="finish_stage")])
    assert response.tool_calls[0].name == "finish_stage"
    assert TOOL_SPECS["finish_stage"]["function"]["parameters"]["required"] == ["status", "summary"]

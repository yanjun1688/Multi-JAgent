from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from multijagent.cli import build_parser
from multijagent.config import load_settings
from multijagent.db import Database
from multijagent.models import SubAgentReply, TaskBrief
from multijagent.providers.base import LLMResponse, ProviderError, ToolCall
from multijagent.providers.openai_compat import OpenAICompatibleProvider
from multijagent.storage import ArtifactStore, StorageError
from multijagent.subagents.tools import SUBAGENT_TOOL_SPECS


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
    brief = TaskBrief(title="Unit DB Test", description="Testing database persistence and recovery lifecycle.")
    run = db.create_run(run_id="run-unit", brief=brief, provider="demo", model="scripted-subagent-v1", workspace_path=str(tmp_path / "ws"))
    assert run["status"] == "queued"

    db.mark_run_running("run-unit")
    db.create_subagent(
        subagent_id="sa-01-coder",
        run_id="run-unit",
        parent_id="main-agent",
        agent_type="coder",
        role="开发工程师",
        task="实现模块",
        write_scope=["*"],
        depth=1,
    )
    db.start_subagent("sa-01-coder")
    db.add_event("run-unit", "subagent_spawned", "派发子代理", stage_id="sa-01-coder", agent="sa-01-coder")
    assert db.recover_interrupted() == 1
    recovered = db.get_run("run-unit")
    assert recovered is not None
    assert recovered["status"] == "interrupted"
    assert recovered["subagents"][0]["status"] == "interrupted"
    assert db.event_count("run-unit") == 1

    db.add_tokens("run-unit", 10, 20)
    assert db.get_run("run-unit")["input_tokens"] == 10
    db.finish_run("run-unit", "failed", error="boom")
    assert db.list_runs()[0]["status"] == "failed"


def test_artifact_store_versions_and_invalid_names(tmp_path) -> None:
    db = Database(tmp_path / "state.db")
    store = ArtifactStore(db, tmp_path / "runs")
    brief = TaskBrief(title="Artifact Test", description="Testing artifact storage versioning and name safety.")
    db.create_run(run_id="run-art", brief=brief, provider="demo", model="m", workspace_path=str(tmp_path / "ws"))
    first = store.write_text(run_id="run-art", stage_id="sa-01-arch", version=1, name="architecture.md", content="# v1")
    second = store.write_text(run_id="run-art", stage_id="sa-01-arch", version=2, name="architecture.md", content="# v2")
    assert first["id"] != second["id"]
    assert store.read_latest("run-art", "sa-01-arch", "architecture.md") == "# v2"
    assert len(second["sha256"]) == 64
    for bad_name in ("../evil.json", "sub/evil.json", "", ".hidden", "a b.json"):
        with pytest.raises(StorageError):
            store.write_text(run_id="run-art", stage_id="sa-01-arch", version=1, name=bad_name, content="x")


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
    tools = [SUBAGENT_TOOL_SPECS["finish_task"]]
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


def test_subagent_reply_model() -> None:
    reply = SubAgentReply(subagent_id="sa-01-coder", role="开发", agent_type="coder", status="completed", reply="done")
    assert reply.status == "completed"


def test_cli_parser_exposes_expected_commands() -> None:
    parser = build_parser()
    assert parser.parse_args(["run", "--goal", "实现一个工具"]).command == "run"
    assert parser.parse_args(["agent", "--goal", "实现一个工具"]).command == "agent"
    assert parser.parse_args(["followup", "run-x", "继续优化"]).command == "followup"
    assert parser.parse_args(["dashboard", "--port", "9000"]).port == 9000
    assert parser.parse_args(["status"]).run_id is None
    assert parser.parse_args(["resume", "run-x"]).run_id == "run-x"
    assert parser.parse_args(["agents"]).func is not None


def test_custom_llm_response_dataclass_is_importable_for_tests() -> None:
    response = LLMResponse(content="x", tool_calls=[ToolCall(id="1", name="finish_task")])
    assert response.tool_calls[0].name == "finish_task"
    assert SUBAGENT_TOOL_SPECS["finish_task"]["function"]["parameters"]["required"] == ["summary", "final_response"]

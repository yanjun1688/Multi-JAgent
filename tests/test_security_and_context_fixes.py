"""Tests for context-threshold stability, anchor invalidation, and P0 security/reliability fixes."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from multijagent.config import Settings
from multijagent.db import Database
from multijagent.models import TaskBrief
from multijagent.sandbox import build_sanitized_env
from multijagent.subagents.context_mgmt import ContextMeter, ContextPolicy
from multijagent.subagents.harness import AgentHarness
from multijagent.web.app import create_app


def test_context_policy_threshold_does_not_collapse_on_160k_window() -> None:
    policy = ContextPolicy(
        context_window=160_000,
        output_reserve=65_536,
        headroom_tokens=65_536,
        threshold_ratio=0.8,
        retain_ratio=0.16,
    )
    assert policy.threshold_tokens >= 90_000
    assert policy.retain_tokens < policy.threshold_tokens

    # 512K window preserves original behavior
    policy_512k = ContextPolicy(
        context_window=524_288,
        output_reserve=8_192,
        headroom_tokens=65_536,
        threshold_ratio=0.8,
        retain_ratio=0.16,
    )
    assert policy_512k.threshold_tokens == 419_430


def test_context_meter_invalidate_clears_stale_anchor() -> None:
    policy = ContextPolicy(context_window=160_000, output_reserve=8_192)
    meter = ContextMeter(policy)
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hello " * 200}]
    meter.record_usage("main-agent", 50_000, msgs, None)
    assert meter.measure("main-agent", msgs, None).anchored is True

    meter.invalidate("main-agent")
    m2 = meter.measure("main-agent", msgs, None)
    assert m2.anchored is False
    assert m2.tokens == m2.heuristic_tokens


def test_harness_blocks_sensitive_paths_in_run_command(tmp_path: Path) -> None:
    d1 = AgentHarness.evaluate_tool_call(
        "run_command",
        {"command": r"type C:\Users\1\.ssh\id_rsa"},
        workspace_root=tmp_path,
        permission_mode="full_access",
    )
    assert d1.action == "block"
    assert d1.rule_id == "HRN-SENSITIVE-PATH"

    d2 = AgentHarness.evaluate_tool_call(
        "run_command",
        {"command": "cat ~/.aws/credentials"},
        workspace_root=tmp_path,
        permission_mode="full_access",
    )
    assert d2.action == "block"
    assert d2.rule_id == "HRN-SENSITIVE-PATH"

    d_ok = AgentHarness.evaluate_tool_call(
        "run_command",
        {"command": "python -m pytest tests/"},
        workspace_root=tmp_path,
        permission_mode="full_access",
    )
    assert d_ok.action == "allow"


def test_db_get_run_cost_usd_persists_across_runtimes(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.create_run(
        run_id="run-cost-1",
        brief=TaskBrief(title="Cost Test", description="Verify cumulative cost across restarts"),
        provider="openai",
        model="deepseek-chat",
        workspace_path=str(tmp_path),
    )
    db.add_event("run-cost-1", "llm_call", "step 1", data={"cost_usd": 0.12})
    db.add_event("run-cost-1", "llm_call", "step 2", data={"cost_usd": 0.08})
    assert abs(db.get_run_cost_usd("run-cost-1") - 0.20) < 1e-9


def test_build_sanitized_env_scrubs_secrets(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "sk-secret-123")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-secret-456")
    cleaned = build_sanitized_env()
    assert "LLM_API_KEY" not in cleaned
    assert "GITHUB_TOKEN" not in cleaned


def test_sse_stream_emits_retry_and_respects_last_event_id(tmp_path: Path) -> None:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    app = create_app(settings)
    client = TestClient(app)

    svc = app.state.service
    run = svc.create_run(TaskBrief(title="SSE Resume", description="Test SSE retry and Last-Event-ID"))
    rid = run["id"]
    ev1 = svc.db.add_event(rid, "tool_call", "first event", data={})
    ev2 = svc.db.add_event(rid, "tool_call", "second event", data={})
    svc.db.finish_run(rid, "completed")

    with client.stream(
        "GET",
        f"/api/runs/{rid}/events/stream",
        headers={"Last-Event-ID": str(ev1["id"])},
    ) as resp:
        assert resp.status_code == 200
        body = resp.read().decode("utf-8")

    assert "retry: 2000" in body
    assert f"id: {ev2['id']}" in body
    assert "second event" in body
    assert "first event" not in body


def test_chat_stream_retries_on_midstream_remote_protocol_error():
    import httpx

    from multijagent.providers.openai_compat import OpenAICompatibleProvider

    class _FakeStreamResp:
        def __init__(self, lines: list[str], fail_after: bool = False) -> None:
            self.status_code = 200
            self.headers = {}
            self._lines = lines
            self._fail_after = fail_after

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield from self._lines
            if self._fail_after:
                raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

    class _FakeClient:
        def __init__(self) -> None:
            self.calls = 0

        def stream(self, method, url, headers=None, json=None):
            self.calls += 1
            if self.calls == 1:
                return _FakeStreamResp(
                    ['data: {"choices":[{"delta":{"content":"partial-"}}]}'],
                    fail_after=True,
                )
            return _FakeStreamResp(
                [
                    'data: {"choices":[{"delta":{"content":"clean-ok"},"finish_reason":"stop"}]}',
                    "data: [DONE]",
                ],
                fail_after=False,
            )

        def close(self):
            pass

    provider = OpenAICompatibleProvider(
        api_key="test-key",
        base_url="https://example.com/v1",
        model="deepseek-flash",
        max_retries=2,
    )
    provider._sleep = lambda _: None
    provider._client = _FakeClient()

    resp = provider.chat_stream([{"role": "user", "content": "hi"}], [])
    assert resp.content == "clean-ok"
    assert provider._client.calls == 2

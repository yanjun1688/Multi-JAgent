"""Tests for native CNY billing, tool-layer upgrades, and P0 security/concurrency hardening."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from multijagent.config import Settings
from multijagent.db import Database
from multijagent.models import TaskBrief
from multijagent.providers import estimate_call_cost
from multijagent.providers.base import LLMProvider, LLMResponse, ToolCall
from multijagent.sandbox import BoundedTextRing, wrap_sandbox_command
from multijagent.storage import StorageError, Workspace
from multijagent.subagents.runtime import SubAgentOrchestrator
from multijagent.web.app import create_app


def test_native_cny_billing_and_env_override(monkeypatch, tmp_path: Path) -> None:
    res = estimate_call_cost("deepseek-flash", prompt_tokens=1_000_000, cached_tokens=500_000, completion_tokens=500_000)
    # 500k miss * 1.0 + 500k cached * 0.1 + 500k out * 2.0 = 0.5 + 0.05 + 1.0 = 1.55 CNY
    assert abs(res["cost_cny"] - 1.55) < 1e-6
    assert abs(res["cached_savings_cny"] - 0.45) < 1e-6
    assert res["cost_usd"] > 0

    monkeypatch.setenv("LLM_PRICE_IN_CNY_PER_1M", "4.0")
    monkeypatch.setenv("LLM_PRICE_CACHE_CNY_PER_1M", "0.4")
    monkeypatch.setenv("LLM_PRICE_OUT_CNY_PER_1M", "8.0")
    over = estimate_call_cost("deepseek-flash", prompt_tokens=1_000_000, cached_tokens=0, completion_tokens=0)
    assert abs(over["cost_cny"] - 4.0) < 1e-6

    db = Database(tmp_path / "billing.db")
    db.create_run(
        run_id="r1",
        brief=TaskBrief(title="CNY Test", description="Verify CNY summary aggregation"),
        provider="openai",
        model="deepseek-flash",
        workspace_path=str(tmp_path),
    )
    db.add_event("r1", "llm_call", "s1", data={"prompt_tokens": 1000, "cached_tokens": 500, "completion_tokens": 100, "cost_cny": 0.12, "cost_usd": 0.016, "cached_savings_cny": 0.03, "cached_savings_usd": 0.004})
    summary = db.get_usage_analytics()
    assert summary["total_cost_cny"] == 0.12
    assert summary["total_cached_savings_cny"] == 0.03


def test_multi_edit_text_scoped_is_atomic(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    ws.write_text_scoped("app.py", "a = 1\nb = 2\nc = 3\n", ("*",))

    res = ws.multi_edit_text_scoped(
        "app.py",
        [
            {"old_text": "a = 1", "new_text": "a = 10"},
            {"old_text": "c = 3", "new_text": "c = 30"},
        ],
        ("*",),
    )
    assert res["edits_applied"] == 2
    assert res["replacements"] == 2
    assert ws.read_strict("app.py") == "a = 10\nb = 2\nc = 30\n"

    # If second edit fails, first edit must NOT touch disk
    with pytest.raises(StorageError):
        ws.multi_edit_text_scoped(
            "app.py",
            [
                {"old_text": "a = 10", "new_text": "a = 999"},
                {"old_text": "NONEXISTENT", "new_text": "x"},
            ],
            ("*",),
        )
    assert ws.read_strict("app.py") == "a = 10\nb = 2\nc = 30\n"


def test_bounded_text_ring_and_hardened_docker_command(tmp_path: Path) -> None:
    ring = BoundedTextRing(max_chars=1024)
    for _ in range(50):
        ring.append("X" * 100)
    tail = ring.tail()
    assert 900 <= len(tail) <= 1024

    cmd, use_shell = wrap_sandbox_command("echo hi", tmp_path, sandbox_mode="docker")
    assert use_shell is False
    assert isinstance(cmd, list)
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges" in cmd
    assert "--pids-limit=128" in cmd


def test_parallel_read_only_tools_execute_concurrently(tmp_path: Path) -> None:
    (tmp_path / "f1.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "f2.txt").write_text("beta", encoding="utf-8")
    (tmp_path / "f3.txt").write_text("gamma", encoding="utf-8")

    class _ParallelReadProvider(LLMProvider):
        def __init__(self) -> None:
            self.step = 0
            self.threads_seen: set[int] = set()

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(id="r1", name="read_file", arguments={"path": "f1.txt"}),
                        ToolCall(id="r2", name="read_file", arguments={"path": "f2.txt"}),
                        ToolCall(id="r3", name="read_file", arguments={"path": "f3.txt"}),
                    ]
                )
            return LLMResponse(
                tool_calls=[ToolCall(id="fin", name="finish_task", arguments={"summary": "ok", "final_response": "read all"})]
            )

    settings = Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        runs_dir=tmp_path / "runs",
        provider="openai",
        api_key="k",
        model="m",
    )
    db = Database(settings.db_path)
    from multijagent.storage import ArtifactStore

    artifacts = ArtifactStore(db, settings.runs_dir)
    run = db.create_run(
        run_id="run-par-read",
        brief=TaskBrief(title="Par Read", description="Read multiple files in parallel"),
        provider="openai",
        model="m",
        workspace_path=str(tmp_path),
    )

    orig_read_text_lines = Workspace.read_text_lines
    seen_threads: set[int] = set()
    barrier = threading.Barrier(3, timeout=2.0)

    def slow_read(self, relative_path: str, **kwargs):
        seen_threads.add(threading.get_ident())
        barrier.wait()
        time.sleep(0.02)
        return orig_read_text_lines(self, relative_path, **kwargs)

    Workspace.read_text_lines = slow_read  # type: ignore[method-assign]
    try:
        orch = SubAgentOrchestrator(
            settings,
            db,
            artifacts,
            provider_factory=lambda _m=None: _ParallelReadProvider(),
        )
        final = orch.run(run["id"])
        assert final["status"] == "completed"
        assert len(seen_threads) >= 2
    finally:
        Workspace.read_text_lines = orig_read_text_lines  # type: ignore[method-assign]


def test_openapi_requires_auth_when_access_token_set(tmp_path: Path) -> None:
    settings = Settings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        runs_dir=tmp_path / "runs",
        access_token="secret-token-123",
    )
    app = create_app(settings)
    client = TestClient(app)

    assert client.get("/openapi.json").status_code == 401
    assert client.get("/openapi.json", headers={"Authorization": "Bearer secret-token-123"}).status_code == 200

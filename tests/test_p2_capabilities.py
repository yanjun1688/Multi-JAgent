"""Comprehensive tests for P2 enterprise capabilities: RBAC/analytics, hardened sandbox, and Eval Harness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multijagent import cli
from multijagent.models import TaskBrief
from multijagent.sandbox import build_sanitized_env, wrap_sandbox_command
from multijagent.service import RunService
from multijagent.tools.web_tools import fetch_url
from multijagent.web.app import create_app


def test_p2_1_users_rbac_and_usage_analytics(settings) -> None:
    service = RunService(settings)
    client = TestClient(create_app(settings, service))

    # Create user via API -> returns api_key once, never exposes hashes
    u_resp = client.post(
        "/api/admin/users",
        json={"username": "alice", "password": "secret123", "role": "admin", "department": "AI平台部"},
    )
    assert u_resp.status_code == 201
    user_data = u_resp.json()
    assert user_data["username"] == "alice"
    assert user_data["api_key"].startswith("mj_")
    assert "password_hash" not in user_data

    # Verify auth & API-key lookup
    assert service.db.authenticate_user("alice", "secret123") is not None
    assert service.db.authenticate_user("alice", "wrong-pw") is None
    assert service.db.find_user_by_api_key(user_data["api_key"])["username"] == "alice"

    listed_users = client.get("/api/admin/users").json()
    assert len(listed_users) == 1 and "api_key" not in listed_users[0]

    # Run a task and check usage analytics
    run = service.start_run(TaskBrief(title="账单聚合测试", description="验证全局用量与部门账单聚合。"), background=False)
    service.db.set_run_owner(run["id"], user_data["id"], "AI平台部")

    analytics = client.get("/api/analytics/usage")
    assert analytics.status_code == 200
    adata = analytics.json()
    assert adata["total_runs"] >= 1
    assert adata["sandbox"]["secret_scrubbing"] is True
    assert any(d["department"] == "AI平台部" for d in adata["by_department"])


def test_p2_2_sandbox_secret_scrubbing_docker_and_domain_allowlist(tmp_path: Path) -> None:
    dirty = {
        "PATH": "/usr/bin",
        "LLM_API_KEY": "sk-live-123",
        "MULTIJ_ACCESS_TOKEN": "tok-456",
        "OPENAI_API_KEY": "sk-openai",
        "CUSTOM_SECRET": "hidden",
    }
    clean = build_sanitized_env(dirty)
    assert clean["PATH"] == "/usr/bin"
    for k in ("LLM_API_KEY", "MULTIJ_ACCESS_TOKEN", "OPENAI_API_KEY", "CUSTOM_SECRET"):
        assert k not in clean

    cmd_proc, is_shell_proc = wrap_sandbox_command("pytest -q", tmp_path, sandbox_mode="process")
    assert cmd_proc == "pytest -q" and is_shell_proc is True

    cmd_docker, is_shell_docker = wrap_sandbox_command("pytest -q", tmp_path, sandbox_mode="docker", docker_image="python:3.11-slim")
    assert isinstance(cmd_docker, list) and is_shell_docker is False
    assert "docker" in cmd_docker and "--network" in cmd_docker and "none" in cmd_docker

    with pytest.raises(ValueError, match="白名单"):
        fetch_url("https://evil.example.com/data", allowed_domains=("docs.python.org",))


def test_p2_3_eval_harness_api_and_cli(settings, tmp_path: Path, monkeypatch, capsys) -> None:
    service = RunService(settings)
    client = TestClient(create_app(settings, service))

    res = client.post("/api/evals/run", json={"suite": "default"})
    assert res.status_code == 200
    report = res.json()
    assert report["total_cases"] == 7
    assert report["passed_cases"] == 7
    assert report["pass_rate"] == 1.0

    history = client.get("/api/evals")
    assert history.status_code == 200
    assert len(history.json()) >= 1

    # CLI eval subcommand
    monkeypatch.setenv("MULTIJ_HOME", str(tmp_path / "cli_eval"))
    monkeypatch.setenv("MULTIJ_PROVIDER", "demo")
    code = cli.main(["eval", "--json"])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passed_cases"] == 7

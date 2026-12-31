"""Regression tests for all BACKLOG.md bug fixes and UX backend capabilities."""

from __future__ import annotations

import base64
from typing import Any

from fastapi.testclient import TestClient

from multijagent.models import TaskBrief
from multijagent.providers import LLMProvider, LLMResponse, ToolCall
from multijagent.service import RunService
from multijagent.subagents.runtime import SubAgentOrchestrator, _estimate_context_buckets
from multijagent.web.app import create_app


def test_multimodal_image_attachment_passthrough_and_conversation(settings) -> None:
    service = RunService(settings)
    client = TestClient(create_app(settings, service))
    png_1x1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
    )
    up = client.post(
        "/api/attachments",
        json={
            "filename": "shot.png",
            "content_base64": base64.b64encode(png_1x1).decode("ascii"),
            "mime_type": "image/png",
        },
    )
    assert up.status_code == 201
    att_id = up.json()["id"]
    images = service.load_image_attachments([att_id])
    assert len(images) == 1 and images[0]["data_url"].startswith("data:image/png;base64,")

    # Verify _estimate_context_buckets handles multimodal list without inflating token count by base64 size
    mm_msgs = [
        {"role": "system", "content": "sys"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "fix UI bug"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + ("A" * 50_000)}},
            ],
        },
    ]
    buckets = _estimate_context_buckets(mm_msgs, [])
    assert buckets["user"] < 100

    # Verify _extract_conversation extracts text + image badge cleanly
    run = service.create_run(TaskBrief(title="多模态测试", description="根据上传的截图定位并修复前端问题"))
    service.db.save_run_messages(
        run["id"],
        [
            mm_msgs[0],
            mm_msgs[1],
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "【用户后续追问 / 新指令】\n再看第二张图"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
                ],
            },
        ],
    )
    conv = service.db.get_run(run["id"])["conversation"]
    assert any("再看第二张图" in c["content"] and "附带 1 张图片" in c["content"] for c in conv)


def test_auto_resume_interrupted_subagents(settings) -> None:
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="中断子代理自动恢复", description="验证服务重启后自动恢复中断的子代理。"))
    service.db.create_subagent(
        subagent_id="sa-01-coder-abcd",
        run_id=run["id"],
        parent_id="main-agent",
        agent_type="coder",
        role="核心开发",
        task="实现 hello.py",
        write_scope=["*"],
        depth=1,
    )
    service.db.finish_subagent(
        "sa-01-coder-abcd",
        status="interrupted",
        summary="进程中断",
        reply="",
        files_changed=[],
        artifacts=[],
        turns=1,
        messages=[
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "实现 hello.py"},
        ],
        error="process killed",
    )
    service.db.save_run_messages(
        run["id"],
        [
            {"role": "system", "content": "main sys"},
            {"role": "user", "content": "任务目标"},
        ],
    )
    service.db.finish_run(run["id"], "interrupted", error="server restart")

    class _ResumeSubProvider(LLMProvider):
        def __init__(self) -> None:
            self.agent_type = "main"

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            if self.agent_type == "coder":
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="r_sub",
                            name="reply_to_parent",
                            arguments={"status": "completed", "summary": "resumed ok", "reply": "done"},
                        )
                    ]
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="f_main",
                        name="finish_task",
                        arguments={"summary": "all resumed", "final_response": "all resumed"},
                    )
                ]
            )

    orch = SubAgentOrchestrator(settings, service.db, service.artifacts, provider_factory=lambda _m=None: _ResumeSubProvider())
    final = orch.run(run["id"], resume=True)
    assert final["status"] == "completed"
    assert any(e["type"] == "subagent_resumed" for e in final["events"])
    sa = service.db.get_subagent("sa-01-coder-abcd")
    assert sa is not None and sa["status"] == "completed"


def test_runtime_settings_patch_api(settings) -> None:
    service = RunService(settings)
    client = TestClient(create_app(settings, service))
    res = client.patch(
        "/api/settings/runtime",
        json={
            "planner_model": "deepseek-reasoner",
            "fast_model": "deepseek-flash",
            "max_cost_usd": 2.5,
            "require_approval": True,
            "allow_shell": True,
            "sandbox_mode": "docker",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["planner_model"] == "deepseek-reasoner"
    assert body["fast_model"] == "deepseek-flash"
    assert body["max_cost_usd"] == 2.5
    assert body["require_approval"] is True
    assert body["allow_shell"] is True
    assert body["sandbox_mode"] == "docker"

    meta = client.get("/api/meta").json()
    assert meta["provider"]["planner_model"] == "deepseek-reasoner"


def test_chat_stream_aborts_immediately_on_cancel() -> None:
    import pytest

    from multijagent.providers.base import StreamCancelled
    from multijagent.providers.openai_compat import OpenAICompatibleProvider

    lines = [
        'data: {"choices":[{"delta":{"content":"hello "}}]}',
        'data: {"choices":[{"delta":{"content":"world"}}]}',
        'data: [DONE]',
    ]

    class _FakeResp:
        status_code = 200
        headers: dict[str, str] = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield from lines

    class _FakeClient:
        def stream(self, *args, **kwargs):
            return _FakeResp()

    provider = OpenAICompatibleProvider(base_url="https://example.com/v1", api_key="k", model="m")
    provider._client = _FakeClient()  # type: ignore[assignment]
    chunks: list[str] = []
    calls = 0

    def _is_cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 3

    with pytest.raises(StreamCancelled):
        provider.chat_stream(
            [{"role": "user", "content": "hi"}],
            [],
            on_delta=lambda d: chunks.append(str(d.get("text") or "")),
            is_cancelled=_is_cancelled,
        )
    assert chunks == ["hello "]


def test_list_runs_annotates_pending_approvals(settings) -> None:
    from types import SimpleNamespace

    service = RunService(settings)
    run = service.create_run(TaskBrief(title="approval badge test", description="verify pending approval badge"))
    approvals = SimpleNamespace(list_pending=lambda: [{"id": "ap-1"}])
    service._orchestrators[run["id"]] = SimpleNamespace(active_runtime=SimpleNamespace(approvals=approvals))  # type: ignore[assignment]

    rows = service.list_runs()
    matched = [r for r in rows if r["id"] == run["id"]]
    assert len(matched) == 1
    assert matched[0]["pending_approvals"] == 1


def test_mcp_crud_and_real_http_reachability_test(settings, monkeypatch) -> None:
    import json

    import httpx

    expected_token = "Bearer secret-123"
    seen_methods: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization", "") != expected_token:
            return httpx.Response(401, json={"error": "unauthorized"})
        req = json.loads(request.content.decode("utf-8"))
        method = req.get("method")
        req_id = req.get("id")
        seen_methods.append(str(method))
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            res = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "demo", "version": "1.0"}}
        elif method == "tools/list":
            res = {"tools": [{"name": "ping_tool", "description": "ping test"}]}
        else:
            res = {}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_id, "result": res})

    real_client_cls = httpx.Client
    monkeypatch.setattr(
        "multijagent.mcp_client.httpx.Client",
        lambda **kwargs: real_client_cls(transport=httpx.MockTransport(_handler), **kwargs),
    )

    service = RunService(settings)
    client = TestClient(create_app(settings, service))
    url = "https://mcp.example.local/mcp"

    save_res = client.post(
        "/api/mcp/servers",
        json={
            "name": "local-mcp",
            "scope": "global",
            "transport": "http",
            "url": url,
            "auth_type": "bearer",
            "auth_token": "secret-123",
        },
    )
    assert save_res.status_code == 201
    saved = save_res.json()
    assert saved["has_auth"] is True
    assert "secret-123" not in saved["masked_auth"]

    listed = client.get("/api/mcp/servers").json()
    assert any(s["name"] == "local-mcp" and s["auth_type"] == "bearer" for s in listed)

    probe_ok = client.post("/api/mcp/test", json={"name": "local-mcp", "scope": "global"}).json()
    assert probe_ok["ok"] is True, f"probe_ok failed: {probe_ok}"
    assert probe_ok["tool_count"] == 1
    assert probe_ok["tools"][0]["name"] == "ping_tool"
    assert "initialize" in seen_methods and "tools/list" in seen_methods

    probe_bad = client.post(
        "/api/mcp/test",
        json={
            "name": "bad-mcp",
            "scope": "global",
            "transport": "http",
            "url": url,
            "auth_type": "bearer",
            "auth_token": "wrong-token",
        },
    ).json()
    assert probe_bad["ok"] is False

    del_res = client.delete("/api/mcp/servers/local-mcp?scope=global")
    assert del_res.status_code == 200
    assert not any(s["name"] == "local-mcp" for s in client.get("/api/mcp/servers").json())


def test_projects_list_and_project_rules_crud(settings, tmp_path) -> None:
    proj_dir = tmp_path / "my_real_project"
    proj_dir.mkdir()
    service = RunService(settings)
    client = TestClient(create_app(settings, service))

    # Create a sandbox run (should NOT appear as a real project) and a project-bound run
    service.create_run(TaskBrief(title="sandbox run", description="sandbox workspace test"))
    service.create_run(TaskBrief(title="project run", description="project workspace test"), workspace_path=str(proj_dir))

    projects = client.get("/api/projects").json()
    paths = [p["path"] for p in projects]
    assert str(proj_dir.resolve()) in paths
    assert all(str(settings.runs_dir.resolve()) not in p for p in paths)

    put_res = client.put(
        "/api/projects/rules",
        json={"workspace_path": str(proj_dir), "filename": "AGENTS.md", "content": "# My Project Rules\nUse uv."},
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert "AGENTS.md" in body["sources"]
    assert "Use uv." in body["primary_content"]

    get_res = client.get(f"/api/projects/rules?workspace_path={proj_dir}").json()
    assert "Use uv." in get_res["primary_content"]


def test_eval_collect_failures_and_rerun_comparison(settings) -> None:
    service = RunService(settings)
    client = TestClient(create_app(settings, service))

    failed_run = service.create_run(
        TaskBrief(title="历史失败任务回归验证", description="编写一个简单的字符串反转函数并验证。")
    )
    service.db.finish_run(failed_run["id"], status="failed", error="simulated timeout")

    col1 = client.post("/api/evals/collect-failures")
    assert col1.status_code == 200
    d1 = col1.json()
    assert d1["collected"] == 1
    assert d1["total_cases"] == 1
    case_id = d1["cases"][0]["id"]

    # Idempotent re-collect
    col2 = client.post("/api/evals/collect-failures").json()
    assert col2["collected"] == 0
    assert col2["total_cases"] == 1

    # Run full suite -> 7 built-in + 1 collected regression
    run1 = client.post("/api/evals/run", json={"suite": "default"}).json()
    assert run1["total_cases"] == 8
    reg = [c for c in run1["cases"] if c["category"] == "regression"]
    assert len(reg) == 1
    assert reg[0]["passed"] is True
    assert reg[0]["source_run_id"] == failed_run["id"]

    # Second run enables before/after comparison
    run2 = client.post("/api/evals/run", json={"suite": "default"}).json()
    assert run2["total_cases"] == 8
    history = client.get("/api/evals").json()
    assert len(history) >= 2

    del_res = client.delete(f"/api/evals/cases/{case_id}")
    assert del_res.status_code == 200
    assert client.get("/api/evals/cases").json() == []

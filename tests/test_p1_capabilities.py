"""Comprehensive tests for P1 capabilities: MCP, AGENTS.md rules, persistent memory, web tools, attachments & Git worktrees."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from multijagent.mcp_client import MCPClientManager
from multijagent.memory import format_memory_block, load_project_rules
from multijagent.models import TaskBrief
from multijagent.service import RunService
from multijagent.tools.git_ops import WorktreeManager, git_status_and_diff, is_git_repo
from multijagent.tools.web_tools import fetch_url, web_search
from multijagent.web.app import create_app


# ---------------------------------------------------------------------------
# P1-1: Persistent Memory + Project Rules (AGENTS.md) + MCP Client
# ---------------------------------------------------------------------------
def test_p1_1_memory_rules_and_mcp_stdio_http(settings, tmp_path: Path) -> None:
    ws = (tmp_path / "proj").resolve()
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "AGENTS.md").write_text("# Project Rules\nAlways use pytest.\n", encoding="utf-8")
    rules_dir = ws / ".multijagent" / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "style.md").write_text("Keep functions small.\n", encoding="utf-8")

    loaded = load_project_rules(ws)
    assert loaded["sources"] == ["AGENTS.md", ".multijagent/rules/style.md"]
    assert "Always use pytest" in loaded["content"]
    assert "Keep functions small" in loaded["content"]

    # Persistent memory CRUD + API
    service = RunService(settings)
    run = service.start_run(TaskBrief(title="P1 规则测试", description="测试项目规则与记忆接口。"), workspace_path=str(ws), background=False)
    client = TestClient(create_app(settings, service))

    m1 = client.post("/api/memories", json={"scope": "global", "category": "preference", "content": "Prefer type hints"}).json()
    m2 = client.post("/api/memories", json={"scope": str(ws), "category": "convention", "content": "Use ruff check"}).json()
    listed = client.get("/api/memories", params={"scope": str(ws)}).json()
    assert len(listed) == 2
    block = format_memory_block(listed)
    assert "Prefer type hints" in block and "Use ruff check" in block
    assert client.delete(f"/api/memories/{m1['id']}").status_code == 200
    assert client.delete(f"/api/memories/{m2['id']}").status_code == 200

    rules_api = client.get(f"/api/runs/{run['id']}/rules")
    assert rules_api.status_code == 200
    assert rules_api.json()["sources"] == ["AGENTS.md", ".multijagent/rules/style.md"]

    # Real local stdio MCP server script
    mcp_script = ws / "mock_mcp.py"
    mcp_script.write_text(
        """
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    mid = req.get("id")
    method = req.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
    elif method == "tools/list":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "echo_sum", "description": "Add two ints", "inputSchema": {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}}]}}
    elif method == "tools/call":
        args = (req.get("params") or {}).get("arguments") or {}
        total = int(args.get("a", 0)) + int(args.get("b", 0))
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"sum={total}"}]}}
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )
    (ws / ".multijagent" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"local_math": {"command": sys.executable, "args": [str(mcp_script)]}}}),
        encoding="utf-8",
    )
    mgr = MCPClientManager(ws, settings.root)
    try:
        servers = mgr.list_servers()
        assert len(servers) == 1 and servers[0]["connected"] is True
        assert mgr.has_tool("mcp__local_math__echo_sum")
        res = mgr.call_tool("mcp__local_math__echo_sum", {"a": 19, "b": 23})
        assert res["ok"] is True and "sum=42" in res["content"]
    finally:
        mgr.close()


# ---------------------------------------------------------------------------
# P1-2: Web Search, Fetch URL (with SSRF guard) & Attachments
# ---------------------------------------------------------------------------
def test_p1_2_web_tools_and_attachments(settings) -> None:
    import pytest

    # SSRF guard blocks private/loopback URLs
    with pytest.raises(ValueError, match="安全限制"):
        fetch_url("http://127.0.0.1:8787/api/health")

    # Mock public URL fetch & DuckDuckGo search
    def handler(request: httpx.Request) -> httpx.Response:
        if "duckduckgo.com" in str(request.url):
            html = (
                '<div class="result"><a class="result__a" href="https://docs.python.org/3/">Python Docs</a>'
                '<a class="result__snippet">Official Python documentation</a></div>'
            )
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        return httpx.Response(
            200,
            text="<html><head><title>Demo Page</title><script>bad()</script></head><body><p>Hello Web</p></body></html>",
            headers={"content-type": "text/html"},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        fetched = fetch_url("https://example.com/doc", client=client)
        assert fetched["ok"] is True and fetched["title"] == "Demo Page"
        assert "Hello Web" in fetched["content"] and "bad()" not in fetched["content"]

        searched = web_search("python docs", client=client)
        assert searched["ok"] is True and searched["count"] == 1
        assert searched["results"][0]["url"] == "https://docs.python.org/3/"
    finally:
        client.close()

    # Attachment upload + embedding into run creation
    service = RunService(settings)
    api_client = TestClient(create_app(settings, service))
    b64 = base64.b64encode(b"key=secret_demo\nline2\n").decode("ascii")
    up = api_client.post("/api/attachments", json={"filename": "notes.txt", "content_base64": b64, "mime_type": "text/plain"})
    assert up.status_code == 201
    att = up.json()
    assert att["kind"] == "text" and "secret_demo" in att["text_preview"]

    created = api_client.post(
        "/api/runs",
        json={"goal": "请读取我上传的附件并总结内容", "attachment_ids": [att["id"]]},
    )
    assert created.status_code == 201
    run = service.wait_for_thread(created.json()["id"], timeout=15.0)
    assert run is not None and "notes.txt" in run["brief"]["description"]


# ---------------------------------------------------------------------------
# P1-3: Git Status/Diff & Worktree Isolation + Merge Back
# ---------------------------------------------------------------------------
def test_p1_3_git_ops_and_worktree_isolation(settings, tmp_path: Path) -> None:
    repo = (tmp_path / "git_repo").resolve()
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    (repo / "main.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    assert is_git_repo(repo) is True
    wt_mgr = WorktreeManager(repo, tmp_path / "worktrees")
    wt_path = wt_mgr.create("sa-01-coder")
    try:
        (wt_path / "main.py").write_text("x = 2\n", encoding="utf-8")
        (wt_path / "feature.py").write_text("FEAT = True\n", encoding="utf-8")
        merge_res = wt_mgr.merge_back("sa-01-coder", wt_path)
        assert merge_res["ok"] is True and merge_res["applied"] is True
    finally:
        wt_mgr.remove(wt_path)

    assert (repo / "main.py").read_text(encoding="utf-8") == "x = 2\n"
    assert (repo / "feature.py").read_text(encoding="utf-8") == "FEAT = True\n"

    ginfo = git_status_and_diff(repo)
    assert ginfo["is_git_repo"] is True
    assert ginfo["clean"] is False
    assert "-x = 1" in ginfo["diff"] and "+x = 2" in ginfo["diff"]

    service = RunService(settings)
    run = service.start_run(TaskBrief(title="Git 集成测试", description="验证 Git 状态与 Diff 接口。"), workspace_path=str(repo), background=False)
    client = TestClient(create_app(settings, service))
    res = client.get(f"/api/runs/{run['id']}/git")
    assert res.status_code == 200
    assert res.json()["is_git_repo"] is True


def test_git_status_and_diff_keeps_staged_changes_visible(tmp_path: Path) -> None:
    """A worktree merge may be staged (git apply --3way); the diff must still show it.

    CI is Linux where ``git apply --3way`` leaves the result in the index, while
    some Windows git versions leave it in the working tree. Plain ``git diff``
    only reads the latter, which made the repo look dirty with an empty diff.
    """
    repo = (tmp_path / "staged_repo").resolve()
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    (repo / "main.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    (repo / "main.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "feature.py").write_text("FEAT = True\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)

    ginfo = git_status_and_diff(repo)
    assert ginfo["clean"] is False
    assert "-x = 1" in ginfo["diff"] and "+x = 2" in ginfo["diff"]
    assert "feature.py" in ginfo["diff"]
    assert ginfo["stat"]

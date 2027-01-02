from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from multijagent import cli
from multijagent.models import DefineSubAgentArgs, TaskBrief
from multijagent.providers.base import LLMProvider, LLMResponse, ToolCall
from multijagent.service import RunService
from multijagent.storage import StorageError, Workspace
from multijagent.subagents import SubAgentOrchestrator, SubAgentRegistry
from multijagent.web.app import create_app


def test_workspace_scoped_tools_and_boundaries(tmp_path) -> None:
    ws = Workspace(tmp_path / "ws")

    # Read-only scope must reject writes.
    with pytest.raises(StorageError, match="只读权限"):
        ws.write_text_scoped("app/main.py", "print(1)\n", ())

    # Scoped write allows app/ but rejects tests/.
    res = ws.write_text_scoped("app/main.py", "def greet():\n    return 'hi'\n", ("app/",))
    assert res["path"] == "app/main.py"
    with pytest.raises(StorageError, match="无权修改"):
        ws.write_text_scoped("tests/test_a.py", "assert True\n", ("app/",))

    # Path traversal rejected.
    with pytest.raises(StorageError, match="边界"):
        ws.write_text_scoped("../escape.py", "bad", ("*",))

    # edit_text_scoped exact match & ambiguous guard.
    ws.write_text_scoped("app/dup.py", "x = 1\nx = 1\n", ("app/",))
    with pytest.raises(StorageError, match="2 处匹配"):
        ws.edit_text_scoped("app/dup.py", "x = 1", "x = 2", ("app/",), replace_all=False)
    edited_all = ws.edit_text_scoped("app/dup.py", "x = 1", "x = 2", ("app/",), replace_all=True)
    assert edited_all["replacements"] == 2
    assert "x = 2" in ws.read_strict("app/dup.py")

    # read_text_lines, grep_search, glob_files, delete_file_scoped.
    lines_res = ws.read_text_lines("app/main.py", start_line=1, end_line=2)
    assert "1: def greet():" in lines_res["content"]
    assert lines_res["total_lines"] == 2

    grep_res = ws.grep_search(r"def\s+greet", glob="*.py")
    assert grep_res["count"] == 1
    assert grep_res["matches"][0]["path"] == "app/main.py"

    glob_res = ws.glob_files("app/*.py")
    assert len(glob_res) == 2

    del_res = ws.delete_file_scoped("app/dup.py", ("app/",))
    assert del_res["deleted"] is True
    assert not ws.exists("app/dup.py")


def test_subagent_registry_custom_definition() -> None:
    reg = SubAgentRegistry()
    assert reg.get("explorer").default_write_scope == ()
    custom = reg.register_custom(
        DefineSubAgentArgs(
            name="sql_auditor",
            description="审计 SQLite 查询安全性",
            system_prompt="你是 SQL 审计专家，负责检查 SQL 注入风险。",
            tools=["read_file", "grep_search"],
            write_scope=[],
        )
    )
    assert custom.name == "sql_auditor"
    assert "reply_to_parent" in custom.tools
    with pytest.raises(ValueError, match="不能覆盖内置"):
        reg.register_custom(
            DefineSubAgentArgs(
                name="coder",
                description="duplicate",
                system_prompt="duplicate prompt text",
            )
        )


def test_subagent_demo_end_to_end_parallel_and_followup(settings) -> None:
    service = RunService(settings)
    brief = TaskBrief(title="任务优先级模块", description="设计并实现一个轻量级任务优先级计算模块，附带单元测试。")
    run = service.start_run(brief, background=False)

    assert run["status"] == "completed"
    assert "任务完成汇总" in run["final_response"]
    assert len(run["subagents"]) == 3

    by_type = {sa["agent_type"]: sa for sa in run["subagents"]}
    assert set(by_type) == {"architect", "coder", "reviewer"}
    assert all(sa["status"] == "completed" for sa in run["subagents"])
    assert "architecture.md" in by_type["architect"]["artifacts"]
    assert "app/solution.py" in by_type["coder"]["files_changed"]
    assert "tests/test_solution.py" in by_type["reviewer"]["files_changed"]
    assert by_type["coder"]["turns"] == 4  # 2 initial turns + 2 follow-up turns

    ws = Workspace(run["workspace_path"])
    assert "title cannot be empty" in ws.read_strict("app/solution.py")
    assert len(run["subagent_messages"]) >= 6  # initial + reply + follow-up + reply


class _ParallelBarrierProvider(LLMProvider):
    """Proves two spawn_subagent calls in one turn execute concurrently."""

    def __init__(self) -> None:
        self._barrier = threading.Barrier(2, timeout=5.0)
        self._local = threading.local()
        self._turns: dict[str, int] = {}
        self._lock = threading.Lock()

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        self._local.agent_id = agent_id
        self._local.agent_type = agent_type
        with self._lock:
            self._turns.setdefault(agent_id, 0)

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        agent_id = getattr(self._local, "agent_id", "main-agent")
        agent_type = getattr(self._local, "agent_type", "main")
        with self._lock:
            turn = self._turns.get(agent_id, 0)
            self._turns[agent_id] = turn + 1

        if agent_type == "main":
            if turn == 0:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="p1",
                            name="spawn_subagent",
                            arguments={"agent_type": "explorer", "role": "并行调研员 A", "task": "调研目录结构"},
                        ),
                        ToolCall(
                            id="p2",
                            name="spawn_subagent",
                            arguments={"agent_type": "explorer", "role": "并行调研员 B", "task": "调研配置文件"},
                        ),
                    ]
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="p_done",
                        name="finish_task",
                        arguments={"summary": "并行完成", "final_response": "两个并行子代理均已返回结果。"},
                    )
                ]
            )
        # Both subagents must reach the barrier concurrently; otherwise Barrier raises BrokenBarrierError.
        self._barrier.wait()
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"r_{agent_id}",
                    name="reply_to_parent",
                    arguments={"status": "completed", "summary": f"{agent_id} ok", "reply": "并发执行成功"},
                )
            ]
        )


def test_parallel_subagent_execution_with_barrier(settings) -> None:
    service = RunService(settings)
    brief = TaskBrief(title="并发验证", description="验证主 Agent 同轮派发两个子代理时的真实并发执行。")
    run = service.create_run(brief)
    shared = _ParallelBarrierProvider()
    orch = SubAgentOrchestrator(
        settings,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: shared,
    )
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert len(final["subagents"]) == 2
    assert all(sa["status"] == "completed" for sa in final["subagents"])


class _BackgroundAndNestedProvider(LLMProvider):
    """Tests background=True + wait_subagents + nested depth=2 subagent + depth limit."""

    def __init__(self, *, expect_nested: bool = True) -> None:
        self._local = threading.local()
        self._turns: dict[str, int] = {}
        self._lock = threading.Lock()
        self.expect_nested = expect_nested

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        self._local.agent_id = agent_id
        self._local.agent_type = agent_type
        with self._lock:
            self._turns.setdefault(agent_id, 0)

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        agent_id = getattr(self._local, "agent_id", "main-agent")
        agent_type = getattr(self._local, "agent_type", "main")
        with self._lock:
            turn = self._turns.get(agent_id, 0)
            self._turns[agent_id] = turn + 1

        if agent_type == "main":
            if turn == 0:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="bg1",
                            name="spawn_subagent",
                            arguments={
                                "agent_type": "general",
                                "role": "后台总控子代理",
                                "task": "在后台派生一个 explorer 子代理并汇总",
                                "background": True,
                            },
                        )
                    ]
                )
            if turn == 1:
                return LLMResponse(tool_calls=[ToolCall(id="w1", name="wait_subagents", arguments={})])
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="f1",
                        name="finish_task",
                        arguments={"summary": "后台与嵌套完成", "final_response": "后台与嵌套子代理均已成功返回。"},
                    )
                ]
            )

        if agent_type == "general":
            if not self.expect_nested:
                assert "spawn_subagent" not in {t["function"]["name"] for t in tools}
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="gr-flat",
                            name="reply_to_parent",
                            arguments={"status": "completed", "summary": "两层完成", "reply": "深度策略已生效。"},
                        )
                    ]
                )
            if turn == 0:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="n1",
                            name="spawn_subagent",
                            arguments={"agent_type": "explorer", "role": "二层探索者", "task": "检查工作区"},
                        )
                    ]
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="gr1",
                        name="reply_to_parent",
                        arguments={"status": "completed", "summary": "嵌套完成", "reply": "二层子代理已汇报。"},
                    )
                ]
            )

        # Depth=2 explorer must NOT have spawn_subagent in its tool schemas.
        tool_names = {t["function"]["name"] for t in tools}
        assert "spawn_subagent" not in tool_names
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="er1",
                    name="reply_to_parent",
                    arguments={"status": "completed", "summary": "二层完成", "reply": "已检查工作区。"},
                )
            ]
        )


def test_background_and_nested_subagent_depth_limit(make_settings) -> None:
    settings = make_settings(max_subagent_depth=2)
    service = RunService(settings)
    brief = TaskBrief(title="后台与嵌套测试", description="验证 background=True + wait_subagents 与嵌套深度限制。")
    run = service.create_run(brief)
    provider = _BackgroundAndNestedProvider()
    orch = SubAgentOrchestrator(
        settings,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: provider,
    )
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert len(final["subagents"]) == 2
    depths = sorted(sa["depth"] for sa in final["subagents"])
    assert depths == [1, 2]


def test_default_subagent_depth_is_two_levels(make_settings) -> None:
    settings = make_settings()
    assert settings.max_subagent_depth == 1
    service = RunService(settings)
    brief = TaskBrief(title="默认两层团队", description="验证默认不启用孙代理。")
    run = service.create_run(brief)
    provider = _BackgroundAndNestedProvider(expect_nested=False)
    orch = SubAgentOrchestrator(
        settings,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: provider,
    )
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert len(final["subagents"]) == 1
    assert final["subagents"][0]["depth"] == 1


class _BudgetProvider(LLMProvider):
    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        return None

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="b1",
                    name="spawn_subagent",
                    arguments={"agent_type": "explorer", "role": "探索者", "task": "检查目录"},
                )
            ],
            usage={"prompt_tokens": 500, "completion_tokens": 500, "total_tokens": 1000},
        )


def test_subagent_token_budget_hard_stop(make_settings) -> None:
    cfg = make_settings(max_total_tokens=800)
    service = RunService(cfg)
    brief = TaskBrief(title="预算超限测试", description="验证子代理或主代理达到 Token 预算时立即失败。")
    run = service.create_run(brief)
    orch = SubAgentOrchestrator(
        cfg,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: _BudgetProvider(),
    )
    final = orch.run(run["id"])
    assert final["status"] == "failed"
    assert "预算" in (final.get("error") or "")


class _SlowCancellableProvider(LLMProvider):
    def __init__(self, started: threading.Event) -> None:
        self.started = started

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        return None

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        self.started.set()
        time.sleep(0.15)
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="slow_call",
                    name="list_files",
                    arguments={},
                )
            ]
        )


def test_subagent_run_cooperative_cancellation(settings) -> None:
    service = RunService(settings)
    brief = TaskBrief(title="取消测试", description="验证 SubAgent 运行中的协作式取消。")
    run = service.create_run(brief)
    started = threading.Event()
    orch = SubAgentOrchestrator(
        settings,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: _SlowCancellableProvider(started),
    )
    result_holder: dict[str, Any] = {}

    def runner() -> None:
        result_holder["run"] = orch.run(run["id"])

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    assert started.wait(timeout=3.0)
    service.cancel_run(run["id"])
    t.join(timeout=5.0)
    assert result_holder["run"]["status"] == "cancelled"


def test_subagent_http_api_and_export(settings) -> None:
    service = RunService(settings)
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        meta = client.get("/api/meta").json()
        assert len(meta["subagent_profiles"]) >= 6
        assert meta["starter_goals"]

        resp = client.post(
            "/api/runs",
            json={
                "brief": {
                    "title": "API SubAgent 测试",
                    "description": "通过 HTTP API 触发 SubAgent 模式并验证子代理接口与导出包。",
                },
            },
        )
        assert resp.status_code == 201
        run_id = resp.json()["id"]
        final = service.wait_for_thread(run_id, timeout=15.0)
        assert final is not None and final["status"] == "completed"

        subs = client.get(f"/api/runs/{run_id}/subagents")
        assert subs.status_code == 200
        sub_list = subs.json()
        assert len(sub_list) == 3

        detail = client.get(f"/api/runs/{run_id}/subagents/{sub_list[0]['id']}")
        assert detail.status_code == 200
        assert detail.json()["messages_log"]

        export_resp = client.get(f"/api/runs/{run_id}/export")
        assert export_resp.status_code == 200
        assert export_resp.content[:2] == b"PK"


def test_cli_agent_command_json(make_settings, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("MULTIJ_HOME", str(tmp_path))
    monkeypatch.setenv("MULTIJ_PROVIDER", "demo")
    code = cli.main(
        [
            "agent",
            "--goal",
            "设计并实现一个可测试的任务队列工具",
            "--title",
            "CLI SubAgent 测试",
            "--provider",
            "demo",
            "--json",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "completed"
    assert len(payload["subagents"]) == 3
    assert payload["final_response"]


def test_consecutive_runs_unique_subagent_ids_and_started_at(settings) -> None:
    service = RunService(settings)
    b1 = TaskBrief(title="Run One", description="First run sharing the same SQLite database.")
    b2 = TaskBrief(title="Run Two", description="Second run sharing the same SQLite database.")
    r1 = service.start_run(b1, background=False)
    r2 = service.start_run(b2, background=False)

    assert r1["status"] == "completed" and r2["status"] == "completed"
    assert r1["started_at"] and r2["started_at"]
    ids1 = {sa["id"] for sa in r1["subagents"]}
    ids2 = {sa["id"] for sa in r2["subagents"]}
    assert len(ids1) == 3 and len(ids2) == 3
    assert ids1.isdisjoint(ids2)


def test_target_existing_workspace_and_followup_edit(settings, tmp_path) -> None:
    existing_ws = tmp_path / "existing_repo"
    existing_ws.mkdir()
    (existing_ws / "keep.txt").write_text("original", encoding="utf-8")

    service = RunService(settings)
    brief = TaskBrief(title="Existing WS", description="Modify an existing workspace and follow up.")
    r1 = service.start_run(brief, workspace_path=str(existing_ws), background=False)
    assert r1["status"] == "completed"
    assert (existing_ws / "keep.txt").read_text(encoding="utf-8") == "original"
    assert (existing_ws / "app" / "solution.py").is_file()

    r2 = service.followup_run(r1["id"], "请补充按优先级过滤任务的方法", background=False)
    assert r2["status"] == "completed"
    assert "list_by_priority" in (existing_ws / "app" / "solution.py").read_text(encoding="utf-8")


def test_edit_text_scoped_trailing_whitespace_fallback(tmp_path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.write_text_scoped("a.py", "def f():   \n    return 1   \n", ("*",))
    res = ws.edit_text_scoped("a.py", "def f():\n    return 1", "def f():\n    return 2", ("*",))
    assert res["replacements"] == 1
    assert "return 2" in ws.read_strict("a.py")


class _LoopAndNudgeProvider(LLMProvider):
    def __init__(self) -> None:
        self.seen_system_hints: list[str] = []

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        return None

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        for msg in messages:
            if msg.get("role") == "system" and ("连续 3 次" in str(msg.get("content")) or "最后一步" in str(msg.get("content"))):
                self.seen_system_hints.append(str(msg["content"]))
        if any("最后一步" in str(m.get("content")) for m in messages if m.get("role") == "system"):
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="final_nudge",
                        name="finish_task",
                        arguments={"summary": "已收敛", "final_response": "在最后一步成功收敛。"},
                    )
                ]
            )
        if any("连续 3 次" in str(m.get("content")) for m in messages if m.get("role") == "system"):
            return LLMResponse(tool_calls=[ToolCall(id="switch", name="glob_files", arguments={"pattern": "*.py"})])
        return LLMResponse(tool_calls=[ToolCall(id="loop", name="list_files", arguments={})])


def test_loop_detection_and_final_turn_nudge(make_settings) -> None:
    cfg = make_settings(main_agent_max_turns=5)
    service = RunService(cfg)
    run = service.create_run(TaskBrief(title="Loop Nudge", description="Verify loop detection and final-turn nudge."))
    provider = _LoopAndNudgeProvider()
    orch = SubAgentOrchestrator(
        cfg,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: provider,
    )
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert any("连续 3 次" in h for h in provider.seen_system_hints)
    assert any("最后一步" in h for h in provider.seen_system_hints)


def test_permission_modes_read_only_workspace_write_and_full_access(tmp_path, settings) -> None:
    from fastapi.testclient import TestClient

    from multijagent.storage import StorageError, Workspace
    from multijagent.subagents.tools import AgentToolExecutor
    from multijagent.tools import DeploymentManager, TestRunner
    from multijagent.web.app import create_app

    ws_dir = tmp_path / "ws"
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_file = outside_dir / "note.txt"
    outside_file.write_text("external-ok", encoding="utf-8")

    # 1. workspace_write blocks outside paths
    ws_sandbox = Workspace(ws_dir, allow_outside=False)
    try:
        ws_sandbox.read_text(str(outside_file))
        raise AssertionError("workspace_write should block outside path")
    except StorageError:
        pass

    # 2. full_access allows reading & writing outside paths and enables run_command
    ws_full = Workspace(ws_dir, allow_outside=True)
    assert ws_full.read_text(str(outside_file))["content"] == "external-ok"
    outside_out = outside_dir / "created.txt"
    ws_full.write_text_scoped(str(outside_out), "written-outside", write_scope=("*",))
    assert outside_out.read_text(encoding="utf-8") == "written-outside"

    service = RunService(settings)
    run = service.create_run(
        TaskBrief(title="权限测试", description="验证只读、工作区内修改与完全权限模式切换。"),
        permission_mode="read_only",
    )
    assert run["permission_mode"] == "read_only"

    ro_exec = AgentToolExecutor(
        settings=settings,
        run_id=run["id"],
        agent_id="main-agent",
        agent_label="主 Agent",
        allowed_tools=("read_file", "write_file", "edit_file", "delete_file", "run_command", "deploy_local"),
        write_scope=("*",),
        artifacts=service.artifacts,
        workspace=ws_sandbox,
        test_runner=TestRunner(service.artifacts, settings.runs_dir),
        deployment_manager=DeploymentManager(settings, service.artifacts),
        runtime=None,
        depth=0,
        permission_mode="read_only",
    )
    assert ro_exec.allowed_tools == ("read_file",)
    assert ro_exec.write_scope == ()

    fa_exec = AgentToolExecutor(
        settings=settings,
        run_id=run["id"],
        agent_id="main-agent",
        agent_label="主 Agent",
        allowed_tools=("read_file", "write_file", "run_command"),
        write_scope=("*",),
        artifacts=service.artifacts,
        workspace=ws_full,
        test_runner=TestRunner(service.artifacts, settings.runs_dir),
        deployment_manager=DeploymentManager(settings, service.artifacts),
        runtime=None,
        depth=0,
        permission_mode="full_access",
    )
    assert "run_command" in fa_exec.allowed_tools

    # 3. PATCH /api/runs/{id}/permission updates run permission_mode
    service.db.finish_run(run["id"], "completed")
    client = TestClient(create_app(settings, service))
    resp = client.patch(f"/api/runs/{run['id']}/permission", json={"permission_mode": "full_access"})
    assert resp.status_code == 200
    assert resp.json()["permission_mode"] == "full_access"
    resp2 = client.patch(f"/api/runs/{run['id']}/permission", json={"permission_mode": "workspace_write"})
    assert resp2.status_code == 200
    assert resp2.json()["permission_mode"] == "workspace_write"


def test_run_conversation_includes_initial_followup_and_replies(settings) -> None:
    service = RunService(settings)
    run = service.start_run(
        TaskBrief(title="多轮追问记录", description="测试多轮对话历史在 get_run().conversation 中完整可见。"),
        background=False,
    )
    conv1 = service.get_run(run["id"])["conversation"]
    assert len(conv1) >= 2
    assert conv1[0]["role"] == "user"
    assert "测试多轮对话历史" in conv1[0]["content"]
    assert conv1[-1]["role"] == "assistant"

    # Follow-up must appear in conversation (both queued event and completed messages)
    followup_text = "请补充一段边界条件说明"
    after = service.followup_run(run["id"], followup_text, background=False)
    conv2 = after["conversation"]
    user_msgs = [m["content"] for m in conv2 if m["role"] == "user"]
    assert any(followup_text in text for text in user_msgs)
    assert len([m for m in conv2 if m["role"] == "assistant"]) >= 2


def test_prompt_cache_hit_telemetry_in_provider_and_runtime(settings) -> None:
    import httpx

    from multijagent.providers.openai_compat import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(api_key="test", base_url="https://example.com/v1", model="deepseek-flash")
    resp_ds = httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 100,
                "total_tokens": 1100,
                "prompt_cache_hit_tokens": 900,
                "prompt_cache_miss_tokens": 100,
            },
        },
    )
    parsed_ds = provider._parse_response(resp_ds)
    assert parsed_ds.usage["cached_tokens"] == 900
    assert parsed_ds.usage["cache_miss_tokens"] == 100

    resp_oai = httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 800,
                "completion_tokens": 80,
                "prompt_tokens_details": {"cached_tokens": 640},
            },
        },
    )
    parsed_oai = provider._parse_response(resp_oai)
    assert parsed_oai.usage["cached_tokens"] == 640
    assert parsed_oai.usage["cache_miss_tokens"] == 160
    provider.close()

    service = RunService(settings)
    run = service.start_run(
        TaskBrief(title="缓存命中率遥测", description="验证 demo 运行自动记录 llm_call 缓存命中与上下文分桶。"),
        background=False,
    )
    llm_events = [e for e in run["events"] if e["type"] == "llm_call"]
    assert len(llm_events) >= 4
    assert any((e.get("data") or {}).get("cached_tokens", 0) > 0 for e in llm_events)
    sample = llm_events[-1]["data"]
    assert "cache_hit_rate" in sample
    assert "duration_ms" in sample
    assert set(sample["buckets"].keys()) == {"system", "user", "history", "tools"}


def test_delete_run_and_cache_friendly_compaction(settings) -> None:
    from fastapi.testclient import TestClient

    from multijagent.subagents.compaction import compact_history, history_size, prune_successful_write_rounds
    from multijagent.web.app import create_app

    # 1. Cache-friendly compaction: skip write pruning below min_history_chars
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "goal"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "write_file", "arguments": '{"path": "a.py", "content": "' + ("x" * 3500) + '"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "write_file", "content": '{"ok": true}'},
    ]
    assert prune_successful_write_rounds(msgs, 2, min_history_chars=50_000) is False
    assert prune_successful_write_rounds(msgs, 2, min_history_chars=1_000) is True

    # 2. Hysteresis compaction drops down to <= target_ratio * budget
    big_msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "goal"},
    ]
    for i in range(8):
        big_msgs.append({"role": "assistant", "content": f"turn-{i} " + ("a" * 400)})
        big_msgs.append({"role": "user", "content": f"next-{i} " + ("b" * 400)})
    changed, before, after = compact_history(big_msgs, budget=4000, target_ratio=0.65)
    assert changed is True
    assert after < before
    assert history_size(big_msgs) <= int(4000 * 0.65) + 300

    # 3. DELETE /api/runs/{id}
    service = RunService(settings)
    run = service.start_run(TaskBrief(title="待删除会话", description="测试完成后可通过 API 安全删除。"), background=False)
    client = TestClient(create_app(settings, service))

    # Running task cannot be deleted (409)
    service.db.mark_run_running(run["id"])
    conflict = client.delete(f"/api/runs/{run['id']}")
    assert conflict.status_code == 409

    # Completed task deletes cleanly (200) and disappears (404)
    service.db.finish_run(run["id"], "completed")
    deleted = client.delete(f"/api/runs/{run['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == run["id"]
    assert client.get(f"/api/runs/{run['id']}").status_code == 404


def test_rename_run_and_company_wide_profiles(settings) -> None:
    from fastapi.testclient import TestClient

    from multijagent.web.app import create_app

    service = RunService(settings)
    run = service.start_run(TaskBrief(title="旧标题", description="测试重命名与全岗位内置角色和模板。"), background=False)
    client = TestClient(create_app(settings, service))

    # Rename session via PATCH /api/runs/{id}
    renamed = client.patch(f"/api/runs/{run['id']}", json={"title": "本周高管经营简报"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "本周高管经营简报"

    # /api/meta includes analyst/writer profiles and 6 role-tagged starter_goals
    meta = client.get("/api/meta").json()
    profile_names = {p["name"] for p in meta["subagent_profiles"]}
    assert {"explorer", "architect", "coder", "reviewer", "devops", "general", "analyst", "writer"} <= profile_names
    assert len(meta["starter_goals"]) == 6
    assert all(g.get("role") and g.get("summary") for g in meta["starter_goals"])


def test_context_xray_snapshots_and_diff_api(settings) -> None:
    from fastapi.testclient import TestClient

    from multijagent.web.app import create_app

    service = RunService(settings)
    run = service.start_run(TaskBrief(title="上下文透视测试", description="验证每步 llm_call 快照落盘与前缀复用归因接口。"), background=False)
    llm_events = [e for e in run["events"] if e["type"] == "llm_call"]
    assert len(llm_events) >= 4
    last_step = llm_events[-1]["data"]["step"]
    snap_file = settings.runs_dir / run["id"] / "runtime" / "llm_calls" / f"{last_step}.json"
    assert snap_file.is_file()

    client = TestClient(create_app(settings, service))
    res = client.get(f"/api/runs/{run['id']}/context-snapshots/{last_step}")
    assert res.status_code == 200
    data = res.json()
    assert data["step"] == last_step
    assert data["total_steps"] == len(llm_events)
    assert isinstance(data["messages"], list) and len(data["messages"]) >= 2
    assert isinstance(data["tools"], list) and len(data["tools"]) >= 1
    assert data["attribution"]["kind"] in {"cold_start", "cache_hit", "cache_break", "large_append"}
    assert data["prefix_reused_count"] >= 2


def test_workspace_module_paths_and_api(settings, tmp_path) -> None:
    from pathlib import Path

    from fastapi.testclient import TestClient

    from multijagent.storage import StorageError, Workspace
    from multijagent.web.app import create_app

    root = (tmp_path / "ws_root").resolve()
    ext = (tmp_path / "ext_dir").resolve()
    ext.mkdir(parents=True, exist_ok=True)
    (ext / "hello.py").write_text("TOKEN = 'needle_value'\n", encoding="utf-8")

    # 1. workspace_write allows absolute paths INSIDE root, rejects OUTSIDE root with root hint
    ws_scoped = Workspace(root, allow_outside=False)
    ws_scoped.mkdir_scoped("pkg/sub", ("*",))
    assert (root / "pkg" / "sub").is_dir()
    abs_inside = str((root / "pkg" / "inside.txt").resolve())
    ws_scoped.write_text_scoped(abs_inside, "ok\n", ("*",))
    assert ws_scoped.read_text(abs_inside)["content"] == "ok\n"
    try:
        ws_scoped.read_text(str(ext / "hello.py"))
        raise AssertionError("expected StorageError for outside path")
    except StorageError as exc:
        assert str(root) in str(exc)

    # 2. full_access allows list_files / glob_files / grep_search on external directory
    ws_full = Workspace(root, allow_outside=True)
    listed = ws_full.list_files(path=str(ext))
    assert len(listed) == 1 and listed[0]["path"].endswith("hello.py")
    globbed = ws_full.glob_files("*.py", path=str(ext))
    assert len(globbed) == 1
    grepped = ws_full.grep_search("needle_value", path_prefix=str(ext))
    assert grepped["count"] == 1

    # 3. create_run auto-creates non-existent workspace_path + PATCH workspace + GET browse
    service = RunService(settings)
    new_proj = (tmp_path / "auto_created_proj").resolve()
    assert not new_proj.exists()
    run = service.start_run(
        TaskBrief(title="自动创建工作区", description="验证创建不存在的目标目录以及动态切换工作区接口。"),
        workspace_path=str(new_proj),
        background=False,
    )
    assert new_proj.is_dir()
    assert Path(run["workspace_path"]).resolve() == new_proj

    client = TestClient(create_app(settings, service))
    switched_dir = (tmp_path / "switched_proj").resolve()
    patch_res = client.patch(f"/api/runs/{run['id']}/workspace", json={"workspace_path": str(switched_dir)})
    assert patch_res.status_code == 200
    assert Path(patch_res.json()["workspace_path"]).resolve() == switched_dir
    assert any(e["type"] == "workspace_changed" for e in patch_res.json()["events"])

    browse_res = client.get("/api/workspace/browse", params={"path": str(tmp_path)})
    assert browse_res.status_code == 200
    bdata = browse_res.json()
    assert bdata["is_dir"] is True
    dir_names = {d["name"] for d in bdata["dirs"]}
    assert {"auto_created_proj", "switched_proj"} <= dir_names


class _AlwaysFailToolsProvider(LLMProvider):
    def __init__(self) -> None:
        self.turn = 0

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        return None

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        self.turn += 1
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"fail_{self.turn}",
                    name="read_file",
                    arguments={"path": f"nonexistent_{self.turn}.py"},
                )
            ]
        )


def test_consecutive_failure_circuit_breaker(settings) -> None:
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="连续失败熔断测试", description="验证不同参数连续失败 6 轮后触发熔断保护。"))
    provider = _AlwaysFailToolsProvider()
    orch = SubAgentOrchestrator(
        settings,
        service.db,
        service.artifacts,
        provider_factory=lambda _m=None: provider,
    )
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert provider.turn == 6
    assert any(e["type"] == "circuit_breaker" for e in final["events"])
    assert "熔断" in (final.get("final_response") or "")


def test_context_snapshot_large_append_vs_cache_break(settings) -> None:
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="缓存归因测试", description="区分大增量稀释与真实前缀缓存失效。"))
    snap_dir = settings.runs_dir / run["id"] / "runtime" / "llm_calls"
    snap_dir.mkdir(parents=True, exist_ok=True)
    base = {
        "agent_id": "main-agent",
        "agent_label": "主 Agent",
        "model": "deepseek-flash",
        "system_hash": "sys1",
        "tools_hash": "tool1",
        "system_messages": [{"index": 1, "role": "system", "hash": "h1", "size_bytes": 100}],
        "tools": [{"name": "list_files", "description": "list"}],
    }
    (snap_dir / "1.json").write_text(
        json.dumps(
            {
                **base,
                "step": 1,
                "turn": 17,
                "prompt_tokens": 13140,
                "cached_tokens": 12800,
                "cache_hit_rate": 0.9741,
                "messages": [{"index": 1, "role": "system", "hash": "h1", "size_bytes": 100}],
            }
        ),
        encoding="utf-8",
    )
    (snap_dir / "2.json").write_text(
        json.dumps(
            {
                **base,
                "step": 2,
                "turn": 18,
                "prompt_tokens": 19287,
                "cached_tokens": 13696,
                "cache_hit_rate": 0.7101,
                "messages": [
                    {"index": 1, "role": "system", "hash": "h1", "size_bytes": 100},
                    {"index": 2, "role": "tool", "hash": "h2", "size_bytes": 12000},
                ],
            }
        ),
        encoding="utf-8",
    )
    (snap_dir / "3.json").write_text(
        json.dumps(
            {
                **base,
                "step": 3,
                "turn": 19,
                "prompt_tokens": 19500,
                "cached_tokens": 1000,
                "cache_hit_rate": 0.0513,
                "messages": [
                    {"index": 1, "role": "system", "hash": "h1", "size_bytes": 100},
                    {"index": 2, "role": "tool", "hash": "h2", "size_bytes": 12000},
                ],
            }
        ),
        encoding="utf-8",
    )

    snap2 = service.get_context_snapshot(run["id"], 2)
    assert snap2["attribution"]["kind"] == "large_append"
    snap3 = service.get_context_snapshot(run["id"], 3)
    assert snap3["attribution"]["kind"] == "cache_break"

"""Comprehensive tests for P0 commercial capabilities: streaming, checkpoints/rollback, HITL, routing/cost, bg commands & resume."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from multijagent.checkpoints import CheckpointManager
from multijagent.models import TaskBrief
from multijagent.providers import LLMProvider, LLMResponse, OpenAICompatibleProvider, ToolCall, estimate_call_cost
from multijagent.service import LiveStreamHub, RunService
from multijagent.subagents.runtime import SubAgentOrchestrator
from multijagent.web.app import create_app


# ---------------------------------------------------------------------------
# P0-1: Streaming Provider + LiveStreamHub + Shell Streaming
# ---------------------------------------------------------------------------
def test_p0_1_openai_chat_stream_sse_assembly_and_fallback() -> None:
    sse_body = (
        'data: {"choices":[{"delta":{"reasoning_content":"think "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"world","tool_calls":[{"index":0,"id":"c1","function":{"name":"read_file","arguments":"{\\"path\\":"}}]}}]}\n\n'
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"a.py\\"}"}}]},"finish_reason":"tool_calls"}]}\n\n'
        'data: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":50,"prompt_cache_hit_tokens":800}}\n\n'
        'data: [DONE]\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "sync-ok"}, "finish_reason": "stop"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleProvider(api_key="k", base_url="https://example.com/v1", model="deepseek-chat", client=client)
    deltas: list[dict[str, Any]] = []
    try:
        resp = provider.chat_stream([{"role": "user", "content": "hi"}], [], on_delta=deltas.append)
        assert resp.reasoning_content == "think "
        assert resp.content == "Hello world"
        assert len(resp.tool_calls) == 1
        assert resp.tool_calls[0].name == "read_file"
        assert resp.tool_calls[0].arguments == {"path": "a.py"}
        assert resp.usage["cached_tokens"] == 800
        assert resp.usage["cache_miss_tokens"] == 200
        assert any(d["kind"] == "content" for d in deltas)
        assert any(d["kind"] == "reasoning" for d in deltas)
    finally:
        provider.close()

    # Fallback to sync chat when gateway returns 400 for stream_options
    def fallback_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            return httpx.Response(400, json={"error": "stream_options unsupported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "sync-fallback"}, "finish_reason": "stop"}]})

    fb_client = httpx.Client(transport=httpx.MockTransport(fallback_handler))
    fb_provider = OpenAICompatibleProvider(api_key="k", base_url="https://example.com/v1", model="m", client=fb_client)
    try:
        resp2 = fb_provider.chat_stream([{"role": "user", "content": "hi"}], [])
        assert resp2.content == "sync-fallback"
    finally:
        fb_provider.close()


def test_p0_1_live_stream_hub_ring_buffer() -> None:
    hub = LiveStreamHub(max_per_run=5)
    for i in range(8):
        hub.publish("r1", {"type": "llm_delta", "text": str(i)})
    items = hub.get_after("r1", 0)
    assert len(items) == 5
    assert [it["text"] for it in items] == ["3", "4", "5", "6", "7"]
    later = hub.get_after("r1", items[2]["seq"])
    assert [it["text"] for it in later] == ["6", "7"]
    hub.clear("r1")
    assert hub.get_after("r1", 0) == []


# ---------------------------------------------------------------------------
# P0-2: Checkpoints, Unified Diff, Rollback & HITL Approval Gate
# ---------------------------------------------------------------------------
def test_p0_2_checkpoints_diff_and_rollback(settings, tmp_path: Path) -> None:
    service = RunService(settings)
    run = service.start_run(TaskBrief(title="检查点回滚测试", description="验证文件变更快照、Diff 与一键回滚。"), background=False)
    ws_dir = Path(run["workspace_path"])
    target_file = ws_dir / "app.py"
    target_file.write_text("v = 1\n", encoding="utf-8")

    cp_mgr = CheckpointManager(settings.runs_dir / run["id"] / "runtime" / "checkpoints")
    # Mutation 1: modify existing app.py
    target_file.write_text("v = 2\n", encoding="utf-8")
    cp1 = cp_mgr.record(
        abs_path=target_file,
        display_path="app.py",
        existed_before=True,
        before_text="v = 1\n",
        after_text="v = 2\n",
        agent_id="main-agent",
        agent_label="主 Agent",
        tool="edit_file",
    )
    assert cp1["added_lines"] == 1 and cp1["removed_lines"] == 1
    assert "-v = 1" in cp1["unified_diff"] and "+v = 2" in cp1["unified_diff"]

    # Mutation 2: create brand new extra.py
    extra_file = ws_dir / "extra.py"
    extra_file.write_text("NEW = True\n", encoding="utf-8")
    cp2 = cp_mgr.record(
        abs_path=extra_file,
        display_path="extra.py",
        existed_before=False,
        before_text=None,
        after_text="NEW = True\n",
        agent_id="main-agent",
        agent_label="主 Agent",
        tool="write_file",
    )

    client = TestClient(create_app(settings, service))
    listed = client.get(f"/api/runs/{run['id']}/checkpoints")
    assert listed.status_code == 200
    assert len(listed.json()) >= 6

    # Rollback to cp1 -> should delete extra.py AND restore app.py back to v = 1
    rb = client.post(f"/api/runs/{run['id']}/checkpoints/{cp1['id']}/rollback")
    assert rb.status_code == 200
    rb_data = rb.json()
    assert rb_data["rolled_back_count"] == 2
    assert not extra_file.exists()
    assert target_file.read_text(encoding="utf-8") == "v = 1\n"
    assert cp2["id"] != cp1["id"]


class _HighRiskProvider(LLMProvider):
    def __init__(self) -> None:
        self.turn = 0

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        return None

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        self.turn += 1
        if self.turn == 1:
            return LLMResponse(
                tool_calls=[ToolCall(id="c1", name="run_command", arguments={"command": "rm -rf /tmp/fake_dir"})]
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="c2",
                    name="finish_task",
                    arguments={"summary": "已按审批结果完成", "final_response": f"last_tool={messages[-1]['content']}"},
                )
            ]
        )


def test_p0_2_hitl_approval_gate_blocks_and_resolves(settings) -> None:
    cfg = settings.with_overrides(require_approval=True, allow_shell=True)
    service = RunService(cfg)
    run = service.create_run(TaskBrief(title="HITL 审批测试", description="验证高危命令阻塞等待审批并支持拒绝放行。"))
    orch = SubAgentOrchestrator(cfg, service.db, service.artifacts, provider_factory=lambda _m=None: _HighRiskProvider())
    service._orchestrators[run["id"]] = orch
    holder: dict[str, Any] = {}

    def _run() -> None:
        holder["final"] = orch.run(run["id"])

    t = threading.Thread(target=_run, daemon=True)
    t.start()

    client = TestClient(create_app(cfg, service))
    pending: list[dict[str, Any]] = []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        pending = client.get(f"/api/runs/{run['id']}/approvals").json()
        if pending:
            break
        time.sleep(0.05)
    assert len(pending) == 1
    aid = pending[0]["approval_id"]
    assert pending[0]["category"] == "destructive_command"

    res = client.post(f"/api/runs/{run['id']}/approvals/{aid}", json={"decision": "deny"})
    assert res.status_code == 200
    t.join(timeout=5.0)
    final = holder["final"]
    assert final["status"] == "completed"
    assert "拒绝" in (final.get("final_response") or "")
    assert any(e["type"] == "approval_required" for e in final["events"])
    assert any(e["type"] == "approval_resolved" for e in final["events"])


# ---------------------------------------------------------------------------
# P0-3: Real Cost Engine, Budget Guard & Tiered Routing
# ---------------------------------------------------------------------------
def test_p0_3_cost_accounting_and_budget_guard(settings) -> None:
    c = estimate_call_cost("deepseek-flash", prompt_tokens=1_000_000, cached_tokens=900_000, completion_tokens=100_000)
    assert c["cost_usd"] > 0
    assert c["cost_cny"] > c["cost_usd"]
    assert c["cached_savings_usd"] > 0

    class _ExpensiveProvider(LLMProvider):
        model = "gpt-4o"

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            return None

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            return LLMResponse(
                tool_calls=[ToolCall(id="c1", name="list_files", arguments={})],
                usage={"prompt_tokens": 200_000, "completion_tokens": 50_000, "cached_tokens": 0},
            )

    cfg = settings.with_overrides(max_cost_usd=0.05)
    service = RunService(cfg)
    run = service.create_run(TaskBrief(title="费用预算熔断", description="验证 max_cost_usd 超支自动拦截。"))
    orch = SubAgentOrchestrator(cfg, service.db, service.artifacts, provider_factory=lambda _m=None: _ExpensiveProvider())
    final = orch.run(run["id"])
    assert final["status"] == "failed"
    assert "费用预算" in (final.get("error") or "")


def test_p0_3_tiered_model_routing(settings) -> None:
    seen_models: list[str | None] = []

    class _RoutingProvider(LLMProvider):
        def __init__(self, model_name: str | None) -> None:
            self.model = model_name or "default-model"
            seen_models.append(model_name)
            self.turn = 0
            self.agent_type = "main"

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            self.agent_type = agent_type

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            self.turn += 1
            if self.agent_type == "explorer":
                return LLMResponse(
                    tool_calls=[ToolCall(id="r1", name="reply_to_parent", arguments={"status": "completed", "summary": "ok", "reply": "ok"})]
                )
            if self.turn == 1:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="s1",
                            name="spawn_subagent",
                            arguments={"agent_type": "explorer", "role": "调研员", "task": "请调研当前工作区文件结构并汇报"},
                        )
                    ]
                )
            return LLMResponse(tool_calls=[ToolCall(id="f1", name="finish_task", arguments={"summary": "done", "final_response": "done"})])

    cfg = settings.with_overrides(planner_model="planner-pro", fast_model="fast-mini")
    service = RunService(cfg)
    run = service.create_run(TaskBrief(title="分级路由测试", description="验证主代理使用 planner_model、explorer 使用 fast_model。"))
    orch = SubAgentOrchestrator(cfg, service.db, service.artifacts, provider_factory=lambda m=None: _RoutingProvider(m))
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert "planner-pro" in seen_models
    assert "fast-mini" in seen_models


# ---------------------------------------------------------------------------
# P0-4: Background Commands & Crash-Safe Main-Agent Resume
# ---------------------------------------------------------------------------
def test_p0_4_background_commands_and_resume(settings) -> None:
    cfg = settings.with_overrides(allow_shell=True)
    service = RunService(cfg)
    run = service.create_run(TaskBrief(title="后台命令与恢复", description="验证异步命令与中断后恢复保留历史消息。"))

    class _BgCmdProvider(LLMProvider):
        def __init__(self) -> None:
            self.turn = 0

        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            return None

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            self.turn += 1
            if self.turn == 1:
                cmd = f'"{sys.executable}" -c "import time; print(\'BG_READY\', flush=True); time.sleep(5)"'
                return LLMResponse(tool_calls=[ToolCall(id="b1", name="run_command", arguments={"command": cmd, "background": True})])
            if self.turn == 2:
                prev = json.loads(messages[-1]["content"])
                return LLMResponse(tool_calls=[ToolCall(id="b2", name="command_status", arguments={"task_id": prev["task_id"]})])
            if self.turn == 3:
                prev = json.loads(messages[-1]["content"])
                return LLMResponse(tool_calls=[ToolCall(id="b3", name="stop_command", arguments={"task_id": prev["task_id"]})])
            return LLMResponse(
                tool_calls=[ToolCall(id="b4", name="finish_task", arguments={"summary": "bg ok", "final_response": "bg ok"})]
            )

    orch = SubAgentOrchestrator(cfg, service.db, service.artifacts, provider_factory=lambda _m=None: _BgCmdProvider())
    final = orch.run(run["id"])
    assert final["status"] == "completed"
    assert any(e["type"] == "tool_call" and e["data"].get("tool") == "stop_command" and e["data"].get("ok") for e in final["events"])

    # Verify resume=True preserves saved messages rather than discarding them
    saved_before = service.db.get_run_messages(run["id"])
    assert len(saved_before) >= 4
    service.db.finish_run(run["id"], "interrupted", error="simulated crash")

    seen_msg_counts: list[int] = []

    class _ResumeCheckProvider(LLMProvider):
        def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
            return None

        def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
            seen_msg_counts.append(len(messages))
            return LLMResponse(tool_calls=[ToolCall(id="r1", name="finish_task", arguments={"summary": "resumed", "final_response": "resumed"})])

    orch2 = SubAgentOrchestrator(cfg, service.db, service.artifacts, provider_factory=lambda _m=None: _ResumeCheckProvider())
    resumed = orch2.run(run["id"], resume=True, resume_note="continue")
    assert resumed["status"] == "completed"
    assert seen_msg_counts[0] >= len(saved_before) + 1

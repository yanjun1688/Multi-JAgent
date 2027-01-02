"""Sprint 2 · 平台能力端到端测试（工具层 / 编排器层）。

只覆盖「工具 / 编排器 / 端到端」层，纯 db 与 memory 层断言已在
``tests/test_sprint2_memory.py`` / ``test_sprint2_trace.py`` /
``test_sprint2_fallback.py`` 中覆盖，本文件不重复，而是验证接线：

1. MEM-01/02/03：``read_memory`` 工具（读取、计数、截断、审计事件、白名单）与
   ``SubAgentRuntime`` 注入的轻量记忆索引（无正文全文、确定性、事件）。
2. PLAT-01：``write_artifact`` / ``deploy_local`` 的幂等重放（副作用只发生一次、
   失败不缓存、key 确定性）。
3. PERF-03：``FallbackProvider`` 行为 + 编排器 ``_build_provider_factory`` 接线
   （``provider_fallback`` 事件与 ``llm_call.used_fallback``）。
4. OBS-04：子代理线程 / 并行批次继承提交侧 trace（事件 ``data["trace_id"]``）。
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from multijagent.models import TaskBrief
from multijagent.providers import FallbackProvider
from multijagent.providers.base import LLMProvider, LLMResponse, ProviderError, ToolCall
from multijagent.providers.fallback import is_recoverable_error
from multijagent.service import RunService
from multijagent.storage import Workspace
from multijagent.subagents import SubAgentOrchestrator
from multijagent.subagents import runtime as runtime_module
from multijagent.subagents.runtime import SubAgentRuntime
from multijagent.subagents.tools import (
    SUBAGENT_TOOL_SPECS,
    AgentToolExecutor,
    _canonical_args_json,
    _idempotency_key,
)
from multijagent.tracing import trace_context

BRIEF = TaskBrief(title="Sprint2 平台能力", description="覆盖 read_memory / 记忆索引 / 幂等键 / fallback / trace 接线。")


# --------------------------------------------------------------------------- #
# 脚手架
# --------------------------------------------------------------------------- #
class _RuntimeStub:
    """最小 runtime 桩：只提供 db / skills，供 AgentToolExecutor 使用。"""

    def __init__(self, db: Any) -> None:
        self.db = db
        self.skills: list[Any] = []


def _workspace(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    ws.root.mkdir(parents=True, exist_ok=True)
    return ws


def _ensure_run(db: Any, run_id: str) -> None:
    """副作用工具（write_artifact → db.add_artifact）要求 run 已存在，缺失时先建一条。"""
    if db is None or not hasattr(db, "get_run") or not hasattr(db, "create_run"):
        return
    try:
        if db.get_run(run_id, include_events=False) is not None:
            return
        db.create_run(
            run_id=run_id,
            brief=BRIEF,
            provider="demo",
            model="scripted-demo-v1",
            workspace_path=".",
        )
    except Exception:  # noqa: BLE001 - 桩 db 没有 create_run 时静默跳过
        return


def _executor(
    settings: Any,
    tmp_path: Path,
    *,
    db: Any,
    artifacts: Any = None,
    deployment_manager: Any = None,
    allowed_tools: tuple[str, ...] = ("read_memory",),
    permission_mode: str = "workspace_write",
    emit: Any = None,
    run_id: str = "run-sprint2-platform",
) -> AgentToolExecutor:
    _ensure_run(db, run_id)
    return AgentToolExecutor(
        settings=settings,
        run_id=run_id,
        agent_id="main-agent",
        agent_label="主 Agent",
        allowed_tools=allowed_tools,
        write_scope=("*",),
        artifacts=artifacts,
        workspace=_workspace(tmp_path),
        test_runner=None,  # type: ignore[arg-type]
        deployment_manager=deployment_manager,
        runtime=_RuntimeStub(db),  # type: ignore[arg-type]
        depth=0,
        permission_mode=permission_mode,
        emit=emit,
    )


def _make_runtime(settings: Any, tmp_path: Path, *, db: Any, artifacts: Any, run_id: str, emit: Any):
    """直接构造 SubAgentRuntime，返回 (runtime, 事件收集器)。"""
    events: list[tuple[str, str, str | None, dict[str, Any] | None]] = []
    collector = emit or (lambda et, msg, aid, data: events.append((et, msg, aid, data)))
    workspace = _workspace(tmp_path)
    runtime = SubAgentRuntime(
        settings=settings,
        db=db,
        artifacts=artifacts,
        workspace=workspace,
        test_runner=None,  # type: ignore[arg-type]
        deployment_manager=None,  # type: ignore[arg-type]
        run_id=run_id,
        provider_factory=lambda _model=None: None,  # type: ignore[arg-type,return-value]
        emit=collector,
    )
    # 构造期之外不再提交任务，及时释放线程池。
    runtime._executor.shutdown(wait=False)
    return runtime, events


def _set_memory_ts(db_path: Path, mem_id: str, column: str, value: str) -> None:
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        conn.execute(f"UPDATE memories SET {column} = ? WHERE id = ?", (value, mem_id))
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# A. read_memory（工具层）
# --------------------------------------------------------------------------- #
def test_read_memory_returns_full_record_and_bumps_usage(make_settings, tmp_path: Path) -> None:
    """读取存在的记忆：返回完整字段、use_count 1→2、last_used_at 变化、updated_at 不变。"""
    settings = make_settings()
    service = RunService(settings)
    rec = service.db.save_memory(
        scope="global",
        content="架构约定：所有外部模型调用必须经由 provider 抽象层，不得在业务层直连 HTTP。",
        category="convention",
    )
    _set_memory_ts(Path(service.db.path), rec["id"], "last_used_at", "2020-01-01T00:00:00Z")
    seed_last_used = service.db.get_memory(rec["id"])["last_used_at"]
    executor = _executor(settings, tmp_path, db=service.db)

    first, terminal = executor.call("read_memory", {"id": rec["id"]})
    assert terminal is None
    assert first["ok"] is True
    memory = first["memory"]
    for field in (
        "id",
        "scope",
        "category",
        "content",
        "created_at",
        "updated_at",
        "last_used_at",
        "use_count",
    ):
        assert field in memory, f"read_memory 返回记录缺少字段 {field}"
    assert memory["id"] == rec["id"]
    assert memory["content"] == rec["content"]
    assert first["use_count"] == 1
    assert first["truncated"] is False
    # 回传的是 touch 之后的记录：last_used_at 必须被刷新，且与顶层 use_count 自洽
    # （旧实现回传 touch 前的快照，会出现 memory.use_count=0 而顶层 use_count=1 的自相矛盾）。
    assert memory["last_used_at"] and memory["last_used_at"] != seed_last_used, (
        f"last_used_at 未被刷新：{memory['last_used_at']!r} == 种子值 {seed_last_used!r}"
    )
    assert memory["use_count"] == 1, "memory.use_count 应与顶层 use_count 一致（同一次读取的自增结果）"
    assert memory["updated_at"] == rec["updated_at"]

    second, _ = executor.call("read_memory", {"id": rec["id"]})
    assert second["ok"] is True
    assert second["use_count"] == 2
    # touch_memory 绝不修改 updated_at（否则记忆索引排序会被打乱、击穿 KV-cache）。
    assert second["memory"]["updated_at"] == rec["updated_at"]
    assert second["memory"]["last_used_at"] is not None


def test_read_memory_missing_id_returns_error(make_settings, tmp_path: Path) -> None:
    """不存在的 id：返回 ok=False + 「记忆不存在」，不抛异常。"""
    settings = make_settings()
    service = RunService(settings)
    executor = _executor(settings, tmp_path, db=service.db)
    res, _ = executor.call("read_memory", {"id": "mem-does-not-exist"})
    assert res["ok"] is False
    assert "记忆不存在" in str(res["error"])
    assert "mem-does-not-exist" in str(res["error"])


@pytest.mark.parametrize("bad_args", [{"id": ""}, {"id": "   "}, {"id": 123}, {}])
def test_read_memory_blank_or_invalid_id_returns_error(make_settings, tmp_path: Path, bad_args) -> None:
    """空白 / 非字符串 / 缺失 id → ok=False（ValueError 被 call() 捕获，不向上抛）。"""
    settings = make_settings()
    service = RunService(settings)
    executor = _executor(settings, tmp_path, db=service.db)
    res, terminal = executor.call("read_memory", bad_args)
    assert terminal is None
    assert res["ok"] is False
    assert res["error"]
    if bad_args.get("id") == "" or bad_args.get("id") == "   ":
        assert res["error"] == "id 不能为空"
    else:
        assert "id" in res["error"]


def test_read_memory_max_chars_truncates_content(make_settings, tmp_path: Path) -> None:
    """max_chars=50 → truncated True 且返回正文长度 ≤ 50（记录原文仍完整落库）。"""
    settings = make_settings()
    service = RunService(settings)
    body = "".join(f"第{i}段约定内容；" for i in range(60))  # 约 480 字
    rec = service.db.save_memory(scope="global", content=body, category="convention")
    executor = _executor(settings, tmp_path, db=service.db)

    res, _ = executor.call("read_memory", {"id": rec["id"], "max_chars": 50})
    assert res["ok"] is True
    assert res["truncated"] is True
    assert len(res["memory"]["content"]) <= 50
    assert res["memory"]["content"] == body[:50]
    # 截断只影响返回值，不改存储原文。
    assert service.db.get_memory(rec["id"])["content"] == body

    full, _ = executor.call("read_memory", {"id": rec["id"]})
    assert full["truncated"] is False
    assert len(full["memory"]["content"]) == len(body)


@pytest.mark.parametrize("bad_max", [0, -5, "abc", None, True])
def test_read_memory_invalid_max_chars_falls_back_to_default(make_settings, tmp_path: Path, bad_max) -> None:
    """非法 max_chars（0/负数/非数字/布尔）→ 回落默认 2000 并夹到 [1,4000]。"""
    settings = make_settings()
    service = RunService(settings)
    body = "x" * 3000  # save_memory 上限 4000，足够验证 2000 回落
    rec = service.db.save_memory(scope="global", content=body, category="general")
    executor = _executor(settings, tmp_path, db=service.db)

    res, _ = executor.call("read_memory", {"id": rec["id"], "max_chars": bad_max})
    assert res["ok"] is True
    content = res["memory"]["content"]
    assert len(content) == 2000
    assert res["truncated"] is True

    # 上限夹取：超过 4000 的请求被夹到 4000。
    big, _ = executor.call("read_memory", {"id": rec["id"], "max_chars": 99999})
    assert big["ok"] is True
    assert len(big["memory"]["content"]) == 3000


def test_read_memory_emits_memory_used_event_every_read(make_settings, tmp_path: Path) -> None:
    """每次读取都发一条 memory_used 事件，data 含 6 个约定键。"""
    settings = make_settings()
    service = RunService(settings)
    rec = service.db.save_memory(scope="global", content="避坑：pytest 的 tmp_path 每次调用都会变化。", category="pitfall")
    events: list[tuple[str, str, dict[str, Any]]] = []
    executor = _executor(settings, tmp_path, db=service.db, emit=lambda et, msg, data: events.append((et, msg, data)))

    executor.call("read_memory", {"id": rec["id"]})
    executor.call("read_memory", {"id": rec["id"], "max_chars": 10})

    used = [e for e in events if e[0] == "memory_used"]
    assert len(used) == 2, "每次 read_memory 都要有且只有一条 memory_used 事件"
    assert [e[2]["use_count"] for e in used] == [1, 2]
    for _et, message, data in used:
        assert message and rec["id"] in message
        assert set(data) == {"memory_id", "use_count", "chars", "scope", "category", "truncated"}
        assert data["memory_id"] == rec["id"]
        assert data["scope"] == "global"
        assert data["category"] == "pitfall"
        assert data["chars"] == len(rec["content"])
    assert used[0][2]["truncated"] is False
    assert used[1][2]["truncated"] is True
    # 工具调用审计事件本身也照常产生。
    assert any(e[0] == "tool_call" for e in events)


def test_read_memory_is_whitelisted_for_read_only_role(make_settings, tmp_path: Path) -> None:
    """read_memory 在 SUBAGENT_TOOL_SPECS 中，且只读模式下仍可用（不是写工具）。"""
    assert "read_memory" in SUBAGENT_TOOL_SPECS
    spec = SUBAGENT_TOOL_SPECS["read_memory"]
    params = spec["function"]["parameters"] if "function" in spec else spec["parameters"]
    assert params["required"] == ["id"]

    settings = make_settings()
    service = RunService(settings)
    rec = service.db.save_memory(scope="global", content="只读角色也能读记忆。", category="general")
    executor = _executor(
        settings,
        tmp_path,
        db=service.db,
        allowed_tools=("read_memory", "write_file"),
        permission_mode="read_only",
    )
    assert "read_memory" in executor.allowed_tools
    assert "write_file" not in executor.allowed_tools  # 写工具被只读模式过滤

    res, _ = executor.call("read_memory", {"id": rec["id"]})
    assert res["ok"] is True
    assert res["memory"]["id"] == rec["id"]


# --------------------------------------------------------------------------- #
# B. 记忆索引注入（SubAgentRuntime 层）
# --------------------------------------------------------------------------- #
def _seed_three_memories(db: Any, scope: str) -> tuple[list[dict[str, Any]], str]:
    body = "详细正文" * 75  # 300 字，绝不应整段进入索引
    first = db.save_memory(scope=scope, content=f"约定一：{body}", category="convention")
    second = db.save_memory(scope=scope, content="约定二：产物必须带 idempotency_key。", category="convention")
    third = db.save_memory(scope=scope, content="偏好一：中文回复，结论先行。", category="preference")
    db.touch_memory(third["id"])  # use_count = 1 → 索引里应出现「用×1」
    return [first, second, third], body


def test_runtime_injects_lightweight_memory_index(make_settings, tmp_path: Path) -> None:
    """3 条记忆（2 类、1 条 use_count>0）→ 注入轻量索引：有 id/分类/摘要，无正文全文。"""
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)
    ws = _workspace(tmp_path)
    mems, body = _seed_three_memories(service.db, str(ws.root))

    runtime, _events = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)

    context = runtime.memory_context
    assert context, "有记忆时 memory_context 不应为空"
    assert context.startswith("记忆索引"), context[:40]
    assert len(context) <= 1800
    assert len(runtime.memory_index_entries) == 3
    assert body not in context, "记忆正文全文绝不能被注入提示词"
    for mem in mems:
        assert mem["id"] in context
    assert "[convention]" in context and "[preference]" in context
    assert "用×1" in context
    assert "read_memory" in context  # 索引本身要提示按需读全文的入口


def test_runtime_emits_memory_injected_event(make_settings, tmp_path: Path) -> None:
    """memory_injected 事件 data 含 count / index_chars / categories / ids。"""
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)
    ws = _workspace(tmp_path)
    mems, _body = _seed_three_memories(service.db, str(ws.root))

    runtime, events = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)

    injected = [e for e in events if e[0] == "memory_injected"]
    assert len(injected) == 1, "构造期应发恰好一条 memory_injected 事件"
    _et, message, agent_id, data = injected[0]
    assert agent_id is None
    assert data is not None
    assert data["count"] == 3
    assert data["index_chars"] == len(runtime.memory_context)
    assert data["categories"] == {"convention": 2, "preference": 1}
    assert set(data["ids"]) == {m["id"] for m in mems}
    assert "3 条" in message and "正文不注入提示词" in message


def test_runtime_without_memories_injects_nothing(make_settings, tmp_path: Path) -> None:
    """无记忆时 memory_context == ""，且不产生 memory_injected 事件。"""
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)

    runtime, events = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)

    assert runtime.memory_context == ""
    assert runtime.memory_index_entries == []
    assert [e for e in events if e[0] == "memory_injected"] == []


def test_runtime_memory_index_is_byte_stable_across_constructions(make_settings, tmp_path: Path) -> None:
    """同一份数据两次构造运行时：memory_context 逐字符相同（KV-cache 前缀稳定）。"""
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)
    ws = _workspace(tmp_path)
    _seed_three_memories(service.db, str(ws.root))

    first, _e1 = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)
    # 读记忆会累加 use_count，但索引里的「用×N」会变；这里验证的是“同数据”确定性。
    second, _e2 = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)
    assert first.memory_context == second.memory_context
    # 再建第三个运行时（中间不读任何记忆）→ 仍逐字符一致
    third, _e3 = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)
    assert first.memory_context == third.memory_context


def test_runtime_memory_injected_emitter_failure_is_swallowed(make_settings, tmp_path: Path) -> None:
    """emitter 抛异常绝不影响 SubAgentRuntime 构造（内部 try/except 兜底）。"""

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("emitter 炸了")

    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)
    ws = _workspace(tmp_path)
    _seed_three_memories(service.db, str(ws.root))

    runtime, _events = _make_runtime(
        settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=_boom
    )
    assert runtime.memory_context.startswith("记忆索引")
    assert len(runtime.memory_index_entries) == 3


def test_memory_index_hides_overflow_entries_per_category(make_settings, tmp_path: Path) -> None:
    """同一分类 7 条 → 索引每类最多 5 条并提示「其余 2 条」（编排器注入侧的 per_category 生效）。"""
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)
    ws = _workspace(tmp_path)
    for idx in range(7):
        service.db.save_memory(scope=str(ws.root), content=f"同分类第 {idx} 条：内容 {idx}", category="convention")

    runtime, _events = _make_runtime(settings, tmp_path, db=service.db, artifacts=service.artifacts, run_id=run["id"], emit=None)
    context = runtime.memory_context
    assert len(runtime.memory_index_entries) == 7
    assert "其余 2 条" in context
    assert context.count("同分类第") == 5, "每类最多展示 5 条摘要"
    assert len(context) <= 1800


# --------------------------------------------------------------------------- #
# C. PLAT-01 幂等键（工具层）
# --------------------------------------------------------------------------- #
def test_write_artifact_idempotent_replay_skips_second_write(make_settings, tmp_path: Path, monkeypatch) -> None:
    """write_artifact 同参数两次：写盘只发生 1 次，第二次 replayed=True 且结果一致。"""
    settings = make_settings()
    service = RunService(settings)
    calls = {"n": 0}
    original = service.artifacts.write_text

    def counting_write_text(**kwargs):
        calls["n"] += 1
        return original(**kwargs)

    monkeypatch.setattr(service.artifacts, "write_text", counting_write_text)
    executor = _executor(
        settings,
        tmp_path,
        db=service.db,
        artifacts=service.artifacts,
        allowed_tools=("write_artifact",),
        run_id="run-idem-artifact",
    )
    args = {"name": "review-report.md", "content": "# 报告\n\n零缺陷。\n", "title": "评审报告"}

    first, _ = executor.call("write_artifact", args)
    second, _ = executor.call("write_artifact", dict(args))

    assert first["ok"] is True and second["ok"] is True
    assert calls["n"] == 1, "命中幂等键时不得再次写盘"
    assert len(executor.artifacts_written) == 1, "重复产物不得重复记账"
    assert first["replayed"] is False
    assert second["replayed"] is True
    assert first["idempotency_key"] == second["idempotency_key"]
    assert second["artifact"] == first["artifact"]


def test_write_artifact_different_args_do_not_replay(make_settings, tmp_path: Path) -> None:
    """write_artifact 不同参数：两次都真写、replayed=False、幂等键不同。"""
    settings = make_settings()
    service = RunService(settings)
    executor = _executor(
        settings,
        tmp_path,
        db=service.db,
        artifacts=service.artifacts,
        allowed_tools=("write_artifact",),
        run_id="run-idem-artifact-2",
    )

    first, _ = executor.call("write_artifact", {"name": "a.md", "content": "第一份"})
    second, _ = executor.call("write_artifact", {"name": "b.md", "content": "第二份"})

    assert first["ok"] is True and second["ok"] is True
    assert first["replayed"] is False and second["replayed"] is False
    assert first["idempotency_key"] != second["idempotency_key"]
    assert len(executor.artifacts_written) == 2


class _FakeDeploymentManager:
    """可编排结果的 DeploymentManager 替身：记录调用次数并返回固定部署记录。"""

    def __init__(self, *, healthy: bool = True) -> None:
        self.calls: list[int | None] = []
        self.healthy = healthy

    def deploy(self, *, run_id: str, workspace: Any, stage_id: str = "deploy", version: int = 1, requested_port=None):
        self.calls.append(requested_port)
        if self.healthy:
            return {
                "status": "healthy",
                "url": "http://127.0.0.1:8801",
                "port": 8801,
                "pid": 4242,
                "checks": [{"name": "health", "ok": True}],
            }
        return {
            "status": "failed",
            "url": "",
            "port": 0,
            "pid": 0,
            "checks": [{"name": "health", "ok": False}],
            "error": "健康检查未通过",
        }


def test_deploy_local_idempotent_replay_skips_second_deploy(make_settings, tmp_path: Path) -> None:
    """deploy_local 同参数两次：deploy 只被调用 1 次，第二次回放同一 url/port/pid。"""
    settings = make_settings()
    service = RunService(settings)
    manager = _FakeDeploymentManager(healthy=True)
    executor = _executor(
        settings,
        tmp_path,
        db=service.db,
        deployment_manager=manager,
        allowed_tools=("deploy_local",),
        run_id="run-idem-deploy",
    )
    args = {"port": 8801}

    first, _ = executor.call("deploy_local", args)
    second, _ = executor.call("deploy_local", args)

    assert first["ok"] is True
    assert len(manager.calls) == 1, "命中幂等键时不得再次触发真实部署"
    assert first["replayed"] is False
    assert second["replayed"] is True
    assert first["idempotency_key"] == second["idempotency_key"]
    assert (second["url"], second["port"], second["pid"]) == (first["url"], first["port"], first["pid"])
    assert second["url"] == "http://127.0.0.1:8801"


def test_deploy_local_failure_is_not_cached_and_can_retry(make_settings, tmp_path: Path) -> None:
    """部署失败（非 healthy）不写幂等表：再调用会真重试，两次都 replayed=False。"""
    settings = make_settings()
    service = RunService(settings)
    manager = _FakeDeploymentManager(healthy=False)
    executor = _executor(
        settings,
        tmp_path,
        db=service.db,
        deployment_manager=manager,
        allowed_tools=("deploy_local",),
        run_id="run-idem-deploy-fail",
    )
    args = {"port": 8802}

    first, _ = executor.call("deploy_local", args)
    second, _ = executor.call("deploy_local", args)

    assert first["ok"] is False and first["status"] == "failed"
    assert second["ok"] is False
    assert len(manager.calls) == 2, "失败结果不得缓存，重试必须真的触发部署"
    assert first["replayed"] is False and second["replayed"] is False
    assert service.db.get_idempotent_result(_idempotency_key("run-idem-deploy-fail", "deploy_local", args)) is None


def test_idempotency_key_is_stable_and_args_order_independent() -> None:
    """幂等键：键序无关、run_id / tool 变更必然不同、与规范 JSON 一致。"""
    a = {"name": "x.md", "content": "hi", "title": None}
    b = {"title": None, "content": "hi", "name": "x.md"}

    assert _canonical_args_json(a) == _canonical_args_json(b)
    assert _idempotency_key("run-1", "write_artifact", a) == _idempotency_key("run-1", "write_artifact", b)
    assert _idempotency_key("run-1", "write_artifact", a) != _idempotency_key("run-2", "write_artifact", a)
    assert _idempotency_key("run-1", "write_artifact", a) != _idempotency_key("run-1", "deploy_local", a)
    key = _idempotency_key("run-1", "write_artifact", a)
    assert len(key) == 64 and key.isalnum()


# --------------------------------------------------------------------------- #
# D. PERF-03 Fallback
# --------------------------------------------------------------------------- #
class _StatusError(ProviderError):
    """带 HTTP 状态码的 provider 异常替身。"""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class _ScriptedChatProvider(LLMProvider):
    """最小 provider 替身：可指定失败异常 / 固定回复 / 工具调用脚本。"""

    def __init__(self, model: str, *, error: BaseException | None = None, content: str = "ok") -> None:
        self.model = model
        self._error = error
        self._content = content
        self.calls = 0

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return LLMResponse(
            content=self._content,
            usage={"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
        )


def test_fallback_provider_switches_on_recoverable_429() -> None:
    """主模型 429 → 切备用成功：last_model/last_used_fallback/fallback_used_count 全部正确。"""
    exc = _StatusError("HTTP 429 too many requests", 429)
    assert is_recoverable_error(exc) is True

    primary = _ScriptedChatProvider("primary-model", error=exc)
    backup = _ScriptedChatProvider("backup-model", content="备用模型回答")
    seen: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, backup, on_fallback=seen.append)

    assert provider.model == "primary-model"  # 标签/账单仍报主模型
    response = provider.chat([{"role": "user", "content": "hi"}], [])

    assert response.content == "备用模型回答"
    assert primary.calls == 1 and backup.calls == 1
    assert provider.last_model == "backup-model"
    assert provider.last_used_fallback is True
    assert provider.fallback_used_count == 1
    assert seen and seen[0]["from_model"] == "primary-model" and seen[0]["to_model"] == "backup-model"
    assert seen[0]["stage"] == "chat" and seen[0]["error_type"] == "_StatusError"


def test_orchestrator_emits_provider_fallback_and_marks_llm_call(make_settings, tmp_path: Path, monkeypatch) -> None:
    """编排器接线：主模型 429 → 落库 provider_fallback 事件，llm_call 标记备用模型 + used_fallback。"""
    settings = make_settings()
    service = RunService(settings)
    created: list[FallbackProvider] = []

    def fake_create_provider(_settings, *, model_override=None, on_fallback=None):
        provider = FallbackProvider(
            _ScriptedChatProvider("primary-model", error=_StatusError("HTTP 429 too many requests", 429)),
            _ScriptedChatProvider("backup-model", content="备用模型已完成任务。"),
            on_fallback=on_fallback,
        )
        created.append(provider)
        return provider

    monkeypatch.setattr(runtime_module, "create_provider", fake_create_provider)

    run = service.create_run(BRIEF)
    orch = SubAgentOrchestrator(settings, service.db, service.artifacts)
    final = orch.run(run["id"])
    assert final["status"] == "completed"

    events = service.db.get_events_after(run["id"], 0, 1000)
    fallback_events = [e for e in events if e["type"] == "provider_fallback"]
    assert fallback_events, "fallback 切换必须写成 provider_fallback 事件落库"
    data = fallback_events[0]["data"]
    assert data["from_model"] == "primary-model"
    assert data["to_model"] == "backup-model"
    assert "429" in data["reason"]
    assert data["error_type"] == "_StatusError"
    assert data["stage"] == "chat"
    # 事件在 _record_success 之前发出，因此 payload 里的计数是「切换前」的值。
    assert data["fallback_used_count"] == 0
    assert created and created[-1].fallback_used_count == 1

    llm_calls = [e for e in events if e["type"] == "llm_call" and not e["data"].get("is_subagent")]
    assert llm_calls
    assert llm_calls[0]["data"]["model"] == "backup-model"
    assert llm_calls[0]["data"]["used_fallback"] is True


def test_orchestrator_primary_success_has_no_fallback_event(make_settings, tmp_path: Path, monkeypatch) -> None:
    """主模型正常：不产生 provider_fallback 事件，llm_call.used_fallback is False 且 model 是主模型。"""
    settings = make_settings()
    service = RunService(settings)

    def fake_create_provider(_settings, *, model_override=None, on_fallback=None):
        return FallbackProvider(
            _ScriptedChatProvider("primary-model", content="主模型已完成任务。"),
            _ScriptedChatProvider("backup-model", content="备用模型回答"),
            on_fallback=on_fallback,
        )

    monkeypatch.setattr(runtime_module, "create_provider", fake_create_provider)

    run = service.create_run(BRIEF)
    orch = SubAgentOrchestrator(settings, service.db, service.artifacts)
    final = orch.run(run["id"])
    assert final["status"] == "completed"

    events = service.db.get_events_after(run["id"], 0, 1000)
    assert [e for e in events if e["type"] == "provider_fallback"] == []
    llm_calls = [e for e in events if e["type"] == "llm_call" and not e["data"].get("is_subagent")]
    assert llm_calls
    assert llm_calls[0]["data"]["model"] == "primary-model"
    assert llm_calls[0]["data"]["used_fallback"] is False


# --------------------------------------------------------------------------- #
# E. OBS-04 trace 继承（编排器层）
# --------------------------------------------------------------------------- #
class _BackgroundSubagentProvider(LLMProvider):
    """主 Agent 派发一个后台子代理 → wait_subagents → 结束；子代理直接 reply_to_parent。"""

    model = "trace-test-model"

    def __init__(self) -> None:
        self._local = threading.local()
        self._turns: dict[str, int] = {}
        self._lock = threading.Lock()

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        self._local.agent_id = agent_id
        self._local.agent_type = agent_type

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        agent_id = getattr(self._local, "agent_id", "main-agent")
        agent_type = getattr(self._local, "agent_type", "main")
        with self._lock:
            turn = self._turns.get(agent_id, 0)
            self._turns[agent_id] = turn + 1
        usage = {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13}
        if agent_type == "main":
            if turn == 0:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="bg1",
                            name="spawn_subagent",
                            arguments={
                                "agent_type": "explorer",
                                "role": "后台探索者",
                                "task": "查看工作区结构",
                                "background": True,
                            },
                        )
                    ],
                    usage=usage,
                )
            if turn == 1:
                return LLMResponse(tool_calls=[ToolCall(id="w1", name="wait_subagents", arguments={})], usage=usage)
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="f1",
                        name="finish_task",
                        arguments={"summary": "trace 验证完成", "final_response": "trace 已全链路传播。"},
                    )
                ],
                usage=usage,
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="er1",
                    name="reply_to_parent",
                    arguments={"status": "completed", "summary": "探索完成", "reply": "工作区结构已确认。"},
                )
            ],
            usage=usage,
        )


def _run_with_background_subagent(make_settings, tmp_path: Path, *, traced: bool):
    settings = make_settings()
    service = RunService(settings)
    run = service.create_run(BRIEF)
    provider = _BackgroundSubagentProvider()
    orch = SubAgentOrchestrator(settings, service.db, service.artifacts, provider_factory=lambda _m=None: provider)
    if traced:
        with trace_context("tr-sprint2"):
            final = orch.run(run["id"])
    else:
        final = orch.run(run["id"])
    assert final["status"] == "completed"
    return service, run, final


def test_subagent_thread_events_inherit_trace_id(make_settings, tmp_path: Path) -> None:
    """子代理线程内产生的事件（llm_call / subagent_replied）继承提交侧 trace。"""
    service, run, _final = _run_with_background_subagent(make_settings, tmp_path, traced=True)
    events = service.db.get_events_after(run["id"], 0, 1000)

    sub_llm_calls = [e for e in events if e["type"] == "llm_call" and e["data"].get("is_subagent") is True]
    assert sub_llm_calls, "后台子代理必须产生 llm_call 事件"
    assert all(e["data"].get("trace_id") == "tr-sprint2" for e in sub_llm_calls)

    replied = [e for e in events if e["type"] == "subagent_replied"]
    assert replied, "后台子代理必须写 subagent_replied 事件"
    assert replied[0]["data"].get("trace_id") == "tr-sprint2"

    # 主线程事件同样带 trace（对照组：证明不是只有线程内才写）。
    main_llm_calls = [e for e in events if e["type"] == "llm_call" and not e["data"].get("is_subagent")]
    assert main_llm_calls
    assert all(e["data"].get("trace_id") == "tr-sprint2" for e in main_llm_calls)


def test_events_have_no_trace_id_without_context(make_settings, tmp_path: Path) -> None:
    """无 trace 上下文时，编排器/子代理产生的事件里不强行生成 trace_id 键。

    RunService 自己在建 run / 排队 / 恢复这几条生命周期事件上会主动生成 trace_id
    （OBS-04 的 API 层语义，属正确行为），所以这里只检查编排器运行时事件。
    """
    service, run, _final = _run_with_background_subagent(make_settings, tmp_path, traced=False)
    events = service.db.get_events_after(run["id"], 0, 1000)
    assert events, "run 过程必须产生事件"
    service_events = {
        "run_created",
        "run_queued",
        "run_started",
        "run_queued_for_slot",
        "run_resume_queued",
        "run_followup_queued",
    }
    runtime_events = [e for e in events if e["type"] not in service_events]
    assert runtime_events, "run 过程必须产生编排器运行时事件"
    offenders = [e["type"] for e in runtime_events if "trace_id" in (e["data"] or {})]
    assert offenders == [], f"无 trace 上下文时不应有 trace_id 键，但发现: {offenders[:5]}"

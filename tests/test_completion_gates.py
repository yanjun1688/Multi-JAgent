"""Anti-overclaiming: task ledger (Layer 1), completion gates (Layer 2), verifier (Layer 3)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from multijagent.checkpoints import ApprovalManager, CheckpointManager
from multijagent.config import Settings
from multijagent.models import TaskBrief
from multijagent.service import RunService
from multijagent.storage import ArtifactStore, Workspace
from multijagent.subagents.profiles import BUILTIN_PROFILES, SubAgentRegistry
from multijagent.subagents.tools import AgentToolExecutor
from multijagent.task_ledger import (
    TASK_REMINDER_MARKER,
    apply_task_reminder,
    format_open_tasks_reminder,
    orphan_new_modules,
)
from multijagent.web.app import create_app


class _StubTestRunner:
    """Deterministic stand-in for TestRunner: gate tests must not depend on a real pytest run."""

    def __init__(self, *, ok: bool = True) -> None:
        self.ok = ok
        self.calls = 0

    def run(self, **_kwargs) -> dict[str, object]:
        self.calls += 1
        return {
            "ok": self.ok,
            "passed": 1 if self.ok else 0,
            "failed": 0 if self.ok else 1,
            "errors": 0,
            "skipped": 0,
            "cases": [],
            "version": self.calls,
        }


def _settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "root": tmp_path,
        "data_dir": tmp_path / "data",
        "runs_dir": tmp_path / "runs",
        "provider": "demo",
        "model": "scripted-demo-v1",
        "deploy_port": 0,
        "completion_gates_enabled": True,
    }
    values.update(overrides)
    return Settings(**values)


def _service_and_run(tmp_path: Path, **overrides):
    settings = _settings(tmp_path, **overrides)
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="Anti overclaiming", description="completion gate test run"))
    return settings, service, str(run["id"])


class _StubRuntime:
    """Minimal runtime surface used by the tool executor in these tests."""

    def __init__(self, db) -> None:
        self.db = db


def _executor(
    tmp_path: Path,
    settings: Settings,
    service,
    *,
    allowed_tools: tuple[str, ...] = (
        "write_file",
        "edit_file",
        "run_tests",
        "create_tasks",
        "update_task",
        "list_tasks",
        "finish_task",
    ),
    workspace_root: Path | None = None,
    runtime: object | None = None,
) -> AgentToolExecutor:
    workspace = Workspace(workspace_root or (tmp_path / "ws"))
    workspace.root.mkdir(parents=True, exist_ok=True)
    artifacts = ArtifactStore(service.db, settings.runs_dir)
    return AgentToolExecutor(
        settings=settings,
        run_id=_CURRENT_RUN_ID["value"],
        agent_id="main-agent",
        agent_label="主 Agent",
        allowed_tools=allowed_tools,
        write_scope=("*",),
        artifacts=artifacts,
        workspace=workspace,
        test_runner=_StubTestRunner(),
        deployment_manager=None,  # type: ignore[arg-type]
        runtime=(runtime if runtime is not None else _StubRuntime(service.db)),  # type: ignore[arg-type]
        depth=0,
        permission_mode="full_access",
        emit=lambda *_args: None,
        checkpoints=CheckpointManager(tmp_path / "cp"),
        approvals=ApprovalManager(enabled=False, emit=lambda *_a: None, is_cancelled=lambda: False),
    )


_CURRENT_RUN_ID = {"value": ""}


def _build(tmp_path: Path, **overrides):
    settings, service, run_id = _service_and_run(tmp_path, **overrides)
    _CURRENT_RUN_ID["value"] = run_id
    return settings, service, run_id, _executor(tmp_path, settings, service)


# ------------------------------------------------------------------ Layer 1: DB
def test_run_tasks_crud_and_status_validation(tmp_path: Path) -> None:
    _settings_obj, service, run_id = _service_and_run(tmp_path)

    created = service.db.create_tasks(
        run_id,
        [
            {"title": "实现任务账本", "acceptance_criteria": "run_tasks 有 CRUD"},
            {"title": "接入 finish_task 门禁"},
            {"title": "   "},
        ],
    )
    assert len(created) == 2
    assert [task["status"] for task in created] == ["pending", "pending"]
    first_id = created[0]["id"]

    listed = service.db.list_tasks(run_id)
    assert [task["id"] for task in listed] == [task["id"] for task in created]

    updated = service.db.update_task(run_id, first_id, status="in_progress")
    assert updated is not None
    assert updated["status"] == "in_progress"

    done = service.db.update_task(run_id, first_id, status="done", evidence="pytest 3 passed")
    assert done is not None
    assert done["status"] == "done"
    assert done["evidence"] == "pytest 3 passed"

    # blocked 必须说明原因，否则拒绝写入。
    try:
        service.db.update_task(run_id, first_id, status="blocked")
    except ValueError as exc:
        assert "blocked_reason" in str(exc)
    else:  # pragma: no cover - 明确失败优于静默通过
        raise AssertionError("status=blocked 缺少 blocked_reason 时应抛 ValueError")

    blocked = service.db.update_task(run_id, first_id, status="blocked", blocked_reason="等待外部依赖")
    assert blocked is not None
    assert blocked["blocked_reason"] == "等待外部依赖"

    assert service.db.get_task(run_id, "task-missing") is None
    assert len(service.db.open_tasks(run_id)) == 1  # 第二条仍是 pending


def test_tasks_api_endpoint_returns_ledger(tmp_path: Path) -> None:
    settings, service, run_id = _service_and_run(tmp_path)
    service.db.create_tasks(run_id, [{"title": "任务 A", "acceptance_criteria": "有接口"}])
    app = create_app(settings, service=service)
    client = TestClient(app)

    response = client.get(f"/api/runs/{run_id}/tasks")

    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 1
    assert payload[0]["title"] == "任务 A"
    assert payload[0]["status"] == "pending"

    assert client.get("/api/runs/run-missing/tasks").status_code == 404


# ------------------------------------------------------- Layer 1: compaction
def test_compaction_reminder_reinjects_open_tasks(tmp_path: Path) -> None:
    _settings_obj, service, run_id = _service_and_run(tmp_path)
    service.db.create_tasks(
        run_id,
        [
            {"title": "接线 exec_core", "acceptance_criteria": "前台 run_command 走白名单"},
            {"title": "已完成的事"},
        ],
    )
    tasks = service.db.list_tasks(run_id)
    service.db.update_task(run_id, tasks[1]["id"], status="done", evidence="已合并")

    note = format_open_tasks_reminder(service.db, run_id)
    assert TASK_REMINDER_MARKER in note
    assert "接线 exec_core" in note
    assert "已完成的事" not in note

    messages: list[dict[str, object]] = [
        {"role": "system", "content": "base system prompt"},
        {"role": "user", "content": "开始工作"},
        {"role": "assistant", "content": "<compacted-summary>..."},
    ]
    assert apply_task_reminder(service.db, run_id, messages) is True
    assert messages[1]["role"] == "system"
    assert TASK_REMINDER_MARKER in str(messages[1]["content"])

    # 再次注入不会累积重复提醒。
    assert apply_task_reminder(service.db, run_id, messages) is True
    markers = [m for m in messages if TASK_REMINDER_MARKER in str(m.get("content") or "")]
    assert len(markers) == 1


def test_compaction_reminder_is_noop_without_open_tasks(tmp_path: Path) -> None:
    _settings_obj, service, run_id = _service_and_run(tmp_path)
    created = service.db.create_tasks(run_id, [{"title": "全部完成"}])
    service.db.update_task(run_id, created[0]["id"], status="done", evidence="ok")

    messages: list[dict[str, object]] = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    assert apply_task_reminder(service.db, run_id, messages) is False
    assert len(messages) == 2


# ------------------------------------------------- Layer 2: gate 1 (open tasks)
def test_finish_task_blocked_by_open_tasks_then_allowed(tmp_path: Path) -> None:
    _settings, service, run_id, executor = _build(tmp_path)

    created, _ = executor.call("create_tasks", {"tasks": [{"title": "实现门禁", "acceptance_criteria": "有单测"}]})
    assert created["ok"] is True
    task_id = created["tasks"][0]["id"]

    blocked, terminal = executor.call("finish_task", {"summary": "做完了", "final_response": "全部完成"})
    assert terminal is None
    assert blocked["ok"] is False
    assert any("Open Tasks Gate" in item for item in blocked["blockers"])
    assert any(event["type"] == "completion_gate_blocked" for event in service.db.get_run(run_id)["events"])

    executor.call("update_task", {"task_id": task_id, "status": "in_progress"})
    still_blocked, terminal = executor.call("finish_task", {"summary": "做完了", "final_response": "全部完成"})
    assert terminal is None
    assert still_blocked["ok"] is False

    executor.call("update_task", {"task_id": task_id, "status": "done", "evidence": "tests/test_completion_gates.py 通过"})
    ok, terminal = executor.call("finish_task", {"summary": "做完了", "final_response": "全部完成"})
    assert ok["ok"] is True
    assert terminal is not None and terminal["kind"] == "finish_task"


def test_finish_task_allowed_when_task_blocked_with_reason(tmp_path: Path) -> None:
    _settings, _service, _run_id, executor = _build(tmp_path)
    created, _ = executor.call("create_tasks", {"tasks": [{"title": "被阻塞的任务"}]})
    task_id = created["tasks"][0]["id"]

    executor.call(
        "update_task",
        {"task_id": task_id, "status": "blocked", "blocked_reason": "上游 API 不可用，已记录在报告里"},
    )

    ok, terminal = executor.call("finish_task", {"summary": "部分完成", "final_response": "说明阻塞原因"})
    assert ok["ok"] is True
    assert terminal is not None


# ------------------------------------------- Layer 2: gate 2 (unverified edits)
def test_finish_task_blocked_until_run_tests_succeeds(tmp_path: Path) -> None:
    _settings, service, run_id, executor = _build(tmp_path)
    workspace = executor.workspace.root
    (workspace / "tests").mkdir(parents=True, exist_ok=True)
    (workspace / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    written, _ = executor.call(
        "write_file",
        {"path": "scripts/helper.py", "content": "def main() -> str:\n    return 'ok'\n"},
    )
    assert written["ok"] is True

    blocked, terminal = executor.call("finish_task", {"summary": "写完了", "final_response": "已完成"})
    assert terminal is None
    assert any("Unverified Code Change Gate" in item for item in blocked["blockers"])

    tests_result, _ = executor.call("run_tests", {})
    assert tests_result["ok"] is True
    assert executor.dirty_code_files == set()

    ok, terminal = executor.call("finish_task", {"summary": "写完并跑通测试", "final_response": "已验证"})
    assert ok["ok"] is True
    assert terminal is not None
    assert any(event["type"] == "completion_gate_blocked" for event in service.db.get_run(run_id)["events"])


def test_unverified_gate_skipped_when_workspace_has_no_tests_dir(tmp_path: Path) -> None:
    _settings, _service, _run_id, executor = _build(tmp_path)
    executor.call("write_file", {"path": "src/scratch.py", "content": "VALUE = 1\n"})
    executor.new_source_modules.discard("src/scratch.py")

    blockers = executor.completion_gate_blockers()

    assert not any("Unverified Code Change Gate" in item for item in blockers)


# ---------------------------------------------- Layer 2: gate 3 (dead code)
def test_finish_task_blocked_by_orphan_module_then_allowed_when_referenced(tmp_path: Path) -> None:
    _settings, _service, _run_id, executor = _build(tmp_path)
    workspace = executor.workspace.root
    (workspace / "tests").mkdir(parents=True, exist_ok=True)
    (workspace / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    # 预先存在的模块（不是本轮的"新建模块"）。
    (workspace / "src").mkdir(parents=True, exist_ok=True)
    (workspace / "src" / "app_main.py").write_text('"""entry"""\n', encoding="utf-8")

    executor.call(
        "write_file",
        {"path": "src/orphan_mod.py", "content": "def helper() -> int:\n    return 1\n"},
    )
    blocked, terminal = executor.call("finish_task", {"summary": "新增模块", "final_response": "完成"})
    assert terminal is None
    assert any("Dead-Code Gate" in item for item in blocked["blockers"])

    executor.call("run_tests", {})
    still_blocked, terminal = executor.call("finish_task", {"summary": "新增模块", "final_response": "完成"})
    assert terminal is None
    assert any("Dead-Code Gate" in item and "orphan_mod.py" in item for item in still_blocked["blockers"])

    executor.call(
        "edit_file",
        {
            "path": "src/app_main.py",
            "old_text": '"""entry"""',
            "new_text": '"""entry"""\nfrom orphan_mod import helper',
        },
    )
    executor.call("run_tests", {})
    ok, terminal = executor.call("finish_task", {"summary": "接线后完成", "final_response": "已完成并验证"})
    assert ok["ok"] is True
    assert terminal is not None


def test_orphan_detection_ignores_init_and_referenced_modules(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "__init__.py").write_text("", encoding="utf-8")
    (workspace / "src" / "used_mod.py").write_text("def work():\n    return 1\n", encoding="utf-8")
    (workspace / "src" / "caller.py").write_text("from used_mod import work\n", encoding="utf-8")
    (workspace / "src" / "lonely_mod.py").write_text("def unused():\n    return 2\n", encoding="utf-8")

    orphans = orphan_new_modules(
        workspace,
        ["src/__init__.py", "src/used_mod.py", "src/lonely_mod.py"],
    )

    assert orphans == ["src/lonely_mod.py"]


def test_completion_gates_can_be_disabled(tmp_path: Path) -> None:
    settings, service, run_id = _service_and_run(tmp_path, completion_gates_enabled=False)
    _CURRENT_RUN_ID["value"] = run_id
    executor = _executor(tmp_path, settings, service)
    service.db.create_tasks(run_id, [{"title": "未完成任务"}])

    blockers = executor.completion_gate_blockers()
    ok, terminal = executor.call("finish_task", {"summary": "x", "final_response": "y"})

    assert blockers == []
    assert ok["ok"] is True and terminal is not None


def test_subagent_edits_are_tracked_by_shared_run_sets(tmp_path: Path) -> None:
    settings, service, _run_id, main_exec = _build(tmp_path)
    workspace = main_exec.workspace.root
    (workspace / "tests").mkdir(parents=True, exist_ok=True)
    (workspace / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    runtime = _StubRuntime(service.db)
    coder = _executor(
        tmp_path,
        settings,
        service,
        runtime=runtime,
        allowed_tools=("write_file", "run_tests"),
    )
    coder.call("write_file", {"path": "scripts/coder_mod.py", "content": "X = 1\n"})

    # 主 Agent 自己没改代码，但 coder 子代理改了源码且没有一次通过的 run_tests → 仍应被拦。
    main = _executor(tmp_path, settings, service, runtime=runtime)
    blockers = main.completion_gate_blockers()
    assert any("Unverified Code Change Gate" in item and "scripts/coder_mod.py" in item for item in blockers)

    coder.call("run_tests", {})
    assert main.completion_gate_blockers() == []


# ------------------------------------------------------ Layer 3: verifier role
def test_verifier_profile_is_registered_read_only_role() -> None:
    profile = BUILTIN_PROFILES["verifier"]
    assert profile.display_name == "独立验收官"
    assert profile.default_write_scope == ()

    allowed = set(profile.tools)
    for tool in ("read_file", "grep_search", "list_files", "glob_files", "run_tests", "list_tasks"):
        assert tool in allowed, f"verifier 缺少只读/验证工具: {tool}"
    for tool in ("write_file", "edit_file", "multi_edit_file", "delete_file", "run_command", "deploy_local"):
        assert tool not in allowed, f"verifier 不应拥有写/执行工具: {tool}"

    prompt = profile.system_prompt
    assert "对抗式验收" in prompt
    assert "PASS/FAIL" in prompt

    registry = SubAgentRegistry()
    assert registry.get("verifier").name == "verifier"
    assert any(item.name == "verifier" for item in registry.list_profiles())

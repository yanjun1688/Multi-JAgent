"""Tool schemas and scoped executor for Main Agent and SubAgents."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from ... import policy
from ...checkpoints import ApprovalManager, CheckpointManager, detect_high_risk
from ...config import Settings
from ...mcp_client import MCPClientManager
from ...storage import ArtifactStore, StorageError, Workspace
from ...task_ledger import (
    dead_code_blocker,
    open_tasks_blockers,
    unverified_change_blocker,
)
from ...tools.deployment import DeploymentManager
from ...tools.testing import TestRunner
from ..harness import AgentHarness
from ..profiles import SUBAGENT_ORCHESTRATION_TOOLS
from .exec_mixin import ExecToolsMixin
from .fs_mixin import FsToolsMixin
from .helpers import (
    _canonical_args_json,
    _clamp_max_chars,
    _compact_args,
    _content_arg,
    _idempotency_key,
    _optional_str,
    _require_str,
)
from .meta_mixin import MetaToolsMixin
from .schemas import (
    _SUMMARY_KEYS,
    SUBAGENT_TOOL_SPECS,
    _tool,
)

EmitFn = Callable[[str, str, dict[str, Any]], None]


class AgentToolExecutor(FsToolsMixin, ExecToolsMixin, MetaToolsMixin):
    """Scoped tool runtime for either the Main Agent or a SubAgent."""

    def __init__(
        self,
        *,
        settings: Settings,
        run_id: str,
        agent_id: str,
        agent_label: str,
        allowed_tools: tuple[str, ...],
        write_scope: tuple[str, ...],
        artifacts: ArtifactStore,
        workspace: Workspace,
        test_runner: TestRunner,
        deployment_manager: DeploymentManager,
        runtime: Any,
        depth: int,
        permission_mode: str = "workspace_write",
        emit: EmitFn | None = None,
        checkpoints: CheckpointManager | None = None,
        approvals: ApprovalManager | None = None,
        live_sink: Callable[[dict[str, Any]], None] | None = None,
        mcp_manager: MCPClientManager | None = None,
    ) -> None:
        self.settings = settings
        self.run_id = run_id
        self.agent_id = agent_id
        self.agent_label = agent_label
        self.permission_mode = permission_mode if permission_mode in {"read_only", "workspace_write", "full_access"} else "workspace_write"
        self.write_scope = () if self.permission_mode == "read_only" else write_scope
        self.artifacts = artifacts
        self.workspace = workspace
        self.test_runner = test_runner
        self.deployment_manager = deployment_manager
        self.runtime = runtime
        self.depth = depth
        self._emit = emit
        self.checkpoints = checkpoints
        self.approvals = approvals
        self.live_sink = live_sink
        self.mcp_manager = mcp_manager
        self.files_changed: list[str] = []
        self.artifacts_written: list[str] = []
        # 防虚报第二层：本轮改过的源码文件（仅当 run_tests 返回 ok=True 才清空）与新建的 src 模块。
        self.dirty_code_files: set[str] = set()
        self.new_source_modules: set[str] = set()
        self._test_version = 0

        read_only_blocked = {"write_file", "edit_file", "multi_edit_file", "delete_file", "run_command", "command_status", "stop_command", "deploy_local"}
        filtered: list[str] = []
        for name in allowed_tools:
            if self.permission_mode == "read_only" and name in read_only_blocked:
                continue
            if name == "run_command" and not settings.allow_shell and self.permission_mode != "full_access":
                continue
            if name in SUBAGENT_ORCHESTRATION_TOOLS and depth >= settings.max_subagent_depth:
                continue
            if name in SUBAGENT_TOOL_SPECS and name not in filtered:
                filtered.append(name)
        self.allowed_tools: tuple[str, ...] = tuple(filtered)

    def schemas(self) -> list[dict[str, Any]]:
        base = [copy.deepcopy(SUBAGENT_TOOL_SPECS[name]) for name in self.allowed_tools]
        if self.mcp_manager is not None:
            base.extend(self.mcp_manager.tool_specs())
        return base

    def allowed(self, name: str) -> bool:
        if name in self.allowed_tools:
            return True
        return bool(self.mcp_manager is not None and self.mcp_manager.has_tool(name))

    def audit_rejected(self, name: str, error: str) -> dict[str, Any]:
        content = {"ok": False, "error": error}
        self._emit_tool(name, {}, content, ok=False)
        return content

    def call(self, name: str, args: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if not self.allowed(name):
            content = {"ok": False, "error": f"当前代理无权调用工具 {name}；允许的工具: {', '.join(self.allowed_tools)}"}
            self._emit_tool(name, {}, content, ok=False)
            return content, None
        if not isinstance(args, dict):
            content = {"ok": False, "error": "工具参数必须是 JSON 对象"}
            self._emit_tool(name, {}, content, ok=False)
            return content, None
        policy_decision = policy.evaluate_tool_call(
            name,
            args,
            workspace_root=self.workspace.root,
            permission_mode=self.permission_mode,
        )
        decision = AgentHarness.evaluate_tool_call(
            name,
            args,
            workspace_root=self.workspace.root,
            permission_mode=self.permission_mode,
        )
        if decision.action == "block" or policy_decision.decision == "deny":
            # 硬拦截：既有 harness_blocked + rule_id 结构保持不变（向后兼容）。
            self._emit_policy(policy.EVENT_TYPE_POLICY_DECISION, policy_decision, tool=name)
            rule_id = decision.rule_id or policy_decision.rule_id
            reason = decision.reason or policy_decision.reason
            content = {
                "ok": False,
                "harness_blocked": True,
                "rule_id": rule_id,
                "error": f"[Agent Harness 安全拦截 {rule_id}] {reason}",
            }
            self._emit_tool(name, args, content, ok=False)
            return content, None
        approval_comment = ""
        if self.approvals is not None:
            risk = detect_high_risk(name, args, self.workspace)
            if risk is not None:
                category, reason, preview = risk
                ask_kwargs = {
                    "agent_id": self.agent_id,
                    "agent_label": self.agent_label,
                    "tool": name,
                    "category": category,
                    "reason": reason,
                    "preview": preview,
                }
                requester = getattr(self.approvals, "request_approval_with_result", None)
                if callable(requester):
                    result = requester(rule_id=policy_decision.rule_id, **ask_kwargs)
                    allowed = bool(getattr(result, "allowed", bool(result)))
                    approval_comment = str(getattr(result, "comment", "") or "")
                else:  # 兼容只实现 request_approval 的桩对象
                    allowed = bool(self.approvals.request_approval(**ask_kwargs))
                # 命中即记账（含被批准 / 被拒绝）
                self._emit_policy(policy.EVENT_TYPE_POLICY_DECISION, policy_decision, tool=name)
                if not allowed:
                    error_text = (
                        f"[策略规则 {policy_decision.rule_id or 'POLICY'}] "
                        f"高危操作未获人工审批或已拒绝：{reason}"
                    )
                    if approval_comment:
                        error_text += f"；人工意见：{approval_comment}"
                    content = {
                        "ok": False,
                        "error": error_text,
                        "rule_id": policy_decision.rule_id,
                        "decision": policy_decision.decision,
                        "approval_comment": approval_comment,
                    }
                    self._emit_tool(name, args, content, ok=False)
                    return content, None
        try:
            content, terminal = self._dispatch(name, args)
            if isinstance(content, dict):
                content = AgentHarness.sanitize_untrusted_output(name, content)
                if approval_comment:
                    # 人工审批意见回灌给 Agent，便于其自我纠正
                    content["approval_comment"] = approval_comment
            ok = bool(content.get("ok", True)) if isinstance(content, dict) else True
            self._emit_tool(name, args, content, ok=ok)
            return content, terminal
        except (StorageError, ValueError, TypeError, ValidationError, KeyError) as exc:
            message = str(exc) if not isinstance(exc, ValidationError) else f"参数校验失败: {exc.errors()}"
            content = {"ok": False, "error": message[:1200]}
            self._emit_tool(name, args, content, ok=False)
            return content, None
        except Exception as exc:  # noqa: BLE001
            content = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:1200]}
            self._emit_tool(name, args, content, ok=False)
            return content, None

    def _emit_tool(self, name: str, args: dict[str, Any], content: dict[str, Any], *, ok: bool) -> None:
        if self._emit is None:
            return
        data: dict[str, Any] = {"tool": name, "ok": ok, "args": _compact_args(args)}
        summary = {k: content[k] for k in _SUMMARY_KEYS if k in content}
        if summary:
            data["result"] = summary
        self._emit("tool_call", f"{self.agent_label} 调用 {name}", data)

    def _emit_policy(self, event_type: str, decision: policy.PolicyDecision, *, tool: str) -> None:
        """把策略判定写进审计事件（``policy_decision``），失败不影响主流程。"""
        data = decision.to_event_data(tool=tool, agent_id=self.agent_id)
        message = f"策略判定 [{decision.decision}] {decision.rule_id}：{decision.reason}"[:400]
        db = getattr(self.runtime, "db", None)
        if db is not None and hasattr(db, "add_event"):
            try:
                db.add_event(self.run_id, event_type, message, data=data)
            except Exception:  # noqa: BLE001 - 审计失败不能影响主流程
                pass
        if self._emit is not None:
            try:
                self._emit(event_type, f"策略判定 {decision.rule_id}", data)
            except Exception:  # noqa: BLE001
                pass

    def _record_file_change(self, path: str) -> None:
        if path not in self.files_changed:
            self.files_changed.append(path)

    def _shared_set(self, attr: str) -> set[str]:
        """Run-scoped set shared across executors (main agent + subagents) via the runtime."""
        shared = getattr(self.runtime, attr, None)
        if isinstance(shared, set):
            return shared
        shared = set()
        try:
            setattr(self.runtime, attr, shared)
        except Exception:  # noqa: BLE001 - runtime may be a frozen / stub object in tests
            return shared
        return shared

    def _note_code_edit(self, path: str, *, created: bool = False) -> None:
        """Track source edits for the Layer-2 ``finish_task`` gate (verified-change gate)."""
        clean = str(path or "").replace("\\", "/")
        if not clean.endswith(".py"):
            return
        if clean.startswith("tests/") or "/tests/" in clean:
            return
        self.dirty_code_files.add(clean)
        self._shared_set("run_dirty_code_files").add(clean)
        if created:
            self.new_source_modules.add(clean)
            self._shared_set("run_new_source_modules").add(clean)

    def completion_gate_blockers(self) -> list[str]:
        """Layer-2 deterministic gates checked right before ``finish_task``."""
        if not bool(getattr(self.settings, "completion_gates_enabled", False)):
            return []
        blockers: list[str] = []
        db = getattr(self.runtime, "db", None)
        if db is not None and hasattr(db, "list_tasks"):
            blockers.extend(open_tasks_blockers(db, self.run_id))
        blockers.extend(
            unverified_change_blocker(
                self.dirty_code_files | self._shared_set("run_dirty_code_files"),
                has_tests_dir=(self.workspace.root / "tests").is_dir(),
                can_run_tests=self.allowed("run_tests"),
            )
        )
        blockers.extend(
            dead_code_blocker(
                self.workspace.root,
                self.new_source_modules | self._shared_set("run_new_source_modules"),
            )
        )
        return blockers

    def _emit_memory_used(
        self,
        memory_id: str,
        *,
        scope: Any = None,
        category: Any = None,
        use_count: int = 0,
        chars: int = 0,
        truncated: bool = False,
    ) -> None:
        """MEM-03：读取记忆时写一条 ``memory_used`` 审计事件（失败不影响主流程）。"""
        memo = f"读取记忆 {memory_id}（第 {use_count} 次使用，共 {chars} 字" + ("，已截断）" if truncated else "）")
        data = {
            "memory_id": memory_id,
            "use_count": use_count,
            "chars": chars,
            "scope": scope,
            "category": category,
            "truncated": truncated,
        }
        if self._emit is None:
            return
        try:
            self._emit("memory_used", memo[:200], data)
        except Exception:  # noqa: BLE001 - 审计失败不能影响读取结果
            pass

    def _emit_completion_gate_blocked(self, blockers: list[str]) -> None:
        db = getattr(self.runtime, "db", None)
        if db is not None and hasattr(db, "add_event"):
            try:
                db.add_event(
                    self.run_id,
                    "completion_gate_blocked",
                    "完成门禁拦截 finish_task：" + blockers[0][:200],
                    data={"agent_id": self.agent_id, "blockers": blockers},
                )
            except Exception:  # noqa: BLE001 - 审计失败不能影响主流程
                pass
        if self._emit is not None:
            try:
                self._emit("completion_gate_blocked", "完成门禁拦截了 finish_task", {"blockers": blockers})
            except Exception:  # noqa: BLE001
                pass

    def _record_artifact(self, name: str) -> None:
        if name not in self.artifacts_written:
            self.artifacts_written.append(name)

    def _idempotency_db(self) -> Any:
        """PLAT-01：返回支持幂等表的 db；桩 runtime 没有 db（或能力缺失）时返回 None。"""
        db = getattr(self.runtime, "db", None)
        if db is None:
            return None
        if not hasattr(db, "get_idempotent_result") or not hasattr(db, "save_idempotent_result"):
            return None
        return db

    @staticmethod
    def _lookup_idempotent(db: Any, key: str) -> dict[str, Any] | None:
        """命中幂等键时返回可直接回放的响应体（带 ``replayed: True``）；未命中返回 None。"""
        if db is None:
            return None
        try:
            cached = db.get_idempotent_result(key)
        except Exception:  # noqa: BLE001 - 查幂等表失败按未命中处理，宁可重跑也不炸主流程
            return None
        if not isinstance(cached, dict):
            return None
        result = cached.get("result")
        if not isinstance(result, dict):
            return None
        return {**result, "replayed": True, "idempotency_key": key}

    def _cache_idempotent_result(
        self,
        db: Any,
        key: str,
        *,
        tool: str,
        args: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        """把首次成功执行的结果写进幂等表（同 key 不覆盖）；写失败不影响已成功的工具结果。"""
        if db is None:
            return
        args_hash = hashlib.sha256(_canonical_args_json(args).encode("utf-8")).hexdigest()
        try:
            json.dumps(result, ensure_ascii=False, default=str)
            db.save_idempotent_result(key, run_id=self.run_id, tool=tool, args_hash=args_hash, result=result)
        except Exception:  # noqa: BLE001 - 幂等缓存失败不能把已成功的副作用报成失败
            pass

    def _read_before_snapshot(self, path: str) -> tuple[bool, str | None, Any]:
        try:
            target_abs, _ = self.workspace._resolve(path)
        except StorageError:
            return False, None, None
        if target_abs.is_file():
            try:
                return True, target_abs.read_text(encoding="utf-8", errors="replace"), target_abs
            except OSError:
                return True, "", target_abs
        return False, None, target_abs


    def _dispatch(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        for handler in (self._dispatch_fs, self._dispatch_exec, self._dispatch_meta):
            out = handler(name, args)
            if out is not None:
                return out
        raise ValueError(f"未知工具: {name}")


__all__ = [
    "SUBAGENT_TOOL_SPECS",
    "AgentToolExecutor",
    "EmitFn",
    "_canonical_args_json",
    "_clamp_max_chars",
    "_compact_args",
    "_content_arg",
    "_idempotency_key",
    "_optional_str",
    "_require_str",
    "_tool",
]

"""SubAgent runtime, parallel execution engine, and Main Agent orchestrator."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ... import tracing
from ...checkpoints import ApprovalManager, CheckpointManager
from ...config import Settings
from ...db import Database
from ...errors import RunCancelled, TokenBudgetExceeded
from ...mcp_client import MCPClientManager
from ...memory import build_memory_index, load_project_rules
from ...providers import LLMProvider, create_provider
from ...skills import SkillEntry, discover_skills, format_skills_index
from ...storage import ArtifactStore, Workspace
from ...tools.deployment import DeploymentManager
from ...tools.git_ops import WorktreeManager, is_git_repo
from ...tools.testing import TestRunner
from ..context_event_log import ContextEventLog
from ..context_mgmt import ContextMeter, ContextPolicy
from ..profiles import (
    SUBAGENT_ORCHESTRATION_TOOLS,
    WORKSPACE_READ_TOOLS,
    WORKSPACE_WRITE_TOOLS,
    SubAgentRegistry,
)
from ..spill_store import SpillStore
from ..telemetry import _estimate_context_buckets
from .bg_context_mixin import BgContextMixin
from .loop_mixin import RunLoopMixin
from .mailbox import AgentMailbox, TaskNotification, format_notifications_message
from .pool_mixin import SubAgentCancelled, SubAgentPoolMixin
from .usage_mixin import UsageBudgetMixin

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[str | None], LLMProvider]

MAIN_AGENT_TOOLS: tuple[str, ...] = (
    *WORKSPACE_READ_TOOLS,
    *WORKSPACE_WRITE_TOOLS,
    "write_artifact",
    "run_tests",
    "deploy_local",
    "run_command",
    "command_status",
    "stop_command",
    "save_memory",
    "search_memory",
    "delete_memory",
    *SUBAGENT_ORCHESTRATION_TOOLS,
    "create_tasks",
    "update_task",
    "list_tasks",
    "finish_task",
)

DOOM_LOOP_SAME_ERROR_LIMIT = 3
DOOM_LOOP_REPEAT_LIMIT = 4
# Background shell commands keep running until stopped; default lifetime cap.
BG_COMMAND_DEFAULT_MAX_SECONDS = 1800


class SubAgentRuntime(BgContextMixin, UsageBudgetMixin, SubAgentPoolMixin, RunLoopMixin):
    """Manages shared run state, parallel subagent threads, background commands and budgets."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        artifacts: ArtifactStore,
        workspace: Workspace,
        test_runner: TestRunner,
        deployment_manager: DeploymentManager,
        run_id: str,
        provider_factory: ProviderFactory,
        emit: Callable[[str, str, str | None, dict[str, Any] | None], None],
        permission_mode: str = "workspace_write",
        live_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.artifacts = artifacts
        self.workspace = workspace
        self.test_runner = test_runner
        self.deployment_manager = deployment_manager
        self.run_id = run_id
        self.provider_factory = provider_factory
        self._emit_raw = emit
        self.permission_mode = permission_mode
        self.live_sink = live_sink

        self.registry = SubAgentRegistry()
        self._lock = threading.RLock()
        self._seq = 0
        self._total_cost_usd = self.db.get_run_cost_usd(self.run_id)
        self._bg_commands: dict[str, dict[str, Any]] = {}
        self._snapshot_dir = (Path(self.settings.runs_dir) / self.run_id / "runtime" / "llm_calls").resolve()
        self._snapshot_dir.mkdir(parents=True, exist_ok=True)
        existing_steps = [int(p.stem) for p in self._snapshot_dir.glob("*.json") if p.stem.isdigit()]
        self._llm_seq = max(existing_steps, default=0)
        self._context_policy = ContextPolicy.from_settings(settings)
        self._context_meter = ContextMeter(self._context_policy)
        self._compaction_dir = (Path(self.settings.runs_dir) / self.run_id / "runtime" / "context_compactions").resolve()
        self._compaction_dir.mkdir(parents=True, exist_ok=True)
        existing_compactions = [
            int(p.name.split("_", 1)[0])
            for p in self._compaction_dir.glob("*.json")
            if p.name.split("_", 1)[0].isdigit()
        ]
        self._compaction_seq = max(existing_compactions, default=0)
        self._context_events_dir = (Path(self.settings.runs_dir) / self.run_id / "runtime" / "context_events").resolve()
        self._context_events_dir.mkdir(parents=True, exist_ok=True)
        self._context_logs: dict[str, ContextEventLog] = {}
        self.spill_store = SpillStore((Path(self.settings.runs_dir) / self.run_id / "runtime" / "spills").resolve())
        self.checkpoints = CheckpointManager(Path(self.settings.runs_dir) / self.run_id / "runtime" / "checkpoints")
        self.approvals = ApprovalManager(
            enabled=bool(self.settings.require_approval),
            emit=self._emit_raw,
            is_cancelled=self._is_run_cancelled,
            workspace_root=self.workspace.root,
        )
        self.mcp_manager = MCPClientManager(self.workspace.root, self.settings.root)
        rules_info = load_project_rules(self.workspace.root)
        self.project_rules = str(rules_info.get("content") or "")
        self.project_rule_sources = list(rules_info.get("sources") or [])
        # 只注入轻量「记忆索引」（id / 分类 / 日期 / 摘要），正文永不进提示词。
        mems = self.db.list_memories(scope=str(self.workspace.root), limit=200, order="index")
        self.memory_index_entries = mems
        self.memory_context = build_memory_index(mems)
        self._emit_memory_injected(mems)
        self._skills: list[SkillEntry] | None = None
        self._skills_catalog: str | None = None
        self._worktree_mgr = (
            WorktreeManager(self.workspace.root, Path(self.settings.runs_dir) / self.run_id / "runtime" / "worktrees")
            if is_git_repo(self.workspace.root)
            else None
        )
        self._futures: dict[str, Future[dict[str, Any]]] = {}
        self._cancel_flags: dict[str, threading.Event] = {}
        self._steering_queue: deque[str] = deque()
        self._mailbox = AgentMailbox()
        self._done_cond = threading.Condition(self._lock)
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, settings.max_concurrent_subagents),
            thread_name_prefix=f"subagent-{run_id[:12]}",
        )

    @property
    def skills(self) -> list[SkillEntry]:
        with self._lock:
            if self._skills is None:
                self._skills = discover_skills(self.workspace.root)
            return self._skills

    @property
    def skills_catalog(self) -> str:
        with self._lock:
            if self._skills_catalog is None:
                self._skills_catalog = format_skills_index(self.skills)
            return self._skills_catalog

    def _emit_memory_injected(self, memories: list[dict[str, Any]]) -> None:
        """写入一次「持久化记忆索引已注入」事件；发射失败绝不影响运行时构造。"""
        if not memories:
            return
        emitter = self._emit_raw
        if emitter is None:
            return
        categories: dict[str, int] = {}
        for item in memories:
            key = str(item.get("category") or "general")
            categories[key] = categories.get(key, 0) + 1
        ids = [str(item.get("id")) for item in memories[:30] if item.get("id")]
        message = (
            f"已注入持久化记忆索引：{len(memories)} 条 / {len(categories)} 类"
            f"（索引 {len(self.memory_context)} 字符；正文不注入提示词）"
        )[:200]
        try:
            emitter(
                "memory_injected",
                message,
                None,
                {
                    "count": len(memories),
                    "index_chars": len(self.memory_context),
                    "categories": categories,
                    "ids": ids,
                },
            )
        except Exception:  # noqa: BLE001 - 事件发射失败不得阻塞运行时构造
            pass

    def _submit_traced(self, fn: Callable[[], dict[str, Any]]) -> Future[dict[str, Any]]:
        """提交到子代理线程池，并在工作线程内继承提交方的 trace 上下文。"""
        parent_trace = tracing.current_trace_id()

        def _wrapped() -> dict[str, Any]:
            if not parent_trace:
                return fn()
            with tracing.trace_context(parent_trace):
                return fn()

        return self._executor.submit(_wrapped)

    def get_context_event_log(self, agent_id: str) -> ContextEventLog:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(agent_id or "agent"))[:80] or "agent"
        with self._lock:
            log = self._context_logs.get(safe)
            if log is None:
                log = ContextEventLog(self._context_events_dir / f"{safe}.jsonl")
                self._context_logs[safe] = log
            return log

    def _post_notification(self, notification: TaskNotification) -> None:
        self._mailbox.post(notification)
        with self._done_cond:
            self._done_cond.notify_all()

    def _notify_future_done(self) -> None:
        with self._done_cond:
            self._done_cond.notify_all()
        self._mailbox.wake()

    def has_steering(self) -> bool:
        with self._lock:
            return bool(self._steering_queue)

    def push_steering(self, message: str) -> None:
        clean = message.strip()
        if not clean:
            return
        with self._lock:
            self._steering_queue.append(clean)
        self._mailbox.wake()

    def drain_steering(self) -> list[str]:
        with self._lock:
            if not self._steering_queue:
                return []
            items = list(self._steering_queue)
            self._steering_queue.clear()
            return items

    def shutdown(self) -> None:
        self.approvals.cancel_all()
        self.mcp_manager.close()
        with self._lock:
            for flag in self._cancel_flags.values():
                flag.set()
            bg_entries = list(self._bg_commands.values())
        for entry in bg_entries:
            proc = entry.get("proc")
            if proc is not None and proc.poll() is None:
                self._kill_bg_entry(entry)
        self._executor.shutdown(wait=True, cancel_futures=False)


from .orchestrator import SubAgentOrchestrator, _format_plan_markdown  # noqa: E402

__all__ = [
    "BG_COMMAND_DEFAULT_MAX_SECONDS",
    "DOOM_LOOP_REPEAT_LIMIT",
    "DOOM_LOOP_SAME_ERROR_LIMIT",
    "MAIN_AGENT_TOOLS",
    "AgentMailbox",
    "EventSink",
    "ProviderFactory",
    "RunCancelled",
    "SubAgentCancelled",
    "SubAgentOrchestrator",
    "SubAgentRuntime",
    "TaskNotification",
    "TokenBudgetExceeded",
    "create_provider",
    "format_notifications_message",
    "_estimate_context_buckets",
    "_format_plan_markdown",
]

"""SubAgent runtime, parallel execution engine, and Main Agent orchestrator."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..checkpoints import ApprovalManager, CheckpointManager
from ..config import Settings
from ..db import Database
from ..errors import RunCancelled, TokenBudgetExceeded
from ..mcp_client import MCPClientManager
from ..memory import format_memory_block, load_project_rules
from ..models import DefineSubAgentArgs, SendSubAgentMessageArgs, SpawnSubAgentArgs, SubAgentReply
from ..providers import ContextWindowExceeded, LLMProvider, create_provider, estimate_call_cost
from ..providers.base import StreamCancelled
from ..skills import SkillEntry, discover_skills, format_skills_index
from ..storage import ArtifactStore, Workspace
from ..tools.deployment import DeploymentManager
from ..tools.git_ops import WorktreeManager, is_git_repo
from ..tools.testing import TestRunner
from .compaction import (
    _assistant_message,
    _serialize_tool_result,
)
from .context_mgmt import (
    ContextMeter,
    ContextPolicy,
    apply_summary,
    build_summary_request,
    prune_tool_results,
    select_overflow_cut,
    select_summary_cut,
)
from .harness import MAX_CONSECUTIVE_HARNESS_BLOCKS
from .profiles import (
    SUBAGENT_ORCHESTRATION_TOOLS,
    WORKSPACE_READ_TOOLS,
    WORKSPACE_WRITE_TOOLS,
    SubAgentProfile,
    SubAgentRegistry,
    build_main_agent_system_prompt,
    build_subagent_system_prompt,
)
from .streaming import _build_user_content, _content_to_text, _slugify, _stream_with_sink
from .telemetry import _estimate_context_buckets, _scale_buckets_to_prompt
from .tools import AgentToolExecutor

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
    "finish_task",
)


class SubAgentCancelled(RunCancelled):
    """Raised inside a single SubAgent when cancelled individually."""


class SubAgentRuntime:
    """Manages SubAgent lifecycle, concurrency, messaging, and shared budgets."""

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
        self._total_cost_usd = 0.0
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
        self.checkpoints = CheckpointManager(Path(self.settings.runs_dir) / self.run_id / "runtime" / "checkpoints")
        self.approvals = ApprovalManager(
            enabled=bool(self.settings.require_approval),
            emit=self._emit_raw,
            is_cancelled=self._is_run_cancelled,
        )
        self.mcp_manager = MCPClientManager(self.workspace.root, self.settings.root)
        rules_info = load_project_rules(self.workspace.root)
        self.project_rules = str(rules_info.get("content") or "")
        self.project_rule_sources = list(rules_info.get("sources") or [])
        mems = self.db.list_memories(scope=str(self.workspace.root), limit=30)
        self.memory_context = format_memory_block(mems)
        self._skills: list[SkillEntry] | None = None
        self._skills_catalog: str | None = None
        self._worktree_mgr = (
            WorktreeManager(self.workspace.root, Path(self.settings.runs_dir) / self.run_id / "runtime" / "worktrees")
            if is_git_repo(self.workspace.root)
            else None
        )
        self._futures: dict[str, Future[dict[str, Any]]] = {}
        self._cancel_flags: dict[str, threading.Event] = {}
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
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
        self._executor.shutdown(wait=True, cancel_futures=False)

    def start_bg_command(
        self,
        *,
        command: str,
        cwd: Path,
        env: dict[str, str],
        agent_id: str,
        agent_label: str,
    ) -> dict[str, Any]:
        task_id = f"cmd-{uuid.uuid4().hex[:8]}"
        proc = subprocess.Popen(
            command,
            cwd=cwd,
            shell=True,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        entry: dict[str, Any] = {
            "task_id": task_id,
            "command": command,
            "cwd": str(cwd),
            "pid": proc.pid,
            "proc": proc,
            "stdout": [],
            "stderr": [],
            "started_at": time.time(),
            "finished_at": None,
            "stopped": False,
        }
        with self._lock:
            self._bg_commands[task_id] = entry

        def _pump(pipe: Any, sink: list[str], stream_name: str) -> None:
            try:
                for line in iter(pipe.readline, ""):
                    sink.append(line)
                    if len(sink) > 500:
                        del sink[: len(sink) - 500]
                    if self.live_sink is not None:
                        self.live_sink(
                            {
                                "type": "shell_delta",
                                "agent_id": agent_id,
                                "agent_label": agent_label,
                                "command": command[:120],
                                "stream": stream_name,
                                "text": line[:1000],
                            }
                        )
            finally:
                try:
                    pipe.close()
                except OSError:
                    pass

        def _waiter() -> None:
            t_o = threading.Thread(target=_pump, args=(proc.stdout, entry["stdout"], "stdout"), daemon=True)
            t_e = threading.Thread(target=_pump, args=(proc.stderr, entry["stderr"], "stderr"), daemon=True)
            t_o.start()
            t_e.start()
            proc.wait()
            t_o.join(timeout=2.0)
            t_e.join(timeout=2.0)
            entry["finished_at"] = time.time()

        threading.Thread(target=_waiter, daemon=True).start()
        return {
            "ok": True,
            "task_id": task_id,
            "pid": proc.pid,
            "status": "running",
            "cwd": str(cwd),
            "message": f"后台命令已启动（task_id={task_id}），可用 command_status 查询输出或 stop_command 终止。",
        }

    def get_bg_command(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._bg_commands.get(task_id)
        if entry is None:
            raise ValueError(f"找不到后台命令任务: {task_id}")
        proc = entry["proc"]
        rc = proc.poll()
        status = "stopped" if entry["stopped"] else ("running" if rc is None else ("completed" if rc == 0 else "failed"))
        return {
            "ok": True if entry["stopped"] else (rc in (None, 0)),
            "task_id": task_id,
            "pid": entry["pid"],
            "status": status,
            "exit_code": rc,
            "cwd": entry["cwd"],
            "elapsed_seconds": round((entry["finished_at"] or time.time()) - entry["started_at"], 2),
            "stdout": "".join(entry["stdout"])[-12_000:],
            "stderr": "".join(entry["stderr"])[-12_000:],
        }

    def stop_bg_command(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._bg_commands.get(task_id)
        if entry is None:
            raise ValueError(f"找不到后台命令任务: {task_id}")
        proc = entry["proc"]
        entry["stopped"] = True
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                proc.kill()
        return self.get_bg_command(task_id)

    def _next_llm_step(self) -> int:
        with self._lock:
            self._llm_seq += 1
            return self._llm_seq

    def _next_turn_index(self, agent_id: str) -> int:
        """Return the 1-based outer-turn index for this agent's next run_loop() invocation.

        A turn is one user/follow-up/resume invocation; each turn can contain many
        model-call steps. We derive the counter from the agent's newest persisted
        snapshot so follow-ups and send_subagent_message work across process restarts.
        """
        snapshots: list[tuple[int, Path]] = []
        for path in self._snapshot_dir.glob("*.json"):
            if path.stem.isdigit():
                snapshots.append((int(path.stem), path))
        for _step, path in sorted(snapshots, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("agent_id") != agent_id:
                continue
            turn_index = int(data.get("turn_index") or 0)
            if turn_index > 0:
                return turn_index + 1
            # Legacy snapshot without turn_index: count resets in its old `turn`
            # sequence (which was actually the step-in-turn counter).
            legacy: list[tuple[int, int]] = []
            for other_step, other in snapshots:
                try:
                    other_data = json.loads(other.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if other_data.get("agent_id") == agent_id and other_step <= _step:
                    legacy.append((other_step, int(other_data.get("turn") or 0)))
            blocks = 1
            previous = 0
            for _s, value in sorted(legacy):
                if value <= previous:
                    blocks += 1
                previous = value
            return blocks + 1
        return 1

    def _write_context_snapshot(
        self,
        *,
        step: int,
        agent_id: str,
        agent_label: str,
        turn: int,
        turn_index: int,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int,
        cache_hit_rate: float,
        duration_ms: int,
        buckets: dict[str, int],
    ) -> None:
        try:
            system_msgs: list[dict[str, Any]] = []
            dialog_msgs: list[dict[str, Any]] = []
            total_bytes = 0
            for idx, msg in enumerate(messages, start=1):
                role = str(msg.get("role") or "user")
                raw_text = _content_to_text(msg.get("content"))
                if not raw_text and msg.get("tool_calls"):
                    raw_text = json.dumps(msg["tool_calls"], ensure_ascii=False)
                raw_bytes = len(raw_text.encode("utf-8", errors="replace"))
                total_bytes += raw_bytes
                digest = hashlib.sha256(f"{role}:{raw_text}".encode("utf-8", errors="replace")).hexdigest()[:12]
                entry = {
                    "index": idx,
                    "role": role,
                    "hash": digest,
                    "size_bytes": raw_bytes,
                    "preview": raw_text[:180].replace("\n", " "),
                    "content": raw_text[:16_000],
                    "truncated": len(raw_text) > 16_000,
                }
                if role == "system":
                    system_msgs.append(entry)
                dialog_msgs.append(entry)

            tool_summaries = []
            for t in tools:
                fn = t.get("function") if isinstance(t, dict) else None
                if isinstance(fn, dict):
                    desc = str(fn.get("description") or "")
                    tool_summaries.append({"name": str(fn.get("name") or ""), "description": desc[:140]})

            system_hash = hashlib.sha256(
                "|".join(m["hash"] for m in system_msgs).encode("utf-8")
            ).hexdigest()[:12]
            tools_hash = hashlib.sha256(
                json.dumps(tools, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()[:12]

            payload = {
                "step": step,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "agent_id": agent_id,
                "agent_label": agent_label,
                "turn": turn,
                "turn_index": turn_index,
                "step_in_turn": turn,
                "model": model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cached_tokens": cached_tokens,
                "cache_hit_rate": cache_hit_rate,
                "duration_ms": duration_ms,
                "max_output_tokens": self.settings.max_output_tokens,
                "context_window_tokens": self._context_policy.context_window,
                "context_threshold_tokens": self._context_policy.threshold_tokens,
                "context_retain_tokens": self._context_policy.retain_tokens,
                "total_bytes": total_bytes,
                "buckets": buckets,
                "system_hash": system_hash,
                "tools_hash": tools_hash,
                "system_messages": system_msgs,
                "messages": dialog_msgs,
                "tools": tool_summaries,
            }
            target = self._snapshot_dir / f"{step}.json"
            tmp = self._snapshot_dir / f".{step}.tmp"
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)
        except Exception:  # noqa: BLE001
            pass

    def _write_compaction_archive(self, payload: dict[str, Any]) -> str:
        with self._lock:
            self._compaction_seq += 1
            seq = self._compaction_seq
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(payload.get("agent_id") or "agent"))[:60]
        target = self._compaction_dir / f"{seq:04d}_{safe}.json"
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
        return str(target)

    def _account_context_usage(
        self,
        *,
        response: Any,
        model_name: str,
        is_subagent: bool,
        agent_id: str,
    ) -> dict[str, Any]:
        """Account auxiliary (compaction summary) usage without creating an llm_call step."""
        usage = response.usage or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        cached_tok = int(usage.get("cached_tokens") or 0)
        if in_tok > 0 or out_tok > 0:
            if is_subagent:
                self.db.add_subagent_tokens(self.run_id, agent_id, in_tok, out_tok)
            else:
                self.db.add_tokens(self.run_id, in_tok, out_tok)
        cost_info = estimate_call_cost(model_name, in_tok, cached_tok, out_tok)
        if cost_info["cost_usd"]:
            with self._lock:
                self._total_cost_usd += float(cost_info["cost_usd"])
        return {
            "prompt_tokens": in_tok,
            "completion_tokens": out_tok,
            "cached_tokens": cached_tok,
            **cost_info,
        }

    def _summarize_context(
        self,
        *,
        agent_id: str,
        agent_label: str,
        messages: list[dict[str, Any]],
        cut: int,
        provider: LLMProvider,
        tools: list[dict[str, Any]],
        before_tokens: int,
        reason: str,
        is_subagent: bool,
    ) -> dict[str, Any]:
        """DSH-style checkpoint: replay the prefix, ask the same model for a summary, replace old span."""
        shadowed = [dict(message) for message in messages[1:cut]]
        before_chars = sum(len(json.dumps(message, ensure_ascii=False)) for message in messages)
        model_name = str(getattr(provider, "model", self.settings.model))
        request = build_summary_request(messages, cut)
        started = time.perf_counter()
        try:
            response = provider.chat(request, tools)
        except (RunCancelled, TokenBudgetExceeded):
            raise
        except Exception as exc:  # noqa: BLE001
            error_text = f"{type(exc).__name__}: {exc}"[:600]
            self._emit_raw(
                "context_compacted",
                f"{agent_label} 上下文摘要失败，保留原上下文：{error_text}",
                agent_id,
                {"phase": "summary_failed", "reason": reason, "error": error_text},
            )
            return {"ok": False, "error": error_text}
        duration_ms = max(1, round((time.perf_counter() - started) * 1000))
        usage = self._account_context_usage(
            response=response,
            model_name=model_name,
            is_subagent=is_subagent,
            agent_id=agent_id,
        )
        summary = str(response.content or "").strip()
        if not summary:
            error_text = "摘要模型未返回文本"
            self._emit_raw(
                "context_compacted",
                f"{agent_label} 上下文摘要失败：{error_text}",
                agent_id,
                {"phase": "summary_failed", "reason": reason, "error": error_text, "usage": usage},
            )
            return {"ok": False, "error": error_text, "usage": usage}

        candidate = apply_summary(messages, cut, summary)
        after_tokens = self._context_meter.measure(agent_id, candidate, tools).tokens
        if after_tokens >= before_tokens:
            error_text = "摘要未缩短上下文（缩减验证未通过），未替换"
            self._emit_raw(
                "context_compacted",
                f"{agent_label} 上下文摘要失败：{error_text}",
                agent_id,
                {"phase": "summary_failed", "reason": reason, "error": error_text, "usage": usage},
            )
            return {"ok": False, "error": error_text, "usage": usage}

        after_chars = sum(len(json.dumps(message, ensure_ascii=False)) for message in candidate)
        policy = self._context_policy
        archive_path = self._write_compaction_archive(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "kind": "summary",
                "reason": reason,
                "agent_id": agent_id,
                "agent_label": agent_label,
                "before_tokens": before_tokens,
                "after_tokens": after_tokens,
                "threshold_tokens": policy.threshold_tokens,
                "retain_tokens": policy.retain_tokens,
                "cut_index": cut,
                "shadowed_messages": shadowed,
                "summary": summary,
                "summary_model": model_name,
                "summary_usage": usage,
                "duration_ms": duration_ms,
                "before_chars": before_chars,
                "after_chars": after_chars,
            }
        )
        messages[:] = candidate
        self._emit_raw(
            "context_compacted",
            f"{agent_label} 上下文摘要压缩：{before_tokens} → {after_tokens} tokens（旧 {cut - 1} 条 → 1 条 checkpoint）",
            agent_id,
            {
                "phase": "summary",
                "reason": reason,
                "before_tokens": before_tokens,
                "after_tokens": after_tokens,
                "threshold_tokens": policy.threshold_tokens,
                "retain_tokens": policy.retain_tokens,
                "replaced_messages": cut - 1,
                "before_chars": before_chars,
                "after_chars": after_chars,
                "archive": archive_path,
                "summary_model": model_name,
                "usage": usage,
                "duration_ms": duration_ms,
            },
        )
        return {"ok": True, "before_tokens": before_tokens, "after_tokens": after_tokens, "archive": archive_path, "usage": usage}

    def _prepare_context_before_call(
        self,
        *,
        agent_id: str,
        agent_label: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        provider: LLMProvider,
        is_subagent: bool,
    ) -> None:
        """DSH-style pre-step: prune huge tool results, then summarize a balanced old span."""
        policy = self._context_policy
        if not policy.enabled:
            return
        measurement = self._context_meter.measure(agent_id, messages, tools)
        if measurement.tokens < measurement.threshold_tokens:
            return
        before_tokens = measurement.tokens
        pruned = prune_tool_results(messages, policy)
        if pruned:
            after_tokens = self._context_meter.measure(agent_id, messages, tools).tokens
            archive_path = self._write_compaction_archive(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "kind": "tool_prune",
                    "reason": "pressure",
                    "agent_id": agent_id,
                    "agent_label": agent_label,
                    "before_tokens": before_tokens,
                    "after_tokens": after_tokens,
                    "threshold_tokens": policy.threshold_tokens,
                    "records": pruned,
                }
            )
            self._emit_raw(
                "context_compacted",
                f"{agent_label} 上下文压缩：已修剪 {len(pruned)} 条超大工具结果（{before_tokens} → {after_tokens} tokens）",
                agent_id,
                {
                    "phase": "tool_prune",
                    "reason": "pressure",
                    "before_tokens": before_tokens,
                    "after_tokens": after_tokens,
                    "threshold_tokens": policy.threshold_tokens,
                    "pruned_count": len(pruned),
                    "archive": archive_path,
                },
            )
            measurement = self._context_meter.measure(agent_id, messages, tools)

        for _ in range(1 + max(0, int(policy.compaction_retries))):
            if measurement.tokens < measurement.threshold_tokens:
                break
            cut = select_summary_cut(messages, policy.retain_tokens)
            if cut is None:
                break
            result = self._summarize_context(
                agent_id=agent_id,
                agent_label=agent_label,
                messages=messages,
                cut=cut,
                provider=provider,
                tools=tools,
                before_tokens=measurement.tokens,
                reason="pressure",
                is_subagent=is_subagent,
            )
            if not result.get("ok"):
                break
            measurement = self._context_meter.measure(agent_id, messages, tools)
        self._check_budget()

    def _recover_context_overflow(
        self,
        *,
        agent_id: str,
        agent_label: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        provider: LLMProvider,
        is_subagent: bool,
        error_text: str,
    ) -> bool:
        """DSH overflow recovery: deterministic prune + one aggressive head reduction."""
        policy = self._context_policy
        if not policy.enabled:
            return False
        before_tokens = self._context_meter.measure(agent_id, messages, tools).tokens
        changed = False
        pruned = prune_tool_results(messages, policy)
        if pruned:
            after_tokens = self._context_meter.measure(agent_id, messages, tools).tokens
            archive_path = self._write_compaction_archive(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "kind": "tool_prune",
                    "reason": "overflow",
                    "agent_id": agent_id,
                    "agent_label": agent_label,
                    "before_tokens": before_tokens,
                    "after_tokens": after_tokens,
                    "threshold_tokens": policy.threshold_tokens,
                    "records": pruned,
                }
            )
            self._emit_raw(
                "context_compacted",
                f"{agent_label} 上下文溢出恢复：已修剪 {len(pruned)} 条超大工具结果（{before_tokens} → {after_tokens} tokens）",
                agent_id,
                {
                    "phase": "tool_prune",
                    "reason": "overflow",
                    "before_tokens": before_tokens,
                    "after_tokens": after_tokens,
                    "threshold_tokens": policy.threshold_tokens,
                    "pruned_count": len(pruned),
                    "archive": archive_path,
                    "error": error_text[:300],
                },
            )
            changed = True
        cut = select_overflow_cut(messages, max(1, policy.threshold_tokens))
        if cut is not None:
            before_tokens = self._context_meter.measure(agent_id, messages, tools).tokens
            result = self._summarize_context(
                agent_id=agent_id,
                agent_label=agent_label,
                messages=messages,
                cut=cut,
                provider=provider,
                tools=tools,
                before_tokens=before_tokens,
                reason="overflow",
                is_subagent=is_subagent,
            )
            changed = bool(result.get("ok")) or changed
        return changed

    def _is_run_cancelled(self) -> bool:
        return self.db.is_cancel_requested(self.run_id)

    def _check_budget(self) -> None:
        cost_limit = float(getattr(self.settings, "max_cost_usd", 0.0) or 0.0)
        if cost_limit > 0:
            with self._lock:
                spent = self._total_cost_usd
            if spent >= cost_limit:
                raise TokenBudgetExceeded(
                    f"运行费用预算已用尽（${spent:.4f} / ${cost_limit:.4f}）；可在 .env 调整 LLM_MAX_COST_USD 后重试。"
                )
        limit = int(self.settings.max_total_tokens or 0)
        if limit <= 0:
            return
        if self.db.get_token_totals(self.run_id)["total_tokens"] >= limit:
            raise TokenBudgetExceeded(
                f"运行 Token 预算已用尽（{limit} tokens）；可在 .env 调整 LLM_MAX_TOTAL_TOKENS 后重试。"
            )

    def _make_emitter(self, agent_id: str) -> Callable[[str, str, dict[str, Any]], None]:
        def emit(event_type: str, message: str, data: dict[str, Any]) -> None:
            self._emit_raw(event_type, message, agent_id, data)

        return emit

    def read_artifact_text(self, name: str, *, preferred_stage_id: str | None = None) -> str | None:
        if preferred_stage_id:
            text = self.artifacts.read_latest(self.run_id, preferred_stage_id, name)
            if text is not None:
                return text
        run = self.db.get_run(self.run_id, include_events=False)
        if run:
            for art in reversed(run.get("artifacts", [])):
                if art.get("name") == name:
                    text = self.artifacts.read_latest(self.run_id, art["stage_id"], name)
                    if text is not None:
                        return text
        return None

    def define_subagent(self, args: DefineSubAgentArgs) -> SubAgentProfile:
        profile = self.registry.register_custom(args)
        self._emit_raw(
            "subagent_defined",
            f"动态注册子代理类型 `{profile.name}`：{profile.description}",
            "main-agent",
            {"name": profile.name, "tools": list(profile.tools), "write_scope": list(profile.default_write_scope)},
        )
        return profile

    def list_subagents(self) -> list[dict[str, Any]]:
        return self.db.list_subagents(self.run_id)

    def get_subagent(self, subagent_id: str) -> dict[str, Any] | None:
        return self.db.get_subagent(subagent_id)

    def cancel_subagent(self, subagent_id: str) -> dict[str, Any]:
        with self._lock:
            flag = self._cancel_flags.get(subagent_id)
            if flag is not None:
                flag.set()
            future = self._futures.get(subagent_id)
        record = self.db.get_subagent(subagent_id, include_messages=True)
        if record is None:
            raise ValueError(f"找不到子代理: {subagent_id}")
        if (future is None or future.done()) and record["status"] in {"queued", "running", "waiting"}:
            self.db.finish_subagent(
                subagent_id,
                status="cancelled",
                summary="子代理已被取消",
                reply="该子代理在完成前被取消。",
                files_changed=record.get("files_changed", []),
                artifacts=record.get("artifacts", []),
                turns=record.get("turns", 0),
                messages=record.get("messages", []),
                error="用户或主 Agent 请求取消",
            )
        self._emit_raw(
            "subagent_cancelled",
            f"已请求取消子代理 {record['role']}（{subagent_id}）",
            subagent_id,
            {"subagent_id": subagent_id},
        )
        return {"ok": True, "subagent_id": subagent_id, "status": "cancelled"}

    def spawn(
        self,
        args: SpawnSubAgentArgs,
        *,
        parent_id: str,
        parent_label: str,
        depth: int,
    ) -> dict[str, Any]:
        if depth > self.settings.max_subagent_depth:
            raise ValueError(f"超出最大子代理嵌套深度（{self.settings.max_subagent_depth}）")
        profile = self.registry.get(args.agent_type)
        with self._lock:
            if self._seq >= self.settings.max_subagents_per_run:
                raise ValueError(f"已达到单次运行最大子代理数量上限（{self.settings.max_subagents_per_run}）")
            self._seq += 1
            subagent_id = f"sa-{self._seq:02d}-{_slugify(args.agent_type)}-{uuid.uuid4().hex[:4]}"
            cancel_event = threading.Event()
            self._cancel_flags[subagent_id] = cancel_event

        write_scope = () if self.permission_mode == "read_only" else (
            tuple(args.write_scope) if args.write_scope is not None else profile.default_write_scope
        )
        self.db.create_subagent(
            subagent_id=subagent_id,
            run_id=self.run_id,
            parent_id=parent_id,
            agent_type=profile.name,
            role=args.role,
            task=args.task,
            write_scope=list(write_scope),
            depth=depth,
        )
        self.db.add_subagent_message(
            self.run_id,
            subagent_id,
            direction="to_subagent",
            sender=parent_id,
            recipient=subagent_id,
            content=args.task,
        )
        self._emit_raw(
            "subagent_spawned",
            f"{parent_label} 派发子代理「{args.role}」({profile.name} · {subagent_id})",
            subagent_id,
            {
                "subagent_id": subagent_id,
                "parent_id": parent_id,
                "agent_type": profile.name,
                "role": args.role,
                "depth": depth,
                "write_scope": list(write_scope),
                "background": args.background,
            },
        )

        allow_nested = profile.allow_nested_subagents and depth < self.settings.max_subagent_depth
        allowed_tools = list(profile.tools)
        if allow_nested:
            for tool_name in ("spawn_subagent", "send_subagent_message", "wait_subagents", "list_subagents", "get_subagent_result"):
                if tool_name not in allowed_tools:
                    allowed_tools.append(tool_name)

        system_prompt = build_subagent_system_prompt(
            profile,
            role=args.role,
            write_scope=write_scope,
            depth=depth,
            max_depth=self.settings.max_subagent_depth,
            allow_nested=allow_nested,
            permission_mode=self.permission_mode,
            workspace_root=str(self.workspace.root),
            project_rules=self.project_rules,
            skills_catalog=self.skills_catalog,
        )
        user_prompt = self._build_subagent_initial_prompt(args, write_scope)
        initial_messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        max_turns = args.max_turns or profile.max_turns or self.settings.subagent_max_turns

        effective_model = args.model
        if not effective_model:
            if profile.name == "architect" and self.settings.planner_model:
                effective_model = self.settings.planner_model
            elif profile.name in {"explorer", "analyst", "reviewer"} and self.settings.fast_model:
                effective_model = self.settings.fast_model

        def runner() -> dict[str, Any]:
            wt_path: Path | None = None
            target_ws: Workspace | None = None
            if args.use_worktree and self._worktree_mgr is not None and write_scope:
                try:
                    wt_path = self._worktree_mgr.create(subagent_id)
                    target_ws = Workspace(wt_path, allow_outside=self.workspace.allow_outside)
                except Exception:  # noqa: BLE001
                    wt_path = None
                    target_ws = None
            try:
                reply = self._execute_subagent(
                    subagent_id=subagent_id,
                    profile=profile,
                    role=args.role,
                    depth=depth,
                    allowed_tools=tuple(allowed_tools),
                    write_scope=write_scope,
                    messages=initial_messages,
                    max_turns=max_turns,
                    model_override=effective_model,
                    cancel_event=cancel_event,
                    initial_turns=0,
                    initial_files=[],
                    initial_artifacts=[],
                    workspace_override=target_ws,
                )
                if wt_path is not None and self._worktree_mgr is not None:
                    merge_res = self._worktree_mgr.merge_back(subagent_id, wt_path)
                    self._emit_raw(
                        "worktree_merged",
                        f"子代理「{args.role}」Worktree 变更合并：{'成功' if merge_res.get('ok') else '冲突'}",
                        subagent_id,
                        merge_res,
                    )
                return reply
            finally:
                if wt_path is not None and self._worktree_mgr is not None:
                    self._worktree_mgr.remove(wt_path)

        if args.background:
            future = self._executor.submit(runner)
            with self._lock:
                self._futures[subagent_id] = future
            return {
                "ok": True,
                "subagent_id": subagent_id,
                "role": args.role,
                "agent_type": profile.name,
                "status": "queued",
                "background": True,
                "message": "子代理已在后台启动，请稍后使用 wait_subagents 获取回复。",
            }
        return runner()

    def send_message(
        self,
        args: SendSubAgentMessageArgs,
        *,
        sender_id: str,
        sender_label: str,
    ) -> dict[str, Any]:
        record = self.db.get_subagent(args.subagent_id, include_messages=True)
        if record is None:
            raise ValueError(f"找不到子代理: {args.subagent_id}")
        with self._lock:
            existing_future = self._futures.get(args.subagent_id)
            if existing_future is not None and not existing_future.done():
                raise ValueError(f"子代理 {args.subagent_id} 仍在运行中，请先 wait_subagents 再发送后续消息")
            cancel_event = self._cancel_flags.setdefault(args.subagent_id, threading.Event())
            cancel_event.clear()

        profile = self.registry.get(record["agent_type"])
        depth = int(record["depth"])
        allow_nested = profile.allow_nested_subagents and depth < self.settings.max_subagent_depth
        allowed_tools = list(profile.tools)
        if allow_nested:
            for tool_name in ("spawn_subagent", "send_subagent_message", "wait_subagents", "list_subagents", "get_subagent_result"):
                if tool_name not in allowed_tools:
                    allowed_tools.append(tool_name)

        self.db.add_subagent_message(
            self.run_id,
            args.subagent_id,
            direction="to_subagent",
            sender=sender_id,
            recipient=args.subagent_id,
            content=args.message,
        )
        self._emit_raw(
            "subagent_message_sent",
            f"{sender_label} 向 {record['role']}（{args.subagent_id}）发送后续消息",
            args.subagent_id,
            {"subagent_id": args.subagent_id, "preview": args.message[:200]},
        )

        messages: list[dict[str, Any]] = list(record.get("messages") or [])
        if not messages:
            messages = [
                {
                    "role": "system",
                    "content": build_subagent_system_prompt(
                        profile,
                        role=record["role"],
                        write_scope=tuple(record.get("write_scope") or ()),
                        depth=depth,
                        max_depth=self.settings.max_subagent_depth,
                        allow_nested=allow_nested,
                        permission_mode=self.permission_mode,
                        workspace_root=str(self.workspace.root),
                        project_rules=self.project_rules,
                        skills_catalog=self.skills_catalog,
                    ),
                }
            ]
        messages.append(
            {
                "role": "user",
                "content": f"【来自 {sender_label} 的后续指令】\n{args.message}\n\n请继续处理并在完成后调用 `reply_to_parent` 回复。",
            }
        )

        write_scope = tuple(record.get("write_scope") or ())
        max_turns = profile.max_turns or self.settings.subagent_max_turns

        def runner() -> dict[str, Any]:
            return self._execute_subagent(
                subagent_id=args.subagent_id,
                profile=profile,
                role=record["role"],
                depth=depth,
                allowed_tools=tuple(allowed_tools),
                write_scope=write_scope,
                messages=messages,
                max_turns=max_turns,
                model_override=None,
                cancel_event=cancel_event,
                initial_turns=int(record.get("turns") or 0),
                initial_files=list(record.get("files_changed") or []),
                initial_artifacts=list(record.get("artifacts") or []),
            )

        if args.background:
            future = self._executor.submit(runner)
            with self._lock:
                self._futures[args.subagent_id] = future
            return {
                "ok": True,
                "subagent_id": args.subagent_id,
                "status": "running",
                "background": True,
            }
        return runner()

    def resume_interrupted_subagents(self) -> list[str]:
        resumed: list[str] = []
        for sa in self.db.list_subagents(self.run_id):
            if sa.get("status") != "interrupted":
                continue
            sid = str(sa["id"])
            try:
                self.send_message(
                    SendSubAgentMessageArgs(
                        subagent_id=sid,
                        message="【系统自动恢复】服务重启后请从中断点继续完成未竟任务，完成后调用 `reply_to_parent` 汇报。",
                        background=True,
                    ),
                    sender_id="main-agent",
                    sender_label="系统恢复",
                )
                self._emit_raw(
                    "subagent_resumed",
                    f"已自动恢复中断子代理「{sa.get('role')}」({sid})",
                    sid,
                    {"subagent_id": sid},
                )
                resumed.append(sid)
            except Exception:  # noqa: BLE001
                continue
        return resumed

    def wait(self, *, subagent_ids: list[str] | None = None, timeout_seconds: float | None = None) -> dict[str, Any]:
        with self._lock:
            if subagent_ids:
                targets = {sid: self._futures[sid] for sid in subagent_ids if sid in self._futures}
            else:
                targets = {sid: fut for sid, fut in self._futures.items() if not fut.done()}

        deadline = time.monotonic() + float(timeout_seconds) if timeout_seconds else None
        results: dict[str, Any] = {}
        pending = dict(targets)
        while pending:
            if self._is_run_cancelled():
                raise RunCancelled("用户已请求取消运行")
            done_ids: list[str] = []
            for sid, fut in pending.items():
                if fut.done():
                    done_ids.append(sid)
                    results[sid] = fut.result()
            for sid in done_ids:
                pending.pop(sid)
            if not pending:
                break
            if deadline is not None and time.monotonic() >= deadline:
                for sid in pending:
                    results[sid] = {"ok": False, "subagent_id": sid, "status": "running", "timeout": True}
                break
            time.sleep(0.05)

        if subagent_ids:
            for sid in subagent_ids:
                if sid not in results:
                    row = self.db.get_subagent(sid)
                    results[sid] = row if row is not None else {"ok": False, "error": f"未知子代理: {sid}"}
        return {"ok": True, "results": results, "completed": len(results)}

    def has_pending_background(self) -> bool:
        with self._lock:
            return any(not fut.done() for fut in self._futures.values())

    def _build_subagent_initial_prompt(self, args: SpawnSubAgentArgs, write_scope: tuple[str, ...]) -> str:
        lines = [
            f"【子代理角色】{args.role}",
            f"【任务目标】\n{args.task}",
        ]
        if args.context_files:
            lines.append("【建议优先检查的文件/产物】" + "、".join(f"`{f}`" for f in args.context_files))
        entries = self.workspace.list_entries(limit=40)
        if entries:
            shown = ", ".join(
                item["path"] if item["type"] == "dir" else f"{item['path']}({item['size']}B)"
                for item in entries
            )
            lines.append(f"【工作区顶层概览（depth=1；深层内容请按需调用 list_files / glob_files / grep_search）】\n{shown}")
        else:
            lines.append("【工作区顶层概览】当前为空目录。")
        run_snap = self.db.get_run(self.run_id, include_events=False)
        arts = [art["name"] for art in (run_snap or {}).get("artifacts", [])]
        if arts:
            lines.append("【已有文档产物（可用 read_artifact 读取）】" + "、".join(f"`{a}`" for a in arts))
        else:
            lines.append("【已有文档产物】暂无（请勿调用 read_artifact）。")
        scope_label = "只读" if not write_scope else ", ".join(write_scope)
        lines.append(f"【你的 write_scope】{scope_label}")
        lines.append("完成后请调用 `reply_to_parent` 向主 Agent 返回完整、可验证的结果。")
        return "\n\n".join(lines)

    def _execute_subagent(
        self,
        *,
        subagent_id: str,
        profile: SubAgentProfile,
        role: str,
        depth: int,
        allowed_tools: tuple[str, ...],
        write_scope: tuple[str, ...],
        messages: list[dict[str, Any]],
        max_turns: int,
        model_override: str | None,
        cancel_event: threading.Event,
        initial_turns: int,
        initial_files: list[str],
        initial_artifacts: list[str],
        workspace_override: Workspace | None = None,
    ) -> dict[str, Any]:
        self.db.start_subagent(subagent_id)
        executor = AgentToolExecutor(
            settings=self.settings,
            run_id=self.run_id,
            agent_id=subagent_id,
            agent_label=role,
            allowed_tools=allowed_tools,
            write_scope=write_scope,
            artifacts=self.artifacts,
            workspace=(workspace_override or self.workspace),
            test_runner=self.test_runner,
            deployment_manager=self.deployment_manager,
            runtime=self,
            depth=depth,
            permission_mode=self.permission_mode,
            emit=self._make_emitter(subagent_id),
            checkpoints=self.checkpoints,
            approvals=self.approvals,
            live_sink=self.live_sink,
            mcp_manager=self.mcp_manager,
        )
        executor.files_changed = list(initial_files)
        executor.artifacts_written = list(initial_artifacts)
        provider: LLMProvider | None = None
        turns_used = initial_turns
        try:
            provider = self.provider_factory(model_override)
            provider.begin_agent(subagent_id, profile.name, role)
            terminal, turns_delta = self.run_loop(
                agent_id=subagent_id,
                agent_label=role,
                messages=messages,
                executor=executor,
                provider=provider,
                max_turns=max_turns,
                is_subagent=True,
                cancel_event=cancel_event,
            )
            turns_used += turns_delta
            status = str(terminal.get("status") or "completed")
            if status not in {"completed", "failed", "cancelled"}:
                status = "failed"
            summary = str(terminal.get("summary") or f"{role} 完成")
            reply_text = str(terminal.get("reply") or summary)
            files_changed = list(dict.fromkeys([*executor.files_changed, *(terminal.get("files_changed") or [])]))
            artifacts = list(dict.fromkeys([*executor.artifacts_written, *(terminal.get("artifacts") or [])]))
            persisted = self.db.finish_subagent(
                subagent_id,
                status=status,
                summary=summary,
                reply=reply_text,
                files_changed=files_changed,
                artifacts=artifacts,
                turns=turns_used,
                messages=messages,
            )
            self.db.add_subagent_message(
                self.run_id,
                subagent_id,
                direction="to_parent",
                sender=subagent_id,
                recipient="main-agent",
                content=reply_text,
            )
            self._emit_raw(
                "subagent_replied" if status == "completed" else "subagent_failed",
                f"子代理「{role}」({subagent_id}) 回复：{summary[:160]}",
                subagent_id,
                {
                    "subagent_id": subagent_id,
                    "role": role,
                    "status": status,
                    "files_changed": files_changed,
                    "artifacts": artifacts,
                    "turns": turns_used,
                },
            )
            return SubAgentReply(
                subagent_id=subagent_id,
                role=role,
                agent_type=profile.name,
                status=persisted["status"],
                summary=summary,
                reply=reply_text,
                files_changed=files_changed,
                artifacts=artifacts,
                turns=turns_used,
                input_tokens=persisted["input_tokens"],
                output_tokens=persisted["output_tokens"],
            ).model_dump()
        except SubAgentCancelled:
            self.db.finish_subagent(
                subagent_id,
                status="cancelled",
                summary="子代理已取消",
                reply="子代理在执行过程中被取消。",
                files_changed=executor.files_changed,
                artifacts=executor.artifacts_written,
                turns=turns_used,
                messages=messages,
                error="已取消",
            )
            self._emit_raw("subagent_cancelled", f"子代理「{role}」已取消", subagent_id, {"subagent_id": subagent_id})
            return SubAgentReply(
                subagent_id=subagent_id,
                role=role,
                agent_type=profile.name,
                status="cancelled",
                summary="子代理已取消",
                reply="子代理在执行过程中被取消。",
                files_changed=executor.files_changed,
                artifacts=executor.artifacts_written,
                turns=turns_used,
                error="已取消",
            ).model_dump()
        except (RunCancelled, TokenBudgetExceeded):
            raise
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            self.db.finish_subagent(
                subagent_id,
                status="failed",
                summary=f"执行异常：{err[:300]}",
                reply=f"子代理执行失败：{err}",
                files_changed=executor.files_changed,
                artifacts=executor.artifacts_written,
                turns=turns_used,
                messages=messages,
                error=err,
            )
            self._emit_raw("subagent_failed", f"子代理「{role}」失败：{err[:160]}", subagent_id, {"error": err})
            return SubAgentReply(
                subagent_id=subagent_id,
                role=role,
                agent_type=profile.name,
                status="failed",
                summary=f"执行异常：{err[:300]}",
                reply=f"子代理执行失败：{err}",
                files_changed=executor.files_changed,
                artifacts=executor.artifacts_written,
                turns=turns_used,
                error=err,
            ).model_dump()
        finally:
            if provider is not None:
                try:
                    provider.close()
                except Exception:  # noqa: BLE001
                    pass

    def run_loop(
        self,
        *,
        agent_id: str,
        agent_label: str,
        messages: list[dict[str, Any]],
        executor: AgentToolExecutor,
        provider: LLMProvider,
        max_turns: int,
        is_subagent: bool,
        cancel_event: threading.Event | None = None,
    ) -> tuple[dict[str, Any], int]:
        tools = executor.schemas()
        nudged_pending = False
        nudged_final_step = False
        recent_signatures: list[str] = []
        consecutive_failed_turns = 0
        consecutive_harness_blocks = 0
        tool_fail_streaks: dict[str, int] = {}
        nudged_streak_tools: set[str] = set()
        turn_index = self._next_turn_index(agent_id)
        steps_done = 0

        for _step_index in range(max_turns):
            if self._is_run_cancelled():
                raise RunCancelled("用户已请求取消运行")
            if cancel_event is not None and cancel_event.is_set():
                raise SubAgentCancelled("子代理已取消")
            self._check_budget()

            if _step_index == max_turns - 1 and max_turns >= 3 and not nudged_final_step:
                nudged_final_step = True
                end_tool = "reply_to_parent" if is_subagent else "finish_task"
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            "【步数提醒】这是本轮（turn）的最后一步（step）工具调用预算，"
                            f"请立即调用 `{end_tool}` 汇总当前已完成的成果并结束。"
                        ),
                    }
                )

            # DSH-style context management: token-metered pressure → tool-result
            # pruning → summary checkpoint for the oldest balanced span.
            self._prepare_context_before_call(
                agent_id=agent_id,
                agent_label=agent_label,
                messages=messages,
                tools=tools,
                provider=provider,
                is_subagent=is_subagent,
            )
            t0 = time.perf_counter()

            def _is_cancelled_now() -> bool:
                return self._is_run_cancelled() or (cancel_event is not None and cancel_event.is_set())

            def _call_provider() -> Any:
                if self.live_sink is not None:
                    try:
                        return _stream_with_sink(
                            provider,
                            messages,
                            tools,
                            self.live_sink,
                            agent_id,
                            agent_label,
                            is_cancelled=_is_cancelled_now,
                        )
                    except StreamCancelled as exc:
                        if self._is_run_cancelled():
                            raise RunCancelled("用户已请求取消运行") from exc
                        raise SubAgentCancelled("子代理已取消") from exc
                return provider.chat(messages, tools)

            overflow_retries = max(0, int(self._context_policy.overflow_retries))
            for _attempt in range(overflow_retries + 1):
                try:
                    response = _call_provider()
                    break
                except ContextWindowExceeded as exc:
                    if _attempt >= overflow_retries:
                        raise
                    changed = self._recover_context_overflow(
                        agent_id=agent_id,
                        agent_label=agent_label,
                        messages=messages,
                        tools=tools,
                        provider=provider,
                        is_subagent=is_subagent,
                        error_text=str(exc),
                    )
                    if not changed:
                        raise
            duration_ms = max(1, round((time.perf_counter() - t0) * 1000))
            steps_done += 1
            if self._is_run_cancelled():
                raise RunCancelled("用户已请求取消运行")
            if cancel_event is not None and cancel_event.is_set():
                raise SubAgentCancelled("子代理已取消")

            usage = response.usage or {}
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
            cached_tok = int(usage.get("cached_tokens") or 0)
            miss_tok = int(usage.get("cache_miss_tokens") or max(0, in_tok - cached_tok))
            # Measure buckets after overflow recovery: the surface sent may have
            # been compacted between the first attempt and this successful call.
            raw_buckets = _estimate_context_buckets(messages, tools)
            buckets = _scale_buckets_to_prompt(raw_buckets, in_tok)
            model_name = getattr(provider, "model", self.settings.model)
            self._context_meter.record_usage(agent_id, in_tok, messages, tools)
            cost_info = estimate_call_cost(model_name, in_tok, cached_tok, out_tok)
            with self._lock:
                self._total_cost_usd += cost_info["cost_usd"]
            if in_tok > 0 or out_tok > 0:
                if is_subagent:
                    self.db.add_subagent_tokens(self.run_id, agent_id, in_tok, out_tok)
                else:
                    self.db.add_tokens(self.run_id, in_tok, out_tok)
            hit_rate = round(cached_tok / in_tok, 4) if in_tok > 0 else 0.0
            tps = round(out_tok / (duration_ms / 1000.0), 1) if out_tok > 0 else 0.0
            step_seq = self._next_llm_step()
            self._write_context_snapshot(
                step=step_seq,
                agent_id=agent_id,
                agent_label=agent_label,
                turn=steps_done,
                turn_index=turn_index,
                model=model_name,
                messages=messages,
                tools=tools,
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                cached_tokens=cached_tok,
                cache_hit_rate=hit_rate,
                duration_ms=duration_ms,
                buckets=buckets,
            )
            self._emit_raw(
                "llm_call",
                f"{agent_label} 第 {turn_index} 轮 · 第 {steps_done} 步模型调用（命中率 {hit_rate * 100:.1f}%）",
                agent_id,
                {
                    "step": step_seq,
                    "prompt_tokens": in_tok,
                    "completion_tokens": out_tok,
                    "total_tokens": int(usage.get("total_tokens") or (in_tok + out_tok)),
                    "cached_tokens": cached_tok,
                    "cache_miss_tokens": miss_tok,
                    "cache_hit_rate": hit_rate,
                    "duration_ms": duration_ms,
                    "throughput_tps": tps,
                    "buckets": buckets,
                    "context_window_tokens": self._context_policy.context_window,
                    "context_threshold_tokens": self._context_policy.threshold_tokens,
                    "context_retain_tokens": self._context_policy.retain_tokens,
                    "cost_usd": cost_info["cost_usd"],
                    "cost_cny": cost_info["cost_cny"],
                    "cached_savings_usd": cost_info["cached_savings_usd"],
                    "is_subagent": is_subagent,
                    "turn": steps_done,
                    "turn_index": turn_index,
                    "step_in_turn": steps_done,
                    "agent_label": agent_label,
                },
            )
            self._check_budget()

            if not response.tool_calls:
                plain = (response.content or "").strip()
                messages.append({"role": "assistant", "content": plain[:8000]})
                if not is_subagent and self.has_pending_background() and not nudged_pending:
                    nudged_pending = True
                    messages.append(
                        {
                            "role": "user",
                            "content": "仍有后台子代理尚未完成，请先调用 `wait_subagents` 获取结果，再调用 `finish_task` 回复用户。",
                        }
                    )
                    continue
                if is_subagent:
                    return {
                        "kind": "reply_to_parent",
                        "status": "completed" if plain else "failed",
                        "summary": (plain.splitlines()[0][:200] if plain else "子代理未返回内容"),
                        "reply": plain or "子代理未返回有效内容。",
                        "files_changed": list(executor.files_changed),
                        "artifacts": list(executor.artifacts_written),
                    }, steps_done
                return {
                    "kind": "finish_task",
                    "summary": (plain.splitlines()[0][:200] if plain else "任务已完成"),
                    "final_response": plain or "任务已完成。",
                    "deliverables": list(dict.fromkeys([*executor.files_changed, *executor.artifacts_written])),
                }, steps_done

            messages.append(_assistant_message(response))

                    # Execute multiple spawn/send tool calls concurrently when emitted in one step.
            parallel_indices = [
                idx
                for idx, call in enumerate(response.tool_calls)
                if not call.parse_error and call.name in {"spawn_subagent", "send_subagent_message"}
            ]
            precomputed: dict[int, tuple[dict[str, Any], dict[str, Any] | None]] = {}
            if len(parallel_indices) >= 2:
                with ThreadPoolExecutor(
                    max_workers=min(len(parallel_indices), max(1, self.settings.max_concurrent_subagents))
                ) as batch_pool:
                    future_map = {
                        idx: batch_pool.submit(
                            executor.call,
                            response.tool_calls[idx].name,
                            response.tool_calls[idx].arguments,
                        )
                        for idx in parallel_indices
                    }
                    for idx, fut in future_map.items():
                        precomputed[idx] = fut.result()

            terminal_result: dict[str, Any] | None = None
            turn_total_calls = len(response.tool_calls)
            turn_failed_calls = 0
            last_errors: list[str] = []
            for idx, call in enumerate(response.tool_calls):
                if self._is_run_cancelled():
                    raise RunCancelled("用户已请求取消运行")
                if cancel_event is not None and cancel_event.is_set():
                    raise SubAgentCancelled("子代理已取消")

                if call.parse_error:
                    err = call.parse_error
                    if response.finish_reason == "length":
                        err += "；模型输出触及 max_tokens 上限被截断，请缩短内容或拆分调用"
                    content = executor.audit_rejected(call.name, err)
                    terminal = None
                elif idx in precomputed:
                    content, terminal = precomputed[idx]
                else:
                    content, terminal = executor.call(call.name, call.arguments)

                call_ok = bool(content.get("ok", True)) if isinstance(content, dict) else True
                if isinstance(content, dict) and content.get("harness_blocked"):
                    consecutive_harness_blocks += 1
                else:
                    consecutive_harness_blocks = 0
                if call_ok:
                    tool_fail_streaks[call.name] = 0
                    nudged_streak_tools.discard(call.name)
                else:
                    turn_failed_calls += 1
                    tool_fail_streaks[call.name] = tool_fail_streaks.get(call.name, 0) + 1
                    err_snippet = str(content.get("error") or content.get("stderr") or "调用失败")[:200]
                    last_errors.append(f"{call.name}: {err_snippet}")

                if terminal is not None and terminal_result is None:
                    terminal_result = terminal
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": _serialize_tool_result(content),
                    }
                )
                if consecutive_harness_blocks >= MAX_CONSECUTIVE_HARNESS_BLOCKS:
                    msg = f"{agent_label} 连续 {consecutive_harness_blocks} 次触发 Agent Harness 安全拦截，已自动熔断。"
                    self._emit_raw("circuit_breaker", msg, agent_id, {"reason": "harness_block_limit"})
                    if is_subagent:
                        return {
                            "kind": "reply_to_parent",
                            "status": "failed",
                            "summary": msg,
                            "reply": msg,
                            "files_changed": list(executor.files_changed),
                            "artifacts": list(executor.artifacts_written),
                        }, steps_done
                    return {
                        "kind": "finish_task",
                        "summary": msg,
                        "final_response": msg,
                        "deliverables": list(dict.fromkeys([*executor.files_changed, *executor.artifacts_written])),
                    }, steps_done

            if is_subagent:
                self.db.update_subagent_progress(
                    agent_id,
                    turns=steps_done,
                    files_changed=executor.files_changed,
                    artifacts=executor.artifacts_written,
                    messages=messages,
                )
            else:
                self.db.save_run_messages(self.run_id, messages)

            if terminal_result is not None:
                if not is_subagent and terminal_result.get("kind") == "finish_task" and self.has_pending_background():
                    self.wait(subagent_ids=None, timeout_seconds=120.0)
                return terminal_result, steps_done

            if turn_total_calls > 0 and turn_failed_calls == turn_total_calls:
                consecutive_failed_turns += 1
            else:
                consecutive_failed_turns = 0

            if consecutive_failed_turns >= 6:
                err_summary = "；".join(last_errors[-3:]) or "连续工具调用失败"
                self._emit_raw(
                    "circuit_breaker",
                    f"{agent_label} 连续 {consecutive_failed_turns} 步工具调用全部失败，已触发熔断保护",
                    agent_id,
                    {"consecutive_failed_turns": consecutive_failed_turns, "last_errors": last_errors[-3:]},
                )
                if is_subagent:
                    return {
                        "kind": "reply_to_parent",
                        "status": "failed",
                            "summary": f"连续 {consecutive_failed_turns} 步工具失败触发熔断：{err_summary[:180]}",
                            "reply": f"因连续 {consecutive_failed_turns} 步工具调用全部失败，已自动熔断停止重试。最近错误：{err_summary}",
                        "files_changed": list(executor.files_changed),
                        "artifacts": list(executor.artifacts_written),
                    }, steps_done
                return {
                    "kind": "finish_task",
                            "summary": f"连续 {consecutive_failed_turns} 步工具失败触发熔断",
                    "final_response": (
                                f"任务在连续 {consecutive_failed_turns} 步工具调用全部失败后已自动触发熔断保护，避免无效空转。\n\n"
                        f"**当前工作区**：`{self.workspace.root}`（权限：`{self.permission_mode}`）\n"
                        f"**最近错误**：{err_summary}\n\n"
                        "请检查目标工作区路径、权限模式或命令语法后重试。"
                    ),
                    "deliverables": list(dict.fromkeys([*executor.files_changed, *executor.artifacts_written])),
                }, steps_done

            failing_streak_tool = next(
                (t for t, cnt in tool_fail_streaks.items() if cnt >= 3 and t not in nudged_streak_tools),
                None,
            )
            if consecutive_failed_turns == 3 or failing_streak_tool is not None:
                if failing_streak_tool is not None:
                    nudged_streak_tools.add(failing_streak_tool)
                os_hint = (
                    "当前为 Windows (cmd.exe)，请改用 built-in 文件工具或 Windows 兼容命令（dir/python/pytest），严禁 ls/head/grep/2>/dev/null/;"
                    if os.name == "nt"
                    else "请改用 built-in 文件工具或检查命令语法"
                )
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            f"【失败熔断预警】工具调用已连续失败（最近错误：{'; '.join(last_errors[-2:])}）。"
                            f"当前工作区根目录为 `{self.workspace.root}`，权限模式为 `{self.permission_mode}`。{os_hint}。"
                            "请立即调整策略，若确认环境或权限阻塞，请直接汇报阻塞原因而非继续盲目重试。"
                        ),
                    }
                )

            # Repeated-call loop detection: nudge if the exact same tool+args repeats 3 times.
            if len(response.tool_calls) == 1:
                only_call = response.tool_calls[0]
                sig = f"{only_call.name}:{json.dumps(only_call.arguments, sort_keys=True, ensure_ascii=False)}"
                recent_signatures.append(sig)
                if len(recent_signatures) > 3:
                    recent_signatures.pop(0)
                if len(recent_signatures) == 3 and len(set(recent_signatures)) == 1:
                    recent_signatures.clear()
                    messages.append(
                        {
                            "role": "system",
                            "content": "检测到连续 3 次完全相同的工具调用，请换一种方式推进、检查错误信息，或直接向父代理/用户汇报阻塞原因。",
                        }
                    )
            else:
                recent_signatures.clear()

        if is_subagent:
            return {
                "kind": "reply_to_parent",
                "status": "completed",
                "summary": f"达到本轮最大步数（{max_turns}），返回当前进展",
                "reply": f"子代理达到本轮最大步数（{max_turns}）。已修改文件: {executor.files_changed}；已写入产物: {executor.artifacts_written}。",
                "files_changed": list(executor.files_changed),
                "artifacts": list(executor.artifacts_written),
            }, steps_done
        return {
            "kind": "finish_task",
            "summary": f"主 Agent 达到本轮最大步数（{max_turns}）",
            "final_response": f"主 Agent 达到本轮最大步数（{max_turns}）。已完成部分工作，请查看子代理记录与工作区文件。",
            "deliverables": list(dict.fromkeys([*executor.files_changed, *executor.artifacts_written])),
        }, steps_done


class SubAgentOrchestrator:
    """Top-level orchestrator for dynamic Main Agent + SubAgent runs."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        artifacts: ArtifactStore,
        *,
        test_runner: TestRunner | None = None,
        deployment_manager: DeploymentManager | None = None,
        event_sink: EventSink | None = None,
        live_sink: Callable[[dict[str, Any]], None] | None = None,
        provider_factory: ProviderFactory | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.artifacts = artifacts
        self.test_runner = test_runner or TestRunner(artifacts, settings.runs_dir)
        self.deployment_manager = deployment_manager or DeploymentManager(settings, artifacts)
        self.event_sink = event_sink
        self.live_sink = live_sink
        self.provider_factory = provider_factory or (
            lambda model_override=None: create_provider(settings, model_override=model_override)
        )
        self.active_runtime: SubAgentRuntime | None = None

    def _emit(
        self,
        run_id: str,
        event_type: str,
        message: str,
        agent_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        try:
            event = self.db.add_event(run_id, event_type, message, stage_id=agent_id, agent=agent_id, data=data)
        except Exception:  # noqa: BLE001
            return
        if self.event_sink is not None:
            try:
                self.event_sink(event)
            except Exception:  # noqa: BLE001
                pass

    def run(
        self,
        run_id: str,
        *,
        resume: bool = False,
        resume_note: str = "",
        followup_message: str = "",
        image_attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        run = self.db.get_run(run_id)
        if run is None:
            raise RuntimeError(f"运行不存在: {run_id}")
        if run["status"] == "completed" and not followup_message.strip():
            return run

        # The visible transcript is append-only. On the first write for a legacy
        # run, copy over what the old reconstruction could see; never rebuild it
        # from the compacted prompt window again.
        if not self.db.has_conversation_turns(run_id):
            self.db.seed_conversation_turns(run_id, list(run.get("conversation") or []))

        self.db.mark_run_running(run_id)
        self.db.set_run_current_agent(run_id, "main-agent")
        if followup_message.strip():
            self._emit(
                run_id,
                "run_followup_started",
                f"主 Agent 收到追问，继续处理：{followup_message.strip()[:160]}",
                "main-agent",
                {"followup": followup_message.strip()[:300]},
            )
        else:
            self._emit(
                run_id,
                "main_agent_started",
                f"主 Agent 启动（{run['provider']} · {run['model']}）：{run['title']}",
                "main-agent",
                {"resume": resume, "provider": run["provider"], "model": run["model"]},
            )

        permission_mode = str(run.get("permission_mode") or "workspace_write")
        workspace_dir = Path(run["workspace_path"]) if run.get("workspace_path") else (Path(self.settings.runs_dir) / run_id / "workspace")
        workspace = Workspace(workspace_dir, allow_outside=(permission_mode == "full_access"))
        runtime = SubAgentRuntime(
            settings=self.settings,
            db=self.db,
            artifacts=self.artifacts,
            workspace=workspace,
            test_runner=self.test_runner,
            deployment_manager=self.deployment_manager,
            run_id=run_id,
            provider_factory=self.provider_factory,
            emit=lambda et, msg, aid, data: self._emit(run_id, et, msg, aid, data),
            permission_mode=permission_mode,
            live_sink=self.live_sink,
        )
        self.active_runtime = runtime
        provider: LLMProvider | None = None
        try:
            executor = AgentToolExecutor(
                settings=self.settings,
                run_id=run_id,
                agent_id="main-agent",
                agent_label="主 Agent",
                allowed_tools=MAIN_AGENT_TOOLS,
                write_scope=("*",),
                artifacts=self.artifacts,
                workspace=workspace,
                test_runner=self.test_runner,
                deployment_manager=self.deployment_manager,
                runtime=runtime,
                depth=0,
                permission_mode=permission_mode,
                emit=lambda et, msg, data: self._emit(run_id, et, msg, "main-agent", data),
                checkpoints=runtime.checkpoints,
                approvals=runtime.approvals,
                live_sink=self.live_sink,
                mcp_manager=runtime.mcp_manager,
            )
            system_prompt = build_main_agent_system_prompt(
                runtime.registry,
                self.settings,
                permission_mode=permission_mode,
                workspace_root=str(workspace.root),
                project_rules=runtime.project_rules,
                memory_context=runtime.memory_context,
                skills_catalog=runtime.skills_catalog,
            )
            prior_messages = self.db.get_run_messages(run_id) if (followup_message.strip() or resume) else []
            resumed_subs = runtime.resume_interrupted_subagents() if resume else []
            if prior_messages and followup_message.strip():
                messages = list(prior_messages)
                fup_text = (
                    f"【用户后续追问 / 新指令】\n{followup_message.strip()}\n\n"
                    "你可以继续调用 `send_subagent_message` 让已有子代理修改，或调用 `spawn_subagent` 派发新子代理，"
                    "完成后调用 `finish_task` 给出更新后的最终回复。"
                )
                messages.append(
                    {
                        "role": "user",
                        "content": _build_user_content(fup_text, image_attachments, run["provider"]),
                    }
                )
            elif prior_messages and resume:
                messages = list(prior_messages)
                note_part = f"\n补充说明：{resume_note.strip()}" if resume_note.strip() else ""
                sub_part = f"\n已自动在后台恢复中断的子代理：{', '.join(resumed_subs)}，请用 `wait_subagents` 等待其完成。" if resumed_subs else ""
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "【运行恢复指令】之前的执行在中断前已保存上述上下文。请从断点继续推进未完成的任务，"
                            "完成后调用 `finish_task`。" + sub_part + note_part
                        ),
                    }
                )
            else:
                user_prompt = self._build_main_user_prompt(run, workspace, resume=resume, resume_note=resume_note)
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": _build_user_content(user_prompt, image_attachments, run["provider"])},
                ]
            provider = self.provider_factory(self.settings.planner_model or None)
            provider.begin_agent("main-agent", "main", "主 Agent")
            terminal, _turns = runtime.run_loop(
                agent_id="main-agent",
                agent_label="主 Agent",
                messages=messages,
                executor=executor,
                provider=provider,
                max_turns=self.settings.main_agent_max_turns,
                is_subagent=False,
            )
            self.db.save_run_messages(run_id, messages)
            final_response = str(terminal.get("final_response") or terminal.get("summary") or "任务已完成")
            self.db.append_conversation_turn(
                run_id,
                role="assistant",
                kind="reply",
                content=final_response,
            )
            self.db.set_run_final_response(run_id, final_response)
            self.db.set_run_current_agent(run_id, None)
            self.db.finish_run(run_id, "completed")
            final = self.db.get_run(run_id) or run
            self._emit(
                run_id,
                "run_completed",
                f"主 Agent 已完成任务（共调度 {len(final.get('subagents', []))} 个子代理）。",
                "main-agent",
                {"subagents": len(final.get("subagents", [])), "artifacts": len(final.get("artifacts", []))},
            )
            return final
        except RunCancelled:
            try:
                self.deployment_manager.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            self.db.finish_run(run_id, "cancelled", error="用户已取消运行")
            self._emit(run_id, "run_cancelled", "运行已取消：用户请求停止", "main-agent")
            return self.db.get_run(run_id) or run
        except TokenBudgetExceeded as exc:
            try:
                self.deployment_manager.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            self.db.finish_run(run_id, "failed", error=str(exc)[:2000])
            self._emit(run_id, "run_failed", f"运行失败：{exc}", "main-agent", {"reason": "token_budget"})
            return self.db.get_run(run_id) or run
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            self.db.finish_run(run_id, "failed", error=err[:2000])
            self._emit(run_id, "run_failed", f"主 Agent 执行异常：{err}", "main-agent", {"error": err})
            return self.db.get_run(run_id) or run
        finally:
            runtime.shutdown()
            self.active_runtime = None
            if provider is not None:
                try:
                    provider.close()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _build_main_user_prompt(
        run: dict[str, Any],
        workspace: Workspace,
        *,
        resume: bool,
        resume_note: str,
    ) -> str:
        brief = run.get("brief") or {}
        lines = [
            f"【用户任务标题】{run.get('title') or brief.get('title', '')}",
            "【任务目标与需求】",
            json.dumps(brief, ensure_ascii=False, indent=2),
        ]
        entries = workspace.list_entries(limit=40)
        if entries:
            shown = ", ".join(
                item["path"] if item["type"] == "dir" else f"{item['path']}({item['size']}B)"
                for item in entries
            )
            lines.append(f"【工作区顶层概览（depth=1；深层内容请按需调用 list_files / glob_files / grep_search）】\n{shown}")
        if resume:
            existing_subs = run.get("subagents") or []
            if existing_subs:
                lines.append("【已有子代理记录（恢复运行）】")
                for sa in existing_subs:
                    lines.append(f"- {sa['id']} ({sa['role']}, {sa['status']}): {sa.get('summary', '')}")
            if resume_note.strip():
                lines.append(f"【操作者恢复补充说明】\n{resume_note.strip()}")
        lines.append(
            "【开始执行】先判断任务类型：如果只是知识问答、解释、介绍或建议，直接作答后调用 `finish_task`，"
            "不要派生子代理，也不要为了使用工具而创建文件。只有确实需要交付文件、修改仓库、运行测试/部署或明确要求保存内容时，"
            "才按需派发子代理并把成果写入工作区。"
        )
        return "\n\n".join(lines)

"""Background shell command lifecycle and DSH-style context/compaction preparation."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...errors import RunCancelled, TokenBudgetExceeded
from ...providers import LLMProvider, estimate_call_cost
from ...sandbox import BoundedTextRing, docker_kill_command, kill_process_tree, wrap_sandbox_command
from ...task_ledger import apply_task_reminder
from ...tools.exec_core import allowlist_from_env, allowlist_violation
from ..context_mgmt import (
    apply_summary,
    build_summary_request,
    checkpoint_content,
    prune_tool_results,
    select_overflow_cut,
    select_summary_cut,
)
from ..streaming import _content_to_text
from .mailbox import TaskNotification

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[str | None], LLMProvider]

BG_COMMAND_DEFAULT_MAX_SECONDS = 1800


class BgContextMixin:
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
        blocked_executable = allowlist_violation(command, allowlist_from_env(), shell=True)
        if blocked_executable is not None:
            return {
                "ok": False,
                "task_id": task_id,
                "status": "blocked",
                "error": f"可执行文件不在白名单（MULTIJ_SHELL_ALLOWLIST）: {blocked_executable}",
            }
        max_lifetime_seconds = (
            int(getattr(self.settings, "bg_command_max_seconds", 0) or 0) or BG_COMMAND_DEFAULT_MAX_SECONDS
        )
        sandbox_mode = str(getattr(self.settings, "sandbox_mode", "process") or "process")
        container_name = f"multij-bg-{task_id}" if sandbox_mode == "docker" else None
        wrapped_cmd, use_shell = wrap_sandbox_command(
            command,
            cwd,
            sandbox_mode=sandbox_mode,
            docker_image=getattr(self.settings, "docker_image", "python:3.11-slim"),
            container_name=container_name,
        )
        spawn_kwargs: dict[str, Any] = {}
        if os.name == "nt":
            spawn_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
        else:
            spawn_kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            wrapped_cmd,
            cwd=cwd,
            shell=use_shell,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **spawn_kwargs,
        )
        out_ring = BoundedTextRing(32_000)
        err_ring = BoundedTextRing(32_000)
        entry: dict[str, Any] = {
            "task_id": task_id,
            "command": command,
            "cwd": str(cwd),
            "pid": proc.pid,
            "proc": proc,
            "stdout": out_ring,
            "stderr": err_ring,
            "started_at": time.time(),
            "finished_at": None,
            "stopped": False,
            "container_name": container_name,
        }
        with self._lock:
            self._bg_commands[task_id] = entry

        def _pump(pipe: Any, ring: BoundedTextRing, stream_name: str) -> None:
            try:
                for line in iter(pipe.readline, ""):
                    ring.append(line)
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
            t_o = threading.Thread(target=_pump, args=(proc.stdout, out_ring, "stdout"), daemon=True)
            t_e = threading.Thread(target=_pump, args=(proc.stderr, err_ring, "stderr"), daemon=True)
            t_o.start()
            t_e.start()
            try:
                proc.wait(timeout=max_lifetime_seconds)
            except subprocess.TimeoutExpired:
                entry["stopped"] = True
                self._kill_bg_entry(entry)
            t_o.join(timeout=2.0)
            t_e.join(timeout=2.0)
            entry["finished_at"] = time.time()
            rc = proc.poll()
            status = "stopped" if entry["stopped"] else ("completed" if rc == 0 else "failed")
            self._post_notification(
                TaskNotification(
                    notification_id=f"notif-{uuid.uuid4().hex[:8]}",
                    kind="bg_command_exited",
                    source_id=task_id,
                    role=agent_label,
                    status=status,
                    summary=f"后台命令 `{command[:80]}` 已结束（exit_code={rc}）",
                    payload={
                        "task_id": task_id,
                        "exit_code": rc,
                        "stdout_tail": entry["stdout"].tail(2000),
                        "stderr_tail": entry["stderr"].tail(2000),
                    },
                )
            )

        threading.Thread(target=_waiter, daemon=True).start()
        return {
            "ok": True,
            "task_id": task_id,
            "pid": proc.pid,
            "status": "running",
            "cwd": str(cwd),
            "message": f"后台命令已启动（task_id={task_id}），可用 command_status 查询输出或 stop_command 终止。",
        }

    def _kill_bg_entry(self, entry: dict[str, Any]) -> None:
        """Terminate a background command: process tree first, then its Docker container (if any)."""
        proc = entry.get("proc")
        if proc is not None:
            kill_process_tree(proc)
        container = str(entry.get("container_name") or "").strip()
        if container:
            try:
                subprocess.run(
                    docker_kill_command(container),
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
            except Exception:  # noqa: BLE001
                pass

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
            "stdout": entry["stdout"].tail(12_000),
            "stderr": entry["stderr"].tail(12_000),
        }

    def stop_bg_command(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._bg_commands.get(task_id)
        if entry is None:
            raise ValueError(f"找不到后台命令任务: {task_id}")
        proc = entry["proc"]
        entry["stopped"] = True
        if proc.poll() is None:
            self._kill_bg_entry(entry)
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
        duration_ms: int = 0,
    ) -> dict[str, Any]:
        """Account auxiliary (compaction summary) usage without creating an llm_call step."""
        usage = response.usage or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        cached_tok = int(usage.get("cached_tokens") or 0)
        miss_tok = int(usage.get("cache_miss_tokens") or max(0, in_tok - cached_tok))
        cost_info = estimate_call_cost(model_name, in_tok, cached_tok, out_tok)
        if in_tok > 0 or out_tok > 0:
            self._add_run_tokens(
                is_subagent=is_subagent,
                agent_id=agent_id,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=float(cost_info.get("cost_usd") or 0.0),
            )
        if cost_info["cost_usd"]:
            with self._lock:
                self._total_cost_usd += float(cost_info["cost_usd"])
        # Compaction summaries are real provider calls: record them in the usage ledger too.
        self._record_llm_call(
            agent_id=agent_id,
            is_subagent=False,
            kind="compaction_summary",
            step=0,
            turn=0,
            turn_index=0,
            model_name=str(model_name or self.settings.model),
            usage=self._usage_payload(
                usage,
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                cached_tokens=cached_tok,
                cache_miss_tokens=miss_tok,
            ),
            cost_info=cost_info,
            duration_ms=int(duration_ms or 0),
            usage_source=("provider" if in_tok > 0 else "missing"),
        )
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
        event_log = self.get_context_event_log(agent_id)
        event_log.sync_messages(messages)
        compaction_id = f"cmp-{uuid.uuid4().hex[:8]}"
        event_log.append(
            "compaction/start",
            {
                "compaction_id": compaction_id,
                "reason": reason,
                "before_tokens": before_tokens,
                "cut_index": cut,
                "mode": "in_history",
            },
        )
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
            event_log.append(
                "compaction/end",
                {
                    "compaction_id": compaction_id,
                    "ok": False,
                    "before_tokens": before_tokens,
                    "error": error_text,
                },
            )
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
            duration_ms=duration_ms,
        )
        summary = str(response.content or "").strip()
        if not summary:
            error_text = "摘要模型未返回文本"
            event_log.append(
                "compaction/end",
                {
                    "compaction_id": compaction_id,
                    "ok": False,
                    "before_tokens": before_tokens,
                    "error": error_text,
                },
            )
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
            event_log.append(
                "compaction/end",
                {
                    "compaction_id": compaction_id,
                    "ok": False,
                    "before_tokens": before_tokens,
                    "error": error_text,
                },
            )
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
        checkpoint_msg = {"role": "user", "content": checkpoint_content(summary)}
        event_log.append(
            "compaction/summary",
            {
                "compaction_id": compaction_id,
                "reason": reason,
                "cut_index": cut,
                "summary": summary,
                "summary_model": model_name,
                "usage": usage,
            },
            surface_op={"op": "replace", "span": [1, cut], "messages": [checkpoint_msg]},
        )
        event_log.append(
            "compaction/end",
            {
                "compaction_id": compaction_id,
                "ok": True,
                "before_tokens": before_tokens,
                "after_tokens": after_tokens,
            },
        )
        messages[:] = event_log.replay_surface()
        try:
            # 防虚报第一层：压缩后用结构化任务账本重新注入未完成任务，避免长任务遗忘待办。
            apply_task_reminder(self.db, self.run_id, messages)
            event_log.sync_messages(messages)
        except Exception:  # noqa: BLE001 - 提醒失败绝不能影响压缩主流程
            pass
        self._context_meter.invalidate(agent_id)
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
        event_log = self.get_context_event_log(agent_id)
        event_log.sync_messages(messages)
        before_tokens = measurement.tokens
        pruned = prune_tool_results(messages, policy)
        if pruned:
            cmp_id = f"cmp-prune-{uuid.uuid4().hex[:6]}"
            event_log.append("compaction/start", {"compaction_id": cmp_id, "reason": "tool_prune", "before_tokens": before_tokens})
            for rec in pruned:
                idx = int(rec["index"])
                event_log.append(
                    "compaction/summary",
                    {"compaction_id": cmp_id, "reason": "tool_prune", "index": idx},
                    surface_op={"op": "replace_at", "index": idx, "message": dict(messages[idx])},
                )
            self._context_meter.invalidate(agent_id)
            after_tokens = self._context_meter.measure(agent_id, messages, tools).tokens
            event_log.append("compaction/end", {"compaction_id": cmp_id, "ok": True, "before_tokens": before_tokens, "after_tokens": after_tokens})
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
        event_log = self.get_context_event_log(agent_id)
        event_log.sync_messages(messages)
        changed = False
        pruned = prune_tool_results(messages, policy)
        if pruned:
            cmp_id = f"cmp-prune-{uuid.uuid4().hex[:6]}"
            event_log.append("compaction/start", {"compaction_id": cmp_id, "reason": "overflow_tool_prune", "before_tokens": before_tokens})
            for rec in pruned:
                idx = int(rec["index"])
                event_log.append(
                    "compaction/summary",
                    {"compaction_id": cmp_id, "reason": "overflow_tool_prune", "index": idx},
                    surface_op={"op": "replace_at", "index": idx, "message": dict(messages[idx])},
                )
            self._context_meter.invalidate(agent_id)
            after_tokens = self._context_meter.measure(agent_id, messages, tools).tokens
            event_log.append("compaction/end", {"compaction_id": cmp_id, "ok": True, "before_tokens": before_tokens, "after_tokens": after_tokens})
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

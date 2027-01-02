"""Core agent turn loop, streaming/retry, doom-loop detection, and tool dispatch."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ... import tracing
from ...errors import RunCancelled
from ...providers import ContextWindowExceeded, LLMProvider, estimate_call_cost
from ...providers.base import StreamCancelled
from ..compaction import _assistant_message
from ..harness import MAX_CONSECUTIVE_HARNESS_BLOCKS
from ..profiles import (
    WORKSPACE_READ_TOOLS,
)
from ..streaming import _stream_with_sink
from ..telemetry import _estimate_context_buckets, _scale_buckets_to_prompt
from ..tools import AgentToolExecutor
from .mailbox import format_notifications_message
from .pool_mixin import SubAgentCancelled

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[str | None], LLMProvider]

DOOM_LOOP_SAME_ERROR_LIMIT = 3
DOOM_LOOP_REPEAT_LIMIT = 4
_POLLING_TOOLS = frozenset({"wait_subagents", "command_status"})


class RunLoopMixin:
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
        nudged_final_step = False
        recent_signatures: list[str] = []
        consecutive_failed_turns = 0
        consecutive_harness_blocks = 0
        tool_fail_streaks: dict[str, int] = {}
        nudged_streak_tools: set[str] = set()
        same_error_sig: str | None = None
        same_error_streak = 0
        last_turn_sig: str | None = None
        repeat_turn_streak = 0
        turn_index = self._next_turn_index(agent_id)
        steps_done = 0
        event_log = self.get_context_event_log(agent_id)
        event_log.sync_messages(messages)

        for _step_index in range(max_turns):
            if self._is_run_cancelled():
                raise RunCancelled("用户已请求取消运行")
            if cancel_event is not None and cancel_event.is_set():
                raise SubAgentCancelled("子代理已取消")
            self._check_budget()

            if not is_subagent:
                steers = self.drain_steering()
                if steers:
                    steer_body = "\n".join(f"- {s}" for s in steers)
                    messages.append(
                        {
                            "role": "user",
                            "content": f"【用户实时纠偏指令（最高优先级，请立即按此调整后续行动）】\n{steer_body}",
                        }
                    )
                    self._emit_raw(
                        "steering_applied",
                        f"已将用户实时纠偏指令注入主 Agent 上下文（{len(steers)} 条）",
                        agent_id,
                        {"count": len(steers), "preview": steers[-1][:200]},
                    )

                notes = self._mailbox.drain()
                if notes:
                    messages.append({"role": "user", "content": format_notifications_message(notes)})
                    self._emit_raw(
                        "task_notification_delivered",
                        f"已向主 Agent 推送 {len(notes)} 条后台任务完成通知",
                        agent_id,
                        {
                            "count": len(notes),
                            "sources": [n.source_id for n in notes],
                            "kinds": [n.kind for n in notes],
                        },
                    )

            if is_subagent and max_turns >= 4 and _step_index == max_turns - 3:
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            "【软收口提醒】还剩最后 3 步预算：请立即停止开启新文件/新模块改动，"
                            "优先运行定向验证并调用 `reply_to_parent` 如实汇报已完成项与未完成项。"
                        ),
                    }
                )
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

            # DSH-style context management: sync append-only log -> token-metered pressure ->
            # tool-result pruning -> In-History summary checkpoint for the oldest balanced span.
            event_log.sync_messages(messages)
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
            # 真实命中模型：fallback 生效时 provider.last_model 是备用模型；
            # 成本估算 / 上下文快照 / 用量账本 / llm_call 事件统一使用同一个模型名。
            actual_model = (
                getattr(provider, "last_model", None) or getattr(provider, "model", None) or self.settings.model
            )
            used_fallback = bool(getattr(provider, "last_used_fallback", False))
            self._context_meter.record_usage(agent_id, in_tok, messages, tools)
            cost_info = estimate_call_cost(actual_model, in_tok, cached_tok, out_tok)
            with self._lock:
                self._total_cost_usd += cost_info["cost_usd"]
            if in_tok > 0 or out_tok > 0:
                self._add_run_tokens(
                    is_subagent=is_subagent,
                    agent_id=agent_id,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_tokens=cached_tok,
                    cost_usd=float(cost_info.get("cost_usd") or 0.0),
                )
            hit_rate = round(cached_tok / in_tok, 4) if in_tok > 0 else 0.0
            tps = round(out_tok / (duration_ms / 1000.0), 1) if out_tok > 0 else 0.0
            step_seq = self._next_llm_step()
            self._write_context_snapshot(
                step=step_seq,
                agent_id=agent_id,
                agent_label=agent_label,
                turn=steps_done,
                turn_index=turn_index,
                model=str(actual_model),
                messages=messages,
                tools=tools,
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                cached_tokens=cached_tok,
                cache_hit_rate=hit_rate,
                duration_ms=duration_ms,
                buckets=buckets,
            )
            # Persist this model call into the usage ledger so budget accounting
            # survives resume/followup and per-agent cost is auditable.
            self._record_llm_call(
                agent_id=agent_id,
                is_subagent=is_subagent,
                kind="turn",
                step=step_seq,
                turn=steps_done,
                turn_index=turn_index,
                model_name=str(actual_model or self.settings.model),
                usage=self._usage_payload(
                    usage,
                    prompt_tokens=in_tok,
                    completion_tokens=out_tok,
                    cached_tokens=cached_tok,
                    cache_miss_tokens=miss_tok,
                ),
                cost_info=cost_info,
                duration_ms=duration_ms,
                usage_source=("provider" if in_tok > 0 else "missing"),
            )
            self._emit_raw(
                "llm_call",
                f"{agent_label} 第 {turn_index} 轮 · 第 {steps_done} 步模型调用（命中率 {hit_rate * 100:.1f}%）",
                agent_id,
                {
                    "step": step_seq,
                    "model": actual_model,
                    "used_fallback": used_fallback,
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
                if not is_subagent and self.has_pending_background():
                    pending_ids = self.pending_background_ids()
                    self._emit_raw(
                        "agent_turn_yielded",
                        f"主 Agent 让出轮次并休眠，等待 {len(pending_ids)} 个后台子代理完成事件",
                        agent_id,
                        {"pending_subagents": pending_ids, "reason": "awaiting_background_tasks"},
                    )
                    while True:
                        if self._is_run_cancelled():
                            raise RunCancelled("用户已请求取消运行")
                        notes = self._mailbox.wait_any(
                            timeout=0.25,
                            predicate=lambda: (
                                self._is_run_cancelled()
                                or self.has_steering()
                                or not self.has_pending_background()
                            ),
                        )
                        if self._is_run_cancelled():
                            raise RunCancelled("用户已请求取消运行")
                        if notes:
                            messages.append({"role": "user", "content": format_notifications_message(notes)})
                            self._emit_raw(
                                "task_notification_delivered",
                                f"唤醒主 Agent 并注入 {len(notes)} 条后台任务通知",
                                agent_id,
                                {
                                    "count": len(notes),
                                    "sources": [n.source_id for n in notes],
                                    "kinds": [n.kind for n in notes],
                                },
                            )
                            break
                        if self.has_steering():
                            break
                        if not self.has_pending_background():
                            trailing = self._mailbox.drain()
                            if trailing:
                                messages.append({"role": "user", "content": format_notifications_message(trailing)})
                                self._emit_raw(
                                    "task_notification_delivered",
                                    f"唤醒主 Agent 并注入 {len(trailing)} 条后台任务通知",
                                    agent_id,
                                    {
                                        "count": len(trailing),
                                        "sources": [n.source_id for n in trailing],
                                        "kinds": [n.kind for n in trailing],
                                    },
                                )
                            break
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

            # Execute multiple spawn/send OR read-only tool calls concurrently when emitted in one step.
            parallel_tools = {"spawn_subagent", "send_subagent_message", *WORKSPACE_READ_TOOLS}
            parallel_indices = [
                idx
                for idx, call in enumerate(response.tool_calls)
                if not call.parse_error and call.name in parallel_tools
            ]
            precomputed: dict[int, tuple[dict[str, Any], dict[str, Any] | None]] = {}
            if len(parallel_indices) >= 2:
                # 线程池不继承 contextvars：在提交侧捕获父 trace，线程内重新绑定。
                parent_trace = tracing.current_trace_id()
                with ThreadPoolExecutor(
                    max_workers=min(len(parallel_indices), max(4, self.settings.max_concurrent_subagents))
                ) as batch_pool:

                    def _run_batch_call(
                        tool_index: int,
                        _calls: list[Any] = response.tool_calls,
                        _parent: str | None = parent_trace,
                    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
                        tool_call = _calls[tool_index]
                        if not _parent:
                            return executor.call(tool_call.name, tool_call.arguments)
                        with tracing.trace_context(_parent):
                            return executor.call(tool_call.name, tool_call.arguments)

                    future_map = {
                        idx: batch_pool.submit(_run_batch_call, idx) for idx in parallel_indices
                    }
                    for idx, fut in future_map.items():
                        precomputed[idx] = fut.result()

            terminal_result: dict[str, Any] | None = None
            turn_total_calls = len(response.tool_calls)
            turn_failed_calls = 0
            last_errors: list[str] = []
            prev_mut_count = len(executor.files_changed) + len(executor.artifacts_written)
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
                    same_error_sig = None
                    same_error_streak = 0
                else:
                    turn_failed_calls += 1
                    tool_fail_streaks[call.name] = tool_fail_streaks.get(call.name, 0) + 1
                    err_snippet = str(content.get("error") or content.get("stderr") or "调用失败")[:200]
                    last_errors.append(f"{call.name}: {err_snippet}")
                    err_sig = f"{call.name}:{err_snippet[:80]}"
                    if err_sig == same_error_sig:
                        same_error_streak += 1
                    else:
                        same_error_sig = err_sig
                        same_error_streak = 1

                if terminal is not None and terminal_result is None:
                    terminal_result = terminal
                raw_json = json.dumps(content, ensure_ascii=False, default=str)
                spill_res = self.spill_store.maybe_spill(
                    raw_json,
                    tool_name=call.name,
                    tool_call_id=call.id,
                )
                if spill_res.spilled:
                    event_log.append(
                        "spill/stored",
                        {
                            "spill_id": spill_res.spill_id,
                            "tool_name": call.name,
                            "tool_call_id": call.id,
                            "original_chars": spill_res.original_chars,
                            "path": spill_res.path,
                        },
                    )
                    self._emit_raw(
                        "tool_output_spilled",
                        f"工具 `{call.name}` 输出过长（{spill_res.original_chars} 字符），已溢出落盘（{spill_res.spill_id}）",
                        agent_id,
                        {
                            "spill_id": spill_res.spill_id,
                            "tool_name": call.name,
                            "original_chars": spill_res.original_chars,
                        },
                    )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": spill_res.text,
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

            cur_mut_count = len(executor.files_changed) + len(executor.artifacts_written)
            has_new_mutation = cur_mut_count > prev_mut_count
            has_polling_call = any(c.name in _POLLING_TOOLS for c in response.tool_calls)
            if has_new_mutation or has_polling_call:
                last_turn_sig = None
                repeat_turn_streak = 0
            else:
                turn_sig = json.dumps(
                    [(c.name, json.dumps(c.arguments, sort_keys=True, ensure_ascii=False)[:240]) for c in response.tool_calls],
                    ensure_ascii=False,
                )
                if turn_sig == last_turn_sig:
                    repeat_turn_streak += 1
                else:
                    last_turn_sig = turn_sig
                    repeat_turn_streak = 1

            doom_reason = ""
            doom_detail = ""
            doom_streak = 0
            if same_error_streak >= DOOM_LOOP_SAME_ERROR_LIMIT:
                doom_reason = "same_tool_error"
                doom_detail = same_error_sig or "连续相同工具错误"
                doom_streak = same_error_streak
            elif repeat_turn_streak >= DOOM_LOOP_REPEAT_LIMIT:
                doom_reason = "repeated_identical_call"
                doom_detail = ", ".join(c.name for c in response.tool_calls)
                doom_streak = repeat_turn_streak

            if doom_reason:
                msg = f"{agent_label} 触发空转/死循环熔断（{doom_reason} ×{doom_streak}）：{doom_detail[:180]}"
                self._emit_raw(
                    "doom_loop_triggered",
                    msg,
                    agent_id,
                    {"reason": doom_reason, "streak": doom_streak, "detail": doom_detail[:300]},
                )
                if is_subagent:
                    return {
                        "kind": "reply_to_parent",
                        "status": "blocked",
                        "summary": msg[:200],
                        "reply": f"{msg}\n\n已停止无效重试，请主 Agent 或用户介入调整方向。",
                        "files_changed": list(executor.files_changed),
                        "artifacts": list(executor.artifacts_written),
                    }, steps_done
                return {
                    "kind": "finish_task",
                    "summary": msg[:200],
                    "final_response": f"{msg}\n\n为避免继续空转消耗 Token，已提前暂停。请补充纠偏指令或调整目标后继续。",
                    "deliverables": list(dict.fromkeys([*executor.files_changed, *executor.artifacts_written])),
                }, steps_done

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
            "max_turns_reached": True,
            "summary": f"主 Agent 达到本轮最大步数（{max_turns}）",
            "final_response": f"主 Agent 达到本轮最大步数（{max_turns}）。已完成部分工作，请查看子代理记录与工作区文件。",
            "deliverables": list(dict.fromkeys([*executor.files_changed, *executor.artifacts_written])),
        }, steps_done

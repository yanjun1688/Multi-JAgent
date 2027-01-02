"""SubAgent registry, parallel spawn, messaging, resume, and execution."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ...errors import RunCancelled, TokenBudgetExceeded
from ...models import DefineSubAgentArgs, SendSubAgentMessageArgs, SpawnSubAgentArgs, SubAgentReply
from ...providers import LLMProvider
from ...storage import Workspace
from ..profiles import (
    SubAgentProfile,
    build_subagent_system_prompt,
)
from ..streaming import _slugify
from ..tools import AgentToolExecutor
from .mailbox import TaskNotification

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[str | None], LLMProvider]


class SubAgentCancelled(RuntimeError):
    pass


def _sanitize_dangling_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure every assistant tool_call has a matching tool result before appending a new user turn."""
    if not messages:
        return []
    out: list[dict[str, Any]] = []
    i = 0
    n = len(messages)
    while i < n:
        msg = messages[i]
        out.append(msg)
        if msg.get("role") == "assistant" and isinstance(msg.get("tool_calls"), list) and msg["tool_calls"]:
            expected: list[tuple[str, str]] = []
            for tc in msg["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                tc_id = str(tc.get("id") or "").strip()
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                tc_name = str(fn.get("name") or tc.get("name") or "unknown")
                if tc_id:
                    expected.append((tc_id, tc_name))
            seen_ids: set[str] = set()
            j = i + 1
            while j < n and messages[j].get("role") == "tool":
                out.append(messages[j])
                tid = str(messages[j].get("tool_call_id") or "").strip()
                if tid:
                    seen_ids.add(tid)
                j += 1
            for tc_id, tc_name in expected:
                if tc_id not in seen_ids:
                    out.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "name": tc_name,
                            "content": json.dumps(
                                {"ok": False, "error": "工具调用因中断未完成，已由恢复机制补齐。"},
                                ensure_ascii=False,
                            ),
                        }
                    )
            i = j
            continue
        i += 1
    return out


class SubAgentPoolMixin:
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
        self._notify_future_done()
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
                    notify_parent=bool(args.background),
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
            future = self._submit_traced(runner)
            future.add_done_callback(lambda _f: self._notify_future_done())
            with self._lock:
                self._futures[subagent_id] = future
            return {
                "ok": True,
                "subagent_id": subagent_id,
                "role": args.role,
                "agent_type": profile.name,
                "status": "queued",
                "background": True,
                "message": "子代理已在后台启动，完成后将自动推送 <task-notification>，也可使用 wait_subagents 显式等待。",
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

        messages: list[dict[str, Any]] = _sanitize_dangling_tool_calls(list(record.get("messages") or []))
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
        max_turns = args.extra_turns or profile.max_turns or self.settings.subagent_max_turns
        prev_status = str(record.get("status") or "")
        if prev_status in {"failed", "interrupted", "cancelled"}:
            self._emit_raw(
                "subagent_resumed",
                f"{sender_label} 原地恢复子代理「{record['role']}」({args.subagent_id})（原状态：{prev_status}）",
                args.subagent_id,
                {
                    "subagent_id": args.subagent_id,
                    "previous_status": prev_status,
                    "extra_turns": max_turns,
                },
            )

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
                notify_parent=bool(args.background),
            )

        if args.background:
            future = self._submit_traced(runner)
            future.add_done_callback(lambda _f: self._notify_future_done())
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
            done_futs: list[tuple[str, Any]] = []
            with self._done_cond:
                for sid, fut in list(pending.items()):
                    if fut.done():
                        done_futs.append((sid, pending.pop(sid)))
                if not done_futs and pending:
                    remaining = (deadline - time.monotonic()) if deadline is not None else None
                    if remaining is not None and remaining <= 0:
                        for sid in pending:
                            results[sid] = {"ok": False, "subagent_id": sid, "status": "running", "timeout": True}
                        pending.clear()
                        break
                    wait_slice = min(remaining, 0.25) if remaining is not None else 0.25
                    self._done_cond.wait(timeout=wait_slice)
            for sid, fut in done_futs:
                results[sid] = fut.result()
                self._mailbox.consume_source(sid)

        if subagent_ids:
            for sid in subagent_ids:
                if sid not in results:
                    row = self.db.get_subagent(sid)
                    results[sid] = row if row is not None else {"ok": False, "error": f"未知子代理: {sid}"}
                    if row is not None and row.get("status") in {"completed", "failed", "cancelled"}:
                        self._mailbox.consume_source(sid)
        return {"ok": True, "results": results, "completed": len(results)}

    def has_pending_background(self) -> bool:
        with self._lock:
            return any(not fut.done() for fut in self._futures.values())

    def pending_background_ids(self) -> list[str]:
        with self._lock:
            return [sid for sid, fut in self._futures.items() if not fut.done()]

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
        notify_parent: bool = False,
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
            result_payload = SubAgentReply(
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
            if notify_parent:
                kind = "subagent_completed" if status == "completed" else "subagent_failed"
                self._post_notification(
                    TaskNotification(
                        notification_id=f"notif-{uuid.uuid4().hex[:8]}",
                        kind=kind,
                        source_id=subagent_id,
                        role=role,
                        status=status,
                        summary=summary,
                        payload={
                            "files_changed": files_changed,
                            "artifacts": artifacts,
                            "turns": turns_used,
                            "reply": reply_text,
                        },
                    )
                )
            return result_payload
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
            if notify_parent:
                self._post_notification(
                    TaskNotification(
                        notification_id=f"notif-{uuid.uuid4().hex[:8]}",
                        kind="subagent_cancelled",
                        source_id=subagent_id,
                        role=role,
                        status="cancelled",
                        summary="子代理已取消",
                        payload={"error": "已取消", "files_changed": executor.files_changed},
                    )
                )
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
        except RunCancelled:
            self.db.finish_subagent(
                subagent_id,
                status="cancelled",
                summary="主运行已取消",
                reply="主运行已取消，子代理中止。",
                files_changed=executor.files_changed,
                artifacts=executor.artifacts_written,
                turns=turns_used,
                messages=messages,
                error="主运行已取消",
            )
            raise
        except TokenBudgetExceeded as exc:
            err = str(exc)[:600]
            self.db.finish_subagent(
                subagent_id,
                status="failed",
                summary=f"运行预算耗尽：{err[:300]}",
                reply=f"子代理因运行预算耗尽中止：{err}",
                files_changed=executor.files_changed,
                artifacts=executor.artifacts_written,
                turns=turns_used,
                messages=messages,
                error=err,
            )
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
            if notify_parent:
                self._post_notification(
                    TaskNotification(
                        notification_id=f"notif-{uuid.uuid4().hex[:8]}",
                        kind="subagent_failed",
                        source_id=subagent_id,
                        role=role,
                        status="failed",
                        summary=f"执行异常：{err[:300]}",
                        payload={"error": err, "files_changed": executor.files_changed},
                    )
                )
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
            self._notify_future_done()

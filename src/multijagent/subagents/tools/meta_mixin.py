"""Skills, persistent memory, subagent orchestration, task ledger, and terminal tools."""

from __future__ import annotations

from typing import Any

from ...models import (
    DefineSubAgentArgs,
    FinishTaskArgs,
    ReplyToParentArgs,
    SendSubAgentMessageArgs,
    SpawnSubAgentArgs,
    SubmitPlanArgs,
)
from ...skills import discover_skills, load_skill_content
from .helpers import _clamp_max_chars, _require_str


class MetaToolsMixin:
    def _dispatch_meta(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        if name == "list_skills":
            skills = getattr(self.runtime, "skills", None)
            if skills is None:
                skills = discover_skills(self.workspace.root)
            query = str(args.get("query") or "").strip().lower()
            items = [
                s.to_summary()
                for s in skills
                if not query or query in s.name.lower() or query in s.description.lower()
            ]
            return {"ok": True, "count": len(items), "skills": items}, None

        if name == "load_skill":
            skills = getattr(self.runtime, "skills", None)
            if skills is None:
                skills = discover_skills(self.workspace.root)
            skill_name = _require_str(args, "name")
            reference = str(args.get("reference") or "")
            max_chars = int(args.get("max_chars") or 24_000)
            return load_skill_content(skills, skill_name, reference=reference, max_chars=max_chars), None

        if name == "read_spilled_output":
            spill_id = _require_str(args, "spill_id")
            offset = int(args.get("offset") or 0)
            limit = int(args.get("limit") or 8_000)
            return self.runtime.spill_store.read(spill_id, offset=offset, limit=limit), None


        if name == "save_memory":
            content = _require_str(args, "content")
            scope_arg = str(args.get("scope") or "workspace").strip().lower()
            scope = "global" if scope_arg == "global" else str(self.workspace.root)
            cat = str(args.get("category") or "general")
            rec = self.runtime.db.save_memory(scope=scope, content=content, category=cat)
            return {"ok": True, "memory": rec}, None

        if name == "search_memory":
            query = str(args.get("query") or "")
            limit = int(args.get("limit") or 30)
            items = self.runtime.db.list_memories(scope=str(self.workspace.root), query=query, limit=limit)
            return {"ok": True, "count": len(items), "memories": items}, None

        if name == "read_memory":
            mem_id = _require_str(args, "id").strip()
            if not mem_id:
                raise ValueError("id 不能为空")
            max_chars = _clamp_max_chars(args.get("max_chars"), default=2000, low=1, high=4000)
            db = getattr(self.runtime, "db", None)
            if db is None:
                return {"ok": False, "error": "记忆存储不可用"}, None
            rec = db.get_memory(mem_id)
            if rec is None:
                return {"ok": False, "error": f"记忆不存在: {mem_id}"}, None
            # touch_memory 只累加 last_used_at / use_count，绝不修改 updated_at（保 KV-cache 前缀稳定）。
            touched = db.touch_memory(mem_id) or rec
            content = str(rec.get("content") or "")
            truncated = len(content) > max_chars
            use_count = int(touched.get("use_count") or 0)
            self._emit_memory_used(
                mem_id,
                scope=rec.get("scope"),
                category=rec.get("category"),
                use_count=use_count,
                chars=len(content),
                truncated=truncated,
            )
            return {
                "ok": True,
                # 用 touch 之后的记录回传，保证 memory.use_count / last_used_at 与顶层 use_count 一致
                # （否则同一响应里两份使用计数会互相矛盾）。
                "memory": {**touched, "content": content[:max_chars]},
                "use_count": use_count,
                "truncated": truncated,
            }, None

        if name == "delete_memory":
            mem_id = _require_str(args, "memory_id")
            deleted = self.runtime.db.delete_memory(mem_id)
            return {"ok": deleted, "memory_id": mem_id}, None


        if name == "define_subagent":
            parsed = DefineSubAgentArgs.model_validate(args)
            profile = self.runtime.define_subagent(parsed)
            return {"ok": True, "profile": profile.to_public_dict()}, None

        if name == "spawn_subagent":
            parsed = SpawnSubAgentArgs.model_validate(args)
            reply = self.runtime.spawn(
                parsed,
                parent_id=self.agent_id,
                parent_label=self.agent_label,
                depth=self.depth + 1,
            )
            return reply, None

        if name == "send_subagent_message":
            parsed = SendSubAgentMessageArgs.model_validate(args)
            reply = self.runtime.send_message(parsed, sender_id=self.agent_id, sender_label=self.agent_label)
            return reply, None

        if name == "wait_subagents":
            subagent_ids = args.get("subagent_ids")
            timeout = args.get("timeout_seconds")
            return self.runtime.wait(subagent_ids=subagent_ids, timeout_seconds=timeout), None

        if name == "list_subagents":
            items = self.runtime.list_subagents()
            return {"ok": True, "count": len(items), "subagents": items}, None

        if name == "get_subagent_result":
            subagent_id = _require_str(args, "subagent_id")
            item = self.runtime.get_subagent(subagent_id)
            if item is None:
                raise ValueError(f"找不到子代理: {subagent_id}")
            return {"ok": True, "subagent": item}, None

        if name == "cancel_subagent":
            subagent_id = _require_str(args, "subagent_id")
            return self.runtime.cancel_subagent(subagent_id), None

        if name == "create_tasks":
            raw_tasks = args.get("tasks")
            if not isinstance(raw_tasks, list) or not raw_tasks:
                raise ValueError("tasks 必须是非空数组")
            created = self.runtime.db.create_tasks(self.run_id, [t for t in raw_tasks if isinstance(t, dict)])
            if not created:
                raise ValueError("每个任务都必须有非空 title")
            return {"ok": True, "count": len(created), "tasks": created}, None

        if name == "update_task":
            task_id = _require_str(args, "task_id")
            updated = self.runtime.db.update_task(
                self.run_id,
                task_id,
                status=args.get("status") or None,
                evidence=args.get("evidence"),
                blocked_reason=args.get("blocked_reason"),
            )
            if updated is None:
                raise ValueError(f"找不到任务: {task_id}")
            return {"ok": True, "task": updated}, None

        if name == "list_tasks":
            tasks = self.runtime.db.list_tasks(self.run_id)
            open_count = len([t for t in tasks if t.get("status") in {"pending", "in_progress"}])
            return {"ok": True, "count": len(tasks), "open_count": open_count, "tasks": tasks}, None

        if name == "finish_task":
            blockers = self.completion_gate_blockers()
            if blockers:
                self._emit_completion_gate_blocked(blockers)
                return {
                    "ok": False,
                    "error": "finish_task 被完成门禁拦截：仍有未核实的完成条件。",
                    "blockers": blockers,
                    "message": "不要把未完成或未验证的工作当成已完成。请逐条补齐上面的阻塞项，再重新调用 finish_task。",
                }, None
            parsed = FinishTaskArgs.model_validate(args)
            terminal = {
                "kind": "finish_task",
                "summary": parsed.summary.strip(),
                "final_response": parsed.final_response.strip(),
                "deliverables": list(parsed.deliverables),
            }
            return {"ok": True, "message": "任务已完成并提交最终回复"}, terminal

        if name == "reply_to_parent":
            parsed = ReplyToParentArgs.model_validate(args)
            merged_files = list(dict.fromkeys([*self.files_changed, *parsed.files_changed]))
            merged_artifacts = list(dict.fromkeys([*self.artifacts_written, *parsed.artifacts]))
            terminal = {
                "kind": "reply_to_parent",
                "status": parsed.status,
                "summary": parsed.summary.strip(),
                "reply": parsed.reply.strip(),
                "files_changed": merged_files,
                "artifacts": merged_artifacts,
            }
            return {"ok": True, "message": "已向父代理提交回复"}, terminal

        if name == "submit_plan":
            parsed = SubmitPlanArgs.model_validate(args)
            terminal = {
                "kind": "submit_plan",
                "plan": parsed.model_dump(),
            }
            return {"ok": True, "message": "执行计划已提交，等待用户批准"}, terminal


        return None

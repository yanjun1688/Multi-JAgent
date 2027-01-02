"""Workspace files, checkpoints, approvals, memory, MCP, users, and eval operations."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from ..checkpoints import CheckpointManager
from ..evals import EvalRunner
from ..mcp_client import (
    delete_mcp_server_config,
    extract_auth_meta,
    load_raw_mcp_entries,
    mcp_config_path,
    normalize_mcp_spec,
    save_mcp_server_config,
    test_mcp_server_spec,
)
from ..memory import load_project_rules
from ..sandbox import sandbox_status
from ..storage import StorageError, Workspace
from ..subagents.harness import AgentHarness
from ..tools.git_ops import git_status_and_diff
from .stream_hub import ConflictError, NotFoundError, ServiceError


class WorkspaceServiceMixin:
    def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Request cooperative cancellation of a queued/running task."""
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] not in {"queued", "running"}:
                raise ConflictError("只有排队中或运行中的任务可以取消")
            if not self.db.request_cancel(run_id):
                raise ConflictError("该运行已经结束，无法取消")
            self.db.add_event(
                run_id,
                "run_cancel_requested",
                "已收到取消请求：将在当前模型调用或工具执行结束后安全停止。",
            )
            self._drop_pending_run(run_id)
            # A run whose owner is *this* process but which has no live thread (e.g. still
            # queued for a slot, or created but never started) can be finished immediately.
            # Only runs owned by another live worker need cooperative cancellation.
            owner_pid = self.db.get_worker_pid(run_id)
            owned_by_other_worker = (
                owner_pid is not None and owner_pid != os.getpid() and self.db.worker_alive(run_id)
            )
            if not self._is_active(run_id) and not owned_by_other_worker:
                self.db.finish_run(run_id, "cancelled", error="运行已取消（无活动工作线程）")
                self.db.add_event(run_id, "run_cancelled", "运行已取消。")
            return self.get_run(run_id)

    def delete_run(self, run_id: str) -> dict[str, Any]:
        """Delete a non-running session from SQLite and remove its isolated run directory."""
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("任务正在运行中，请先停止后再删除")
            try:
                self.deployment_manager.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            deleted = self.db.delete_run(run_id)
            if not deleted:
                raise NotFoundError(f"未找到运行: {run_id}")
            run_dir = (self.settings.runs_dir / run_id).resolve()
            runs_root = self.settings.runs_dir.resolve()
            if run_dir.is_dir() and run_dir != runs_root and run_dir.is_relative_to(runs_root):
                shutil.rmtree(run_dir, ignore_errors=True)
            return {"ok": True, "deleted": run_id}

    def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        runs = self.db.list_runs(limit=limit)
        with self._lock:
            active_orchs = dict(self._orchestrators)
        for r in runs:
            orch = active_orchs.get(r["id"])
            rt = orch.active_runtime if orch is not None else None
            r["pending_approvals"] = len(rt.approvals.list_pending()) if rt is not None else 0
        return runs

    def list_run_tasks(self, run_id: str) -> list[dict[str, Any]]:
        """Layer-1 task ledger for a run (anti-overclaiming)."""
        self._require_run(run_id)
        return self.db.list_tasks(run_id)

    def list_subagents(self, run_id: str) -> list[dict[str, Any]]:
        self._require_run(run_id)
        return self.db.list_subagents(run_id)

    def get_subagent(self, run_id: str, subagent_id: str) -> dict[str, Any]:
        self._require_run(run_id)
        subagent = self.db.get_subagent(subagent_id)
        if subagent is None or subagent["run_id"] != run_id:
            raise NotFoundError(f"子代理不存在: {subagent_id}")
        subagent["messages_log"] = self.db.list_subagent_messages(run_id, subagent_id)
        return subagent

    def cancel_subagent(self, run_id: str, subagent_id: str) -> dict[str, Any]:
        self._require_run(run_id)
        subagent = self.db.get_subagent(subagent_id)
        if subagent is None or subagent["run_id"] != run_id:
            raise NotFoundError(f"子代理不存在: {subagent_id}")
        with self._lock:
            orch = self._orchestrators.get(run_id)
            runtime = orch.active_runtime if orch is not None else None
        if runtime is not None:
            return runtime.cancel_subagent(subagent_id)
        if subagent["status"] in {"queued", "running", "waiting"}:
            self.db.finish_subagent(
                subagent_id,
                status="cancelled",
                summary="子代理已取消",
                reply="子代理在运行前被取消。",
                files_changed=subagent.get("files_changed", []),
                artifacts=subagent.get("artifacts", []),
                turns=subagent.get("turns", 0),
                messages=[],
                error="用户取消",
            )
            self.db.add_event(
                run_id,
                "subagent_cancelled",
                f"已取消子代理 {subagent['role']}（{subagent_id}）",
                stage_id=subagent_id,
                agent=subagent_id,
            )
        return {"ok": True, "subagent_id": subagent_id, "status": "cancelled"}

    def list_workspace_files(self, run_id: str) -> list[dict[str, Any]]:
        run = self._require_run(run_id)
        ws = Workspace(run["workspace_path"])
        return ws.list_files(limit=400, max_depth=3, timeout_ms=600)

    def read_workspace_file(self, run_id: str, relative_path: str) -> dict[str, Any]:
        run = self._require_run(run_id)
        ws = Workspace(run["workspace_path"])
        try:
            return ws.read_text(relative_path, max_chars=200_000)
        except StorageError as exc:
            raise NotFoundError(str(exc)) from exc

    def get_artifact(self, artifact_id: int) -> dict[str, Any]:
        record = self.artifacts.read_by_id(artifact_id)
        if record is None:
            raise NotFoundError(f"产物不存在: {artifact_id}")
        return record

    def get_context_snapshot(self, run_id: str, step: int) -> dict[str, Any]:
        run = self._require_run(run_id)
        snap_dir = (self.settings.runs_dir / run_id / "runtime" / "llm_calls").resolve()
        llm_events = [e for e in run.get("events", []) if e.get("type") == "llm_call"]
        total_steps = len(llm_events)

        def _load_step(s: int) -> dict[str, Any] | None:
            p = snap_dir / f"{s}.json"
            if p.is_file():
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return None
            return None

        cur = _load_step(step)
        if cur is None:
            # Graceful fallback for runs created before snapshot persistence
            if 1 <= step <= total_steps:
                ev = llm_events[step - 1]
                d = ev.get("data") or {}
                cur = {
                    "step": step,
                    "ts": ev.get("ts"),
                    "agent_id": ev.get("agent") or "main-agent",
                    "agent_label": d.get("agent_label") or ev.get("agent") or "main-agent",
                    "turn": d.get("turn") or step,
                    "turn_index": d.get("turn_index") or 1,
                    "step_in_turn": d.get("step_in_turn") or d.get("turn") or step,
                    "model": run.get("model"),
                    "prompt_tokens": d.get("prompt_tokens") or 0,
                    "completion_tokens": d.get("completion_tokens") or 0,
                    "cached_tokens": d.get("cached_tokens") or 0,
                    "cache_hit_rate": d.get("cache_hit_rate") or 0.0,
                    "duration_ms": d.get("duration_ms") or 0,
                    "max_output_tokens": self.settings.max_output_tokens,
                    "total_bytes": sum((d.get("buckets") or {}).values()),
                    "buckets": d.get("buckets") or {},
                    "system_hash": "",
                    "tools_hash": "",
                    "system_messages": [],
                    "messages": [],
                    "tools": [],
                }
            else:
                raise NotFoundError(f"找不到第 {step} 步模型调用快照")

        # Find previous step of the same agent_id for accurate diff & cache attribution
        prev: dict[str, Any] | None = None
        for s in range(step - 1, 0, -1):
            cand = _load_step(s)
            if cand is not None and cand.get("agent_id") == cur.get("agent_id"):
                prev = cand
                break

        cur_msgs = cur.get("messages") or []
        prev_msgs = (prev.get("messages") or []) if prev else []
        prefix_reused = 0
        for cm, pm in zip(cur_msgs, prev_msgs, strict=False):
            if cm.get("hash") == pm.get("hash"):
                prefix_reused += 1
            else:
                break

        for idx, cm in enumerate(cur_msgs):
            cm["reused"] = idx < prefix_reused

        system_changed = bool(prev and prev.get("system_hash") != cur.get("system_hash"))
        tools_changed = bool(prev and prev.get("tools_hash") != cur.get("tools_hash"))
        prev_len = len(prev_msgs)
        cur_len = len(cur_msgs)
        prefix_fully_reused = bool(prev is not None and prev_len > 0 and prefix_reused >= prev_len)
        delta_messages = (len(cur_msgs) - len(prev_msgs)) if prev else len(cur_msgs)
        delta_tokens = (int(cur.get("prompt_tokens") or 0) - int(prev.get("prompt_tokens") or 0)) if prev else int(cur.get("prompt_tokens") or 0)
        cur_hit = float(cur.get("cache_hit_rate") or 0.0)
        prev_hit = float(prev.get("cache_hit_rate") or 0.0) if prev else None
        cur_cached = int(cur.get("cached_tokens") or 0)
        prev_cached = int(prev.get("cached_tokens") or 0) if prev else 0
        hit_drop = (prev_hit - cur_hit) if prev_hit is not None else 0.0
        cached_dropped = bool(prev_cached > 0 and cur_cached < int(prev_cached * 0.85))

        if prev is None:
            attribution = {
                "kind": "cold_start",
                "title": "本步缓存归因：首次调用冷启动",
                "detail": f"{cur.get('agent_label')} 首次调用模型 {cur.get('model')}，正在建立前缀缓存基线。",
            }
        elif (
            not tools_changed
            and prefix_fully_reused
            and prev_cached > 0
            and hit_drop >= 0.15
            and cur_cached >= int(prev_cached * 0.85)
        ):
            attribution = {
                "kind": "large_append",
                "title": "本步缓存归因：前缀命中，新增内容较多",
                "detail": (
                    f"已缓存前缀由 {prev_cached} 增至 {cur_cached} tok（KV 前缀未失效），"
                    f"因本步新增约 {max(0, delta_tokens)} tok 导致命中占比临时稀释。"
                ),
            }
        elif tools_changed or not prefix_fully_reused or (hit_drop >= 0.15 and cached_dropped):
            # A real prefix change (message rewrite/compaction/tool schema change)
            # or an externally observed cache-capacity drop both cost money and
            # belong in the cache-break bucket.  Decide the reason from hashes
            # first, not from the coarse system/tools flags: e.g. compaction can
            # also remove an old system reminder in the same operation.
            if tools_changed:
                reason = "工具声明发生变化，旧前缀缓存需要按新工具集重建。"
            elif not prefix_fully_reused:
                if delta_messages < 0 or cur_len < prev_len:
                    reason = "触发上下文压缩或历史裁剪，旧消息前缀被摘要/修剪替换，缓存需要重算。"
                elif system_changed:
                    reason = "系统提示词或旧消息前缀发生变化，导致缓存需要重算。"
                else:
                    reason = "旧消息前缀哈希发生变化，导致缓存需要重算。"
            elif system_changed:
                reason = "旧消息前缀完全复用，但网关报告的缓存命中下降（可能为缓存过期或路由切换）。"
            else:
                reason = "旧消息前缀完全复用，但网关报告的缓存命中下降（可能为缓存过期或路由切换）。"
            attribution = {
                "kind": "cache_break",
                "title": "本步缓存归因：前缀缓存回退",
                "detail": reason,
            }
        else:
            detail = (
                f"与第 {prev.get('step')} 步相比工具声明未变，旧前缀 {prefix_reused}/{prev_len} 条消息哈希完全复用；"
                f"网关命中 {prev_hit * 100:.1f}% → {cur_hit * 100:.1f}%。"
            )
            if system_changed:
                detail += "本轮另有系统消息追加（例如轮次提醒），未改变已复用的旧前缀。"
            attribution = {
                "kind": "cache_hit",
                "title": "本步缓存归因：前缀稳定命中",
                "detail": detail,
            }

        cur["total_steps"] = max(total_steps, step)
        cur["prev_step"] = prev.get("step") if prev else None
        cur["prev_hit_rate"] = prev_hit
        cur["system_changed"] = system_changed
        cur["tools_changed"] = tools_changed
        cur["prefix_reused_count"] = prefix_reused
        cur["prev_message_count"] = prev_len if prev else 0
        cur["prefix_fully_reused"] = prefix_fully_reused
        cur["delta_messages"] = delta_messages
        cur["delta_tokens"] = delta_tokens
        cur["attribution"] = attribution
        return cur

    def publish_live(self, run_id: str, payload: dict[str, Any]) -> None:
        self._live_hub.publish(run_id, payload)

    def get_live_after(self, run_id: str, after_seq: int) -> list[dict[str, Any]]:
        return self._live_hub.get_after(run_id, after_seq)

    def list_checkpoints(self, run_id: str) -> list[dict[str, Any]]:
        self._require_run(run_id)
        cp_dir = Path(self.settings.runs_dir) / run_id / "runtime" / "checkpoints"
        if not cp_dir.is_dir():
            return []
        return CheckpointManager(cp_dir).list_checkpoints()

    def rollback_checkpoint(self, run_id: str, cp_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("运行进行中不能回滚文件，请先停止当前运行")
            cp_dir = Path(self.settings.runs_dir) / run_id / "runtime" / "checkpoints"
            if not cp_dir.is_dir():
                raise NotFoundError(f"找不到检查点: {cp_id}")
            try:
                res = CheckpointManager(cp_dir).rollback_to(cp_id)
            except KeyError as exc:
                raise NotFoundError(str(exc)) from exc
            self.db.add_event(
                run_id,
                "checkpoint_rolled_back",
                f"已回滚至 {cp_id}（恢复 {len(res['restored_files'])} 个，删除 {len(res['deleted_files'])} 个）",
                data=res,
            )
            return res

    def list_pending_approvals(self, run_id: str) -> list[dict[str, Any]]:
        self._require_run(run_id)
        with self._lock:
            orch = self._orchestrators.get(run_id)
            runtime = orch.active_runtime if orch is not None else None
        if runtime is None:
            return []
        return runtime.approvals.list_pending()

    def resolve_approval(self, run_id: str, approval_id: str, decision: str, *, comment: str = "") -> dict[str, Any]:
        self._require_run(run_id)
        with self._lock:
            orch = self._orchestrators.get(run_id)
            runtime = orch.active_runtime if orch is not None else None
        if runtime is None:
            raise ConflictError("当前运行已结束，无法处理审批")
        try:
            return runtime.approvals.resolve(approval_id, decision, comment=comment)
        except KeyError as exc:
            raise NotFoundError(str(exc)) from exc
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc

    # ------------------------------------------------- P1: memory / mcp / git / attachments
    def list_memories(self, *, scope: str | None = None, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        return self.db.list_memories(scope=scope, query=query, limit=limit)

    def save_memory(self, *, scope: str, content: str, category: str = "general") -> dict[str, Any]:
        try:
            return self.db.save_memory(scope=scope, content=content, category=category)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc

    def delete_memory(self, memory_id: str) -> dict[str, Any]:
        if not self.db.delete_memory(memory_id):
            raise NotFoundError(f"找不到记忆: {memory_id}")
        return {"ok": True, "deleted": memory_id}

    def list_projects(self) -> list[dict[str, Any]]:
        """List distinct real local project directories (excluding temporary run sandboxes)."""
        runs_root = self.settings.runs_dir.resolve()
        app_root = self.settings.root.resolve()
        ordered: list[Path] = [app_root]
        seen: set[Path] = {app_root}
        session_counts: dict[Path, int] = {}
        memory_counts: dict[Path, int] = {}

        for item in self.db.list_runs(limit=200):
            ws = str(item.get("workspace_path") or "").strip()
            if not ws:
                continue
            try:
                p = Path(ws).resolve()
            except (OSError, ValueError):
                continue
            if p.is_relative_to(runs_root):
                continue
            session_counts[p] = session_counts.get(p, 0) + 1
            if p not in seen:
                seen.add(p)
                ordered.append(p)

        for mem in self.db.list_memories(limit=300):
            sc = str(mem.get("scope") or "").strip()
            if not sc or sc == "global":
                continue
            try:
                p = Path(sc).resolve()
            except (OSError, ValueError):
                continue
            if p.is_relative_to(runs_root):
                continue
            memory_counts[p] = memory_counts.get(p, 0) + 1
            if p not in seen:
                seen.add(p)
                ordered.append(p)

        projects: list[dict[str, Any]] = []
        for p in ordered:
            exists = p.exists()
            has_rules = bool(load_project_rules(p)["sources"]) if exists else False
            projects.append(
                {
                    "path": str(p),
                    "name": p.name or str(p),
                    "is_default": p == app_root,
                    "exists": exists,
                    "has_rules": has_rules,
                    "has_mcp": mcp_config_path(p).is_file(),
                    "memory_count": memory_counts.get(p, 0),
                    "session_count": session_counts.get(p, 0),
                }
            )
        return projects

    def get_project_rules(self, workspace_path: str | None = None) -> dict[str, Any]:
        target = Path(workspace_path).resolve() if (workspace_path and workspace_path.strip()) else self.settings.root.resolve()
        loaded = load_project_rules(target) if target.exists() else {"sources": [], "content": ""}
        primary = target / "AGENTS.md"
        primary_content = ""
        if primary.is_file():
            try:
                primary_content = primary.read_text(encoding="utf-8", errors="replace")
            except OSError:
                primary_content = ""
        return {
            "workspace_path": str(target),
            "project_name": target.name or str(target),
            "sources": loaded["sources"],
            "content": loaded["content"],
            "primary_file": str(primary),
            "primary_content": primary_content,
        }

    def save_project_rules(
        self,
        *,
        workspace_path: str | None = None,
        content: str = "",
        filename: str = "AGENTS.md",
    ) -> dict[str, Any]:
        allowed = {"AGENTS.md", "CLAUDE.md", ".cursorrules", ".multijagent/rules/project.md"}
        if filename not in allowed:
            raise ServiceError(f"不支持的规则文件名: {filename}")
        target = Path(workspace_path).resolve() if (workspace_path and workspace_path.strip()) else self.settings.root.resolve()
        target.mkdir(parents=True, exist_ok=True)
        out_file = (target / filename).resolve()
        if not out_file.is_relative_to(target):
            raise ServiceError("规则文件路径越界")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(content, encoding="utf-8")
        return self.get_project_rules(str(target))

    def _format_mcp_entry(
        self,
        name: str,
        spec: dict[str, Any],
        *,
        scope: str,
        scope_path: Path,
        probe: bool = False,
    ) -> dict[str, Any]:
        transport = "http" if spec.get("url") else "stdio"
        auth_meta = extract_auth_meta(spec) if transport == "http" else {
            "auth_type": "none",
            "auth_header_name": "",
            "has_auth": False,
            "masked_auth": "",
            "headers_keys": [],
        }
        disabled = bool(spec.get("disabled", False))
        item: dict[str, Any] = {
            "name": name,
            "scope": scope,
            "scope_path": str(scope_path),
            "scope_name": "全局" if scope == "global" else (scope_path.name or str(scope_path)),
            "transport": transport,
            "url": str(spec.get("url") or ""),
            "command": str(spec.get("command") or ""),
            "args": [str(a) for a in (spec.get("args") or [])],
            "env_keys": sorted(str(k) for k in (spec.get("env") or {})) if isinstance(spec.get("env"), dict) else [],
            "disabled": disabled,
            "connected": None,
            "tool_count": 0,
            "tools": [],
            "latency_ms": None,
            "error": None,
            **auth_meta,
        }
        if probe and not disabled:
            res = test_mcp_server_spec(name, spec, scope_path)
            item["connected"] = res["connected"]
            item["tool_count"] = res["tool_count"]
            item["tools"] = [t["name"] for t in res["tools"]]
            item["latency_ms"] = res["latency_ms"]
            item["error"] = res["error"]
        return item

    def list_mcp_servers(self, workspace_path: str | None = None, *, probe: bool = False) -> list[dict[str, Any]]:
        app_root = self.settings.root.resolve()
        rows: list[dict[str, Any]] = []
        for name, spec in load_raw_mcp_entries(app_root).items():
            rows.append(self._format_mcp_entry(name, spec, scope="global", scope_path=app_root, probe=probe))
        if workspace_path and workspace_path.strip():
            ws = Path(workspace_path).resolve()
            if ws != app_root:
                for name, spec in load_raw_mcp_entries(ws).items():
                    rows.append(self._format_mcp_entry(name, spec, scope="project", scope_path=ws, probe=probe))
        return rows

    def save_mcp_server(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ServiceError("MCP 服务名称不能为空")
        scope = str(payload.get("scope") or "global").strip().lower()
        if scope not in {"global", "project"}:
            raise ServiceError("scope 必须为 global 或 project")
        if scope == "global":
            base_dir = self.settings.root.resolve()
        else:
            ws = str(payload.get("workspace_path") or "").strip()
            if not ws:
                raise ServiceError("项目级 MCP 必须指定项目目录")
            base_dir = Path(ws).resolve()
        existing = load_raw_mcp_entries(base_dir).get(name)
        try:
            spec = normalize_mcp_spec(payload, existing=existing)
            saved = save_mcp_server_config(base_dir, name, spec)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        return self._format_mcp_entry(name, saved, scope=scope, scope_path=base_dir, probe=False)

    def delete_mcp_server(self, name: str, *, scope: str = "global", workspace_path: str | None = None) -> dict[str, Any]:
        base_dir = self.settings.root.resolve() if scope == "global" else Path(workspace_path or self.settings.root).resolve()
        if not delete_mcp_server_config(base_dir, name):
            raise NotFoundError(f"找不到 MCP 服务: {name}")
        return {"ok": True, "deleted": name, "scope": scope}

    def test_mcp_server(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "mcp-probe").strip() or "mcp-probe"
        scope = str(payload.get("scope") or "global").strip().lower()
        ws = str(payload.get("workspace_path") or "").strip()
        base_dir = self.settings.root.resolve() if scope == "global" or not ws else Path(ws).resolve()
        existing = load_raw_mcp_entries(base_dir).get(name)
        if not payload.get("url") and not payload.get("command") and existing is not None:
            spec = existing
        else:
            try:
                spec = normalize_mcp_spec(payload, existing=existing)
            except ValueError as exc:
                return {
                    "ok": False,
                    "connected": False,
                    "name": name,
                    "transport": str(payload.get("transport") or "http"),
                    "latency_ms": 0,
                    "tool_count": 0,
                    "tools": [],
                    "error": str(exc),
                }
        return test_mcp_server_spec(name, spec, base_dir)

    def get_run_git_info(self, run_id: str) -> dict[str, Any]:
        run = self._require_run(run_id)
        workspace = Path(run["workspace_path"]).resolve()
        runs_root = self.settings.runs_dir.resolve()
        # Auto-created run workspaces live under the control-plane repo's gitignored
        # runs/ directory.  Without this boundary check git_status_and_diff() walks
        # up to Multi-JAgent's own .git and reports "main" for a plain writing task
        # that never touched Git (the files themselves are ignored).  Keep real
        # repositories passed explicitly as workspace_path working as before.
        if workspace.is_relative_to(runs_root) and not (workspace / ".git").exists():
            return {
                "is_git_repo": False,
                "branch": "",
                "head": "",
                "clean": True,
                "changed_files": [],
                "stat": "",
                "diff": "",
                "diff_truncated": False,
            }
        return git_status_and_diff(workspace)

    def get_run_rules(self, run_id: str) -> dict[str, Any]:
        run = self._require_run(run_id)
        return load_project_rules(run["workspace_path"])

    # ------------------------------------------------- P2: analytics / users / evals
    def get_usage_analytics(self) -> dict[str, Any]:
        data = self.db.get_usage_analytics()
        data["sandbox"] = sandbox_status(self.settings)
        data["harness"] = AgentHarness.policy_summary()
        return data

    @property
    def user_service(self) -> Any:
        """懒加载用户模块服务（P3），复用同一个 ``Database`` 实例与连接策略。"""
        cached = getattr(self, "_user_service", None)
        if cached is None:
            from ..users.service import UserService

            cached = UserService(self.settings, self.db)
            self._user_service = cached
        return cached

    def list_users(self) -> list[dict[str, Any]]:
        return self.db.list_users()

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str = "member",
        department: str = "研发部",
    ) -> dict[str, Any]:
        try:
            return self.db.create_user(username=username, password=password, role=role, department=department)
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"创建用户失败: {exc}") from exc

    def run_eval_suite(self, suite: str = "default") -> dict[str, Any]:
        runner = EvalRunner(self)
        return runner.run_suite(suite=suite)

    def list_eval_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.db.list_eval_runs(limit=limit)

    def list_eval_cases(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.db.list_eval_cases(limit=limit)

    def collect_failed_eval_cases(self, limit: int = 50) -> dict[str, Any]:
        return self.db.collect_failed_runs_as_eval_cases(limit=limit)

    def delete_eval_case(self, case_id: str) -> dict[str, Any]:
        if not self.db.delete_eval_case(case_id):
            raise NotFoundError(f"找不到评测用例: {case_id}")
        return {"ok": True, "deleted": case_id}


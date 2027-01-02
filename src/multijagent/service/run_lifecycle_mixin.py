"""Run lifecycle operations (create, start, resume, followup, steer, plan)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .. import tracing
from ..models import PACE_PRESETS, PaceMode, PermissionMode, TaskBrief
from ..providers import provider_model_label
from .stream_hub import ConflictError, EventSink, NotFoundError, ServiceError, _new_run_id


class RunLifecycleMixin:
    @property
    def provider_name(self) -> str:
        return self.settings.provider

    @property
    def model_label(self) -> str:
        return provider_model_label(self.settings)

    def validate_brief(self, brief: TaskBrief | dict[str, Any]) -> TaskBrief:
        if isinstance(brief, TaskBrief):
            return brief
        if isinstance(brief, dict):
            try:
                return TaskBrief.model_validate(brief)
            except Exception as exc:  # Pydantic ValidationError
                raise ServiceError(f"任务输入不合法：{exc}") from exc
        raise ServiceError("任务输入必须是对象")

    # ------------------------------------------------------------- operations
    def recover_interrupted(self) -> int:
        """Mark runs owned by a previous dashboard process as interrupted."""
        return self.db.recover_interrupted()

    def create_run(
        self,
        brief: TaskBrief | dict[str, Any],
        *,
        workspace_path: str | None = None,
        permission_mode: PermissionMode = "workspace_write",
        pace_mode: PaceMode | None = None,
        plan_mode: bool = False,
    ) -> dict[str, Any]:
        if permission_mode not in {"read_only", "workspace_write", "full_access"}:
            raise ServiceError(f"不支持的权限模式: {permission_mode}")
        if pace_mode is not None and pace_mode not in PACE_PRESETS:
            raise ServiceError(f"不支持的节奏模式: {pace_mode}")
        parsed = self.validate_brief(brief)
        run_id = _new_run_id()
        run_dir = (self.settings.runs_dir / run_id).resolve()
        runtime = run_dir / "runtime"
        runtime.mkdir(parents=True, exist_ok=True)

        if workspace_path and workspace_path.strip():
            target_ws = self._prepare_workspace_dir(workspace_path)
            workspace = target_ws
        else:
            workspace = run_dir / "workspace"
            workspace.mkdir(parents=True, exist_ok=True)

        provider = "demo" if self.settings.provider == "demo" else "openai"
        model = "scripted-subagent-v1" if provider == "demo" else self.settings.model
        run = self.db.create_run(
            run_id=run_id,
            brief=parsed,
            provider=provider,
            model=model,
            workspace_path=str(workspace),
            permission_mode=permission_mode,
            # Claim ownership in the same write that creates the row: otherwise another
            # worker starting up (recover_interrupted) could mark a brand-new queued run
            # as interrupted before _start_thread gets a chance to set the pid.
            worker_pid=os.getpid(),
        )
        # OBS-04: 在请求线程里固化本次工作的 trace id（无上下文时新建一个），
        # 落进 run.meta 便于事后按 run 维度追溯；后续字段里的 last_trace_id
        # 记录「最近一次进入该 run 的工作单元（追问/恢复/计划推进）」的 trace。
        trace_id = tracing.ensure_trace_id()
        meta_patch: dict[str, Any] = {"trace_id": trace_id}
        if pace_mode is not None:
            meta_patch["pace_mode"] = pace_mode
        if plan_mode:
            meta_patch["plan_mode"] = True
            meta_patch["plan_approved"] = False
            meta_patch["plan_status"] = "planning"
        if meta_patch:
            self.db.update_run_meta(run_id, meta_patch)
            run = self.db.get_run(run_id) or run
        self.db.add_event(
            run_id,
            "run_created",
            f"任务已创建：{parsed.title}（{provider} · {model}）",
            data={
                "title": parsed.title,
                "provider": provider,
                "model": model,
                "workspace": str(workspace),
                "permission_mode": permission_mode,
                "pace_mode": pace_mode,
                "plan_mode": bool(plan_mode),
            },
            trace_id=trace_id,
        )
        return run

    @staticmethod
    def _run_trace_id(run: dict[str, Any]) -> str | None:
        """OBS-04: 取 run.meta 里固化过的 trace id（缺失/非法时返回 None，由调用方新建）。"""
        meta = run.get("meta") or {}
        return tracing.normalize_trace_id(meta.get("last_trace_id") or meta.get("trace_id"))

    def start_run(
        self,
        brief: TaskBrief | dict[str, Any],
        *,
        workspace_path: str | None = None,
        permission_mode: PermissionMode = "workspace_write",
        pace_mode: PaceMode | None = None,
        plan_mode: bool = False,
        background: bool = True,
        event_sink: EventSink | None = None,
        image_attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        run = self.create_run(
            brief,
            workspace_path=workspace_path,
            permission_mode=permission_mode,
            pace_mode=pace_mode,
            plan_mode=plan_mode,
        )
        run_id = run["id"]
        if background:
            self._spawn(run_id, resume=False, event_sink=event_sink, image_attachments=image_attachments)
            return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._acquire_run_slot_sync()
        try:
            self._execute_guarded(
                run_id,
                resume=False,
                event_sink=event_sink,
                image_attachments=image_attachments,
                trace_id=self._run_trace_id(run),
            )
        finally:
            self._release_run_slot()
        return self.get_run(run_id)

    def resume_run(
        self,
        run_id: str,
        *,
        background: bool = True,
        event_sink: EventSink | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        run = self._require_run(run_id)
        resume_note = (note or "").strip()
        if len(resume_note) > 4000:
            raise ServiceError("恢复说明不能超过 4000 个字符")
        with self._lock:
            if run["provider"] != self.settings.provider:
                raise ConflictError(
                    f"该运行由 {run['provider']} Provider 创建，当前配置为 {self.settings.provider}；"
                    "请使用相同的 Provider 配置后再恢复。"
                )
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("该运行仍在进行中，不能重复恢复")
            if run["status"] == "completed":
                raise ConflictError("该运行已经完成，可使用 followup 继续追问或追加任务")
            self.db.set_run_queued(run_id)
            # OBS-04: 本次恢复是新的工作单元，记录它自己的 trace（请求线程里解析）。
            trace_id = tracing.ensure_trace_id()
            self.db.update_run_meta(run_id, {"last_trace_id": trace_id})
            self.db.add_event(
                run_id,
                "run_resume_queued",
                "收到恢复请求，准备继续执行。",
                trace_id=trace_id,
            )
            if background:
                self._spawn(run_id, resume=True, event_sink=event_sink, note=resume_note, trace_id=trace_id)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._acquire_run_slot_sync()
        try:
            self._execute_guarded(run_id, resume=True, event_sink=event_sink, note=resume_note, trace_id=trace_id)
        finally:
            self._release_run_slot()
        return self.get_run(run_id)

    @staticmethod
    def _prepare_workspace_dir(raw_path: str) -> Path:
        cleaned = raw_path.strip()
        try:
            target = Path(cleaned).expanduser().resolve()
        except (OSError, ValueError) as exc:
            raise ServiceError(f"工作区路径不合法: {exc}") from exc
        if target.exists() and not target.is_dir():
            raise ServiceError(f"指定路径已存在且不是目录: {target}")
        if not target.exists():
            anchor = Path(target.anchor) if target.anchor else None
            if anchor is not None and not anchor.exists():
                raise ServiceError(f"工作区所在磁盘或根目录不存在: {anchor}")
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ServiceError(f"无法创建工作区目录 {target}: {exc}") from exc
        return target

    def set_workspace_path(self, run_id: str, workspace_path: str | None) -> dict[str, Any]:
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("运行进行中暂不支持切换工作区，请等待当前轮次结束或先停止")
            if workspace_path and workspace_path.strip():
                target = self._prepare_workspace_dir(workspace_path)
                kind = "本地目录"
            else:
                target = (self.settings.runs_dir / run_id / "workspace").resolve()
                target.mkdir(parents=True, exist_ok=True)
                kind = "隔离沙盒"
            updated = self.db.set_run_workspace(run_id, str(target))
            if updated is None:
                raise NotFoundError(f"未找到运行: {run_id}")
            self.db.add_event(
                run_id,
                "workspace_changed",
                f"工作区已切换为（{kind}）：{target}",
                data={"workspace_path": str(target), "kind": kind},
            )
            return self.get_run(run_id)

    def browse_workspace(self, path: str | None = None) -> dict[str, Any]:
        runs_root = self.settings.runs_dir.resolve()
        recent: list[str] = []
        for item in self.db.list_runs(limit=50):
            ws = str(item.get("workspace_path") or "").strip()
            if not ws:
                continue
            try:
                ws_path = Path(ws).resolve()
            except (OSError, ValueError):
                continue
            if ws_path.is_relative_to(runs_root):
                continue
            if ws not in recent:
                recent.append(ws)
            if len(recent) >= 8:
                break

        roots: list[str] = []
        if os.name == "nt":
            import string

            for letter in string.ascii_uppercase:
                drive = f"{letter}:\\"
                try:
                    if Path(drive).exists():
                        roots.append(drive)
                except OSError:
                    continue
        else:
            roots.append("/")

        raw = (path or "").strip()
        if not raw:
            cwd = str(Path.cwd().resolve())
            home = str(Path.home().resolve())
            return {
                "path": "",
                "exists": True,
                "is_dir": True,
                "parent": None,
                "dirs": [],
                "cwd": cwd,
                "home": home,
                "roots": roots,
                "recent": recent,
            }

        try:
            target = Path(raw).expanduser().resolve()
        except (OSError, ValueError) as exc:
            raise ServiceError(f"路径不合法: {exc}") from exc

        dirs: list[dict[str, str]] = []
        if target.is_dir():
            try:
                entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
                for entry in entries:
                    try:
                        if entry.is_dir() and not entry.name.startswith("."):
                            dirs.append({"name": entry.name, "path": str(entry)})
                            if len(dirs) >= 80:
                                break
                    except OSError:
                        continue
            except OSError:
                dirs = []
        parent = str(target.parent) if target.parent != target else None
        return {
            "path": str(target),
            "exists": target.exists(),
            "is_dir": target.is_dir(),
            "parent": parent,
            "dirs": dirs,
            "cwd": str(Path.cwd().resolve()),
            "home": str(Path.home().resolve()),
            "roots": roots,
            "recent": recent,
        }

    def set_permission_mode(self, run_id: str, permission_mode: PermissionMode) -> dict[str, Any]:
        if permission_mode not in {"read_only", "workspace_write", "full_access"}:
            raise ServiceError(f"不支持的权限模式: {permission_mode}")
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("运行进行中暂不支持切换权限，请等待当前轮次结束或先取消")
            updated = self.db.set_run_permission_mode(run_id, permission_mode)
            if updated is None:
                raise NotFoundError(f"未找到运行: {run_id}")
            label_map = {
                "read_only": "仅可查看",
                "workspace_write": "工作区内修改",
                "full_access": "完全权限",
            }
            self.db.add_event(
                run_id,
                "permission_changed",
                f"工作区权限已切换为：{label_map[permission_mode]}（{permission_mode}）",
                data={"permission_mode": permission_mode},
            )
            return updated

    def rename_run(self, run_id: str, title: str) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean or len(clean) > 120:
            raise ServiceError("会话名称需在 1 到 120 个字符之间")
        with self._lock:
            self._require_run(run_id)
            updated = self.db.rename_run(run_id, clean)
            if updated is None:
                raise NotFoundError(f"未找到运行: {run_id}")
            return updated

    def followup_run(
        self,
        run_id: str,
        message: str,
        *,
        permission_mode: PermissionMode | None = None,
        pace_mode: PaceMode | None = None,
        plan_mode: bool | None = None,
        background: bool = True,
        event_sink: EventSink | None = None,
        image_attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        run = self._require_run(run_id)
        if permission_mode is not None and permission_mode not in {"read_only", "workspace_write", "full_access"}:
            raise ServiceError(f"不支持的权限模式: {permission_mode}")
        if pace_mode is not None and pace_mode not in PACE_PRESETS:
            raise ServiceError(f"不支持的节奏模式: {pace_mode}")
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ServiceError("追问内容不能为空")
        if len(clean_msg) > 8000:
            raise ServiceError("追问内容不能超过 8000 个字符")
        with self._lock:
            if run["provider"] != self.settings.provider and not (
                run["provider"] == "demo" and self.settings.provider == "openai"
            ):
                raise ConflictError(
                    f"该运行由 {run['provider']} Provider 创建，当前配置为 {self.settings.provider}；"
                    "请使用相同的 Provider 配置后再追问。"
                )
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("该运行仍在进行中，请等待当前轮次完成后再发送追问")
            if permission_mode is not None and permission_mode != run.get("permission_mode"):
                self.db.set_run_permission_mode(run_id, permission_mode)
            # OBS-04: 追问是新的工作单元，trace 在请求线程里解析并写回 run.meta。
            trace_id = tracing.ensure_trace_id()
            meta_patch: dict[str, Any] = {"last_trace_id": trace_id}
            if pace_mode is not None:
                meta_patch["pace_mode"] = pace_mode
            if plan_mode is True:
                meta_patch["plan_mode"] = True
                meta_patch["plan_approved"] = False
                meta_patch["plan_status"] = "planning"
            elif plan_mode is False:
                meta_patch["plan_mode"] = False
            if meta_patch:
                self.db.update_run_meta(run_id, meta_patch)
            self.db.set_run_queued(run_id)
            # Old runs have no durable transcript yet: adopt whatever the legacy
            # reconstruction can see before appending the new turn.
            if not self.db.has_conversation_turns(run_id):
                self.db.seed_conversation_turns(run_id, list(run.get("conversation") or []))
            queued_event = self.db.add_event(
                run_id,
                "run_followup_queued",
                f"收到用户追问：{clean_msg[:140]}",
                data={"preview": clean_msg[:300], "message": clean_msg},
                trace_id=trace_id,
            )
            self.db.append_conversation_turn(
                run_id,
                role="user",
                kind="followup",
                content=clean_msg,
                ts=queued_event.get("ts"),
            )
            if background:
                self._spawn(
                    run_id,
                    resume=False,
                    event_sink=event_sink,
                    followup=clean_msg,
                    image_attachments=image_attachments,
                    trace_id=trace_id,
                )
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._acquire_run_slot_sync()
        try:
            self._execute_guarded(
                run_id,
                resume=False,
                event_sink=event_sink,
                followup=clean_msg,
                image_attachments=image_attachments,
                trace_id=trace_id,
            )
        finally:
            self._release_run_slot()
        return self.get_run(run_id)

    def steer_run(self, run_id: str, message: str) -> dict[str, Any]:
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ServiceError("纠偏指令不能为空")
        if len(clean_msg) > 8000:
            raise ServiceError("纠偏指令不能超过 8000 个字符")
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] not in {"queued", "running"}:
                raise ConflictError("仅运行中或排队中的任务支持实时纠偏")
            orch = self._orchestrators.get(run_id)
            if orch is None or not orch.push_steering(clean_msg):
                raise ConflictError("当前运行尚未进入执行循环，请稍候再试")
            ev = self.db.add_event(
                run_id,
                "steering_received",
                f"收到用户实时纠偏：{clean_msg[:140]}",
                data={"preview": clean_msg[:300], "message": clean_msg},
            )
            if not self.db.has_conversation_turns(run_id):
                self.db.seed_conversation_turns(run_id, list(run.get("conversation") or []))
            self.db.append_conversation_turn(
                run_id,
                role="user",
                kind="steering",
                content=clean_msg,
                ts=ev.get("ts"),
            )
        return {"ok": True, "run_id": run_id, "queued": True}

    def approve_plan(
        self,
        run_id: str,
        *,
        note: str = "",
        background: bool = True,
        event_sink: EventSink | None = None,
    ) -> dict[str, Any]:
        clean_note = (note or "").strip()
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] != "awaiting_plan":
                raise ConflictError("当前任务不处于待批准计划状态")
            if self._is_active(run_id):
                raise ConflictError("该运行已在执行中")
            self.db.update_run_meta(
                run_id,
                {
                    "plan_approved": True,
                    "plan_status": "approved",
                    "plan_approval_note": clean_note,
                    "last_trace_id": tracing.ensure_trace_id(),
                },
            )
            self.db.set_run_queued(run_id)
            ev = self.db.add_event(
                run_id,
                "plan_approved",
                "用户已批准执行计划，开始正式执行" + (f"（附注：{clean_note[:80]}）" if clean_note else ""),
                data={"note": clean_note},
            )
            if clean_note:
                self.db.append_conversation_turn(
                    run_id,
                    role="user",
                    kind="plan_approval",
                    content=clean_note,
                    ts=ev.get("ts"),
                )
            resume_note = "用户已批准你的执行计划，请严格按计划开始实施并交付。"
            if clean_note:
                resume_note += f"\n用户附加要求：{clean_note}"
            if background:
                self._spawn(run_id, resume=True, event_sink=event_sink, note=resume_note)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._execute_guarded(run_id, resume=True, event_sink=event_sink, note=resume_note)
        return self.get_run(run_id)

    def revise_plan(
        self,
        run_id: str,
        *,
        feedback: str,
        background: bool = True,
        event_sink: EventSink | None = None,
    ) -> dict[str, Any]:
        clean_fb = (feedback or "").strip()
        if not clean_fb:
            raise ServiceError("修改计划的反馈意见不能为空")
        if len(clean_fb) > 4000:
            raise ServiceError("反馈意见不能超过 4000 个字符")
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] != "awaiting_plan":
                raise ConflictError("当前任务不处于待批准计划状态")
            if self._is_active(run_id):
                raise ConflictError("该运行已在执行中")
            turn_trace = tracing.ensure_trace_id()
            self.db.update_run_meta(
                run_id,
                {
                    "plan_approved": False,
                    "plan_status": "revising",
                    "last_trace_id": turn_trace,
                },
            )
            self.db.set_run_queued(run_id)
            ev = self.db.add_event(
                run_id,
                "plan_revision_requested",
                f"用户要求修改计划：{clean_fb[:140]}",
                data={"feedback": clean_fb},
            )
            self.db.append_conversation_turn(
                run_id,
                role="user",
                kind="plan_revision",
                content=clean_fb,
                ts=ev.get("ts"),
            )
            if background:
                self._spawn(run_id, resume=False, event_sink=event_sink, followup=clean_fb, trace_id=turn_trace)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._execute_guarded(run_id, resume=False, event_sink=event_sink, followup=clean_fb, trace_id=turn_trace)
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._require_run(run_id)


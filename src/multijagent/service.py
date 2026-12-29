"""Application service used by the CLI and the dashboard API."""

from __future__ import annotations

import os
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from . import __version__
from .config import Settings
from .db import Database
from .models import TaskBrief
from .orchestrator import Orchestrator
from .pipeline import STAGES
from .providers import provider_model_label
from .providers.demo import DEMO_MODEL, is_demo_brief, load_demo_brief
from .storage import ArtifactStore
from .tools import DeploymentManager, TestRunner

EventSink = Callable[[dict[str, Any]], None]


class ServiceError(Exception):
    status_code = 400


class NotFoundError(ServiceError):
    status_code = 404


class ConflictError(ServiceError):
    status_code = 409


def _new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{uuid.uuid4().hex[:6]}"


class RunService:
    """Owns persistence, background execution, deployment and recovery."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.db_path)
        self.artifacts = ArtifactStore(self.db, settings.runs_dir)
        self.test_runner = TestRunner(self.artifacts, settings.runs_dir)
        self.deployment_manager = DeploymentManager(settings, self.artifacts)
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.RLock()

    # --------------------------------------------------------------- metadata
    @property
    def provider_name(self) -> str:
        return self.settings.provider

    @property
    def model_label(self) -> str:
        return provider_model_label(self.settings)

    def demo_brief(self) -> TaskBrief:
        return load_demo_brief()

    def validate_brief(self, brief: TaskBrief | dict[str, Any]) -> TaskBrief:
        if isinstance(brief, TaskBrief):
            parsed = brief
        elif isinstance(brief, dict):
            try:
                parsed = TaskBrief.model_validate(brief)
            except Exception as exc:  # Pydantic ValidationError
                raise ServiceError(f"需求输入不合法：{exc}") from exc
        else:
            raise ServiceError("需求输入必须是对象")
        if self.settings.provider == "demo" and not is_demo_brief(parsed):
            raise ServiceError(
                "演示 Provider 仅支持内置示例任务「DeskFlow 内部 IT 服务台」。"
                "请使用界面预置示例，或在 .env 中配置 MULTIJ_PROVIDER=openai 与相应模型后运行自定义需求。"
            )
        return parsed

    # ------------------------------------------------------------- operations
    def recover_interrupted(self) -> int:
        """Mark runs owned by a previous dashboard process as interrupted."""
        return self.db.recover_interrupted()

    def create_run(self, brief: TaskBrief | dict[str, Any]) -> dict[str, Any]:
        parsed = self.validate_brief(brief)
        run_id = _new_run_id()
        run_dir = (self.settings.runs_dir / run_id).resolve()
        workspace = run_dir / "workspace"
        runtime = run_dir / "runtime"
        workspace.mkdir(parents=True, exist_ok=True)
        runtime.mkdir(parents=True, exist_ok=True)
        provider = "demo" if self.settings.provider == "demo" else "openai"
        model = DEMO_MODEL if provider == "demo" else self.settings.model
        run = self.db.create_run(
            run_id=run_id,
            brief=parsed,
            provider=provider,
            model=model,
            workspace_path=str(workspace),
        )
        self.db.add_event(
            run_id,
            "run_created",
            f"运行已创建：{parsed.title}（{provider} · {model}）",
            data={"title": parsed.title, "provider": provider, "model": model},
        )
        return run

    def start_run(
        self,
        brief: TaskBrief | dict[str, Any],
        *,
        background: bool = True,
        event_sink: EventSink | None = None,
    ) -> dict[str, Any]:
        run = self.create_run(brief)
        run_id = run["id"]
        if background:
            self._spawn(run_id, resume=False, event_sink=event_sink)
            return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._execute_guarded(run_id, resume=False, event_sink=event_sink)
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
                raise ConflictError("该运行已经完成，无需恢复")
            self.db.set_run_queued(run_id)
            self.db.add_event(run_id, "run_resume_queued", "收到恢复请求，准备从最早的未完成阶段继续。")
            if background:
                self._spawn(run_id, resume=True, event_sink=event_sink, note=resume_note)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._execute_guarded(run_id, resume=True, event_sink=event_sink, note=resume_note)
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._require_run(run_id)

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Request cooperative cancellation of a queued/running delivery."""
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] not in {"queued", "running"}:
                raise ConflictError("只有排队中或运行中的交付可以取消")
            if not self.db.request_cancel(run_id):
                raise ConflictError("该运行已经结束，无法取消")
            self.db.add_event(
                run_id,
                "run_cancel_requested",
                "已收到取消请求：将在当前模型调用或工具执行结束后安全停止。",
            )
            if not self._is_active(run_id) and not self.db.worker_alive(run_id):
                # A record left in running/queued state without a worker in this process.
                self.db.cancel_active_stage(run_id, "运行已取消")
                self.db.finish_run(run_id, "cancelled", error="运行已取消（无活动工作线程）")
                self.db.add_event(run_id, "run_cancelled", "运行已取消。")
            return self.get_run(run_id)

    def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.db.list_runs(limit=limit)

    def get_artifact(self, artifact_id: int) -> dict[str, Any]:
        record = self.artifacts.read_by_id(artifact_id)
        if record is None:
            raise NotFoundError(f"产物不存在: {artifact_id}")
        return record

    def stop_run(self, run_id: str) -> dict[str, Any]:
        self._require_run(run_id)
        record = self.deployment_manager.stop(run_id)
        if record is None:
            raise NotFoundError("该运行没有正在托管的本地部署")
        return record

    def wait_for_thread(self, run_id: str, timeout: float | None = None) -> dict[str, Any] | None:
        thread = self._threads.get(run_id)
        if thread is not None:
            thread.join(timeout)
        return self.db.get_run(run_id)

    def _require_run(self, run_id: str) -> dict[str, Any]:
        run = self.db.get_run(run_id)
        if run is None:
            raise NotFoundError(f"运行不存在: {run_id}")
        return run

    # --------------------------------------------------------------- execution
    def _is_active(self, run_id: str) -> bool:
        thread = self._threads.get(run_id)
        return bool(thread is not None and thread.is_alive())

    def _spawn(self, run_id: str, *, resume: bool, event_sink: EventSink | None, note: str = "") -> None:
        def target() -> None:
            try:
                self._execute_guarded(run_id, resume=resume, event_sink=event_sink, note=note)
            finally:
                with self._lock:
                    current = self._threads.get(run_id)
                    if current is threading.current_thread():
                        self._threads.pop(run_id, None)

        thread = threading.Thread(target=target, name=f"multi-jagent-{run_id}", daemon=True)
        with self._lock:
            self.db.set_worker_pid(run_id, os.getpid())
            self._threads[run_id] = thread
        thread.start()

    def _execute_guarded(
        self, run_id: str, *, resume: bool, event_sink: EventSink | None, note: str = ""
    ) -> None:
        try:
            orchestrator = Orchestrator(
                self.settings,
                self.db,
                self.artifacts,
                test_runner=self.test_runner,
                deployment_manager=self.deployment_manager,
                event_sink=event_sink,
            )
            orchestrator.run(run_id, resume=resume, resume_note=note)
        except Exception as exc:  # noqa: BLE001 - final safety net before a worker thread exits
            run = self.db.get_run(run_id)
            if run is not None and run["status"] not in {"completed", "failed"}:
                message = f"编排器异常：{type(exc).__name__}: {exc}"[:2000]
                try:
                    self.db.finish_run(run_id, "failed", error=message)
                    event = self.db.add_event(run_id, "run_failed", f"运行失败：{message}")
                    if event_sink is not None:
                        try:
                            event_sink(event)
                        except Exception:  # noqa: BLE001
                            pass
                except Exception:  # noqa: BLE001 - last-resort persistence failure
                    pass

    # ------------------------------------------------------------------- views
    def meta(self) -> dict[str, Any]:
        return {
            "app": "Multi-JAgent",
            "version": __version__,
            "provider": self.settings.public_dict(),
            "demo_brief": self.demo_brief().model_dump(),
            "stages": [
                {
                    "id": stage.id,
                    "order": stage.order,
                    "name": stage.name,
                    "english_name": stage.english_name,
                    "agent_name": stage.agent_name,
                    "agent_id": f"{stage.id}-agent",
                    "monogram": stage.monogram,
                    "mission": stage.mission,
                    "tools": list(stage.tools),
                    "deliverables": list(stage.required_artifacts) + list(stage.required_files),
                    "accent": stage.accent,
                }
                for stage in STAGES
            ],
            "stats": self.public_stats(),
        }

    def public_stats(self) -> dict[str, Any]:
        runs = self.db.list_runs(limit=1000)
        total = len(runs)
        completed = sum(1 for run in runs if run["status"] == "completed")
        failed = sum(1 for run in runs if run["status"] == "failed")
        artifacts = sum(int(run.get("artifact_count") or 0) for run in runs)
        return {
            "runs": total,
            "completed": completed,
            "failed": failed,
            "active": sum(1 for run in runs if run["status"] in {"queued", "running"}),
            "success_rate": round(completed / total * 100, 1) if total else 0.0,
            "artifacts": artifacts,
            "input_tokens": sum(int(run.get("input_tokens") or 0) for run in runs),
            "output_tokens": sum(int(run.get("output_tokens") or 0) for run in runs),
        }

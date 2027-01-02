"""Attachments, concurrency queue, worker spawning, execution loop, and stats."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import threading
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from .. import __version__, tracing
from ..subagents import BUILTIN_PROFILES, SubAgentOrchestrator
from ..subagents.harness import AgentHarness
from .stream_hub import STARTER_GOALS, EventSink, NotFoundError, ServiceError


class ExecutionServiceMixin:
    def save_attachment(self, *, filename: str, content_base64: str, mime_type: str = "") -> dict[str, Any]:
        raw_b64 = (content_base64 or "").strip()
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"附件 Base64 解码失败: {exc}") from exc
        if len(raw_bytes) > 8 * 1024 * 1024:
            raise ServiceError("单个附件不能超过 8 MB")
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename or "upload.bin").name).strip("._") or "upload.bin"
        att_id = f"att-{uuid.uuid4().hex[:10]}"
        uploads_dir = (self.settings.data_dir / "uploads").resolve()
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = uploads_dir / f"{att_id}_{safe_name}"
        dest.write_bytes(raw_bytes)

        guessed = mime_type.strip() or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        is_image = guessed.startswith("image/")
        is_text = (not is_image) and (b"\x00" not in raw_bytes[:4096])
        text_preview = raw_bytes.decode("utf-8", errors="replace")[:12_000] if is_text else ""
        kind = "image" if is_image else ("text" if is_text else "binary")
        meta = {
            "id": att_id,
            "name": safe_name,
            "mime_type": guessed,
            "size": len(raw_bytes),
            "kind": kind,
            "path": str(dest),
            "text_preview": text_preview,
        }
        (uploads_dir / f"{att_id}.meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return meta

    def format_attachments_note(self, attachment_ids: list[str]) -> str:
        if not attachment_ids:
            return ""
        uploads_dir = (self.settings.data_dir / "uploads").resolve()
        blocks: list[str] = []
        for aid in attachment_ids[:8]:
            meta_file = uploads_dir / f"{re.sub(r'[^A-Za-z0-9_-]', '', aid)}.meta.json"
            if not meta_file.is_file():
                continue
            try:
                m = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if m.get("kind") == "text" and m.get("text_preview"):
                blocks.append(f"### 附件 `{m['name']}` ({m['size']} B, 本地路径: `{m['path']}`)\n```\n{m['text_preview']}\n```")
            else:
                blocks.append(f"### 附件 `{m['name']}` ({m['mime_type']}, {m['size']} B, 本地路径: `{m['path']}`)")
        return ("\n\n【用户附加文件】\n" + "\n\n".join(blocks)) if blocks else ""

    def load_image_attachments(self, attachment_ids: list[str]) -> list[dict[str, str]]:
        if not attachment_ids:
            return []
        uploads_dir = (self.settings.data_dir / "uploads").resolve()
        images: list[dict[str, str]] = []
        for aid in attachment_ids[:4]:
            meta_file = uploads_dir / f"{re.sub(r'[^A-Za-z0-9_-]', '', aid)}.meta.json"
            if not meta_file.is_file():
                continue
            try:
                m = json.loads(meta_file.read_text(encoding="utf-8"))
                if m.get("kind") != "image":
                    continue
                img_path = Path(str(m.get("path") or ""))
                if not img_path.is_file() or img_path.stat().st_size > 4 * 1024 * 1024:
                    continue
                b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                mime = str(m.get("mime_type") or "image/png")
                images.append({"name": str(m.get("name") or "image.png"), "mime_type": mime, "data_url": f"data:{mime};base64,{b64}"})
            except (OSError, ValueError):
                continue
        return images

    def update_runtime_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        overrides: dict[str, Any] = {}
        if "planner_model" in updates and updates["planner_model"] is not None:
            overrides["planner_model"] = str(updates["planner_model"]).strip()
        if "fast_model" in updates and updates["fast_model"] is not None:
            overrides["fast_model"] = str(updates["fast_model"]).strip()
        if "max_cost_usd" in updates and updates["max_cost_usd"] is not None:
            overrides["max_cost_usd"] = max(0.0, float(updates["max_cost_usd"]))
        if "require_approval" in updates and updates["require_approval"] is not None:
            overrides["require_approval"] = bool(updates["require_approval"])
        if "allow_shell" in updates and updates["allow_shell"] is not None:
            overrides["allow_shell"] = bool(updates["allow_shell"])
        if "sandbox_mode" in updates and updates["sandbox_mode"] is not None:
            mode = str(updates["sandbox_mode"]).strip().lower()
            if mode not in {"process", "docker"}:
                raise ServiceError("sandbox_mode 仅支持 process 或 docker")
            overrides["sandbox_mode"] = mode
        if "allowed_domains" in updates and updates["allowed_domains"] is not None:
            raw_domains = updates["allowed_domains"]
            if isinstance(raw_domains, str):
                overrides["allowed_domains"] = tuple(d.strip().lower() for d in raw_domains.split(",") if d.strip())
            elif isinstance(raw_domains, list):
                overrides["allowed_domains"] = tuple(str(d).strip().lower() for d in raw_domains if str(d).strip())
        if overrides:
            self.settings = self.settings.with_overrides(**overrides)
        return self.settings.public_dict()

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

    def _acquire_run_slot_sync(self) -> None:
        """Admission for the synchronous (background=False) path: wait, then fail loudly."""
        slots = getattr(self, "_run_slots", None)
        if slots is None:
            return
        timeout = float(getattr(self.settings, "run_queue_timeout_seconds", 30) or 30)
        if slots.acquire(timeout=max(0.0, timeout)):
            return
        max_runs = max(1, int(getattr(self.settings, "max_concurrent_runs", 4) or 4))
        raise ServiceError(
            f"并发执行槽位已满（上限 {max_runs}），等待 {int(timeout)} 秒仍未获得槽位；"
            "请稍后重试，或改用后台模式排队执行。"
        )

    def _release_run_slot(self) -> None:
        """Release one global execution slot and let the next queued run start."""
        slots = getattr(self, "_run_slots", None)
        if slots is None:
            return
        try:
            slots.release()
        except ValueError:
            pass
        self._drain_pending()

    def _drop_pending_run(self, run_id: str) -> bool:
        """Remove a run that is still waiting for a slot (called from cancel paths)."""
        pending = getattr(self, "_pending_runs", None)
        if pending is None:
            return False
        removed = False
        with self._lock:
            kept: deque[tuple[str, dict[str, Any]]] = deque()
            for item in pending:
                if item[0] == run_id:
                    removed = True
                    continue
                kept.append(item)
            self._pending_runs = kept
        return removed

    def inc_sse_connections(self) -> int:
        """Track live SSE subscribers for the /api/metrics gauge (process-local)."""
        with self._lock:
            self._sse_connections = int(getattr(self, "_sse_connections", 0)) + 1
            return self._sse_connections

    def dec_sse_connections(self) -> int:
        """Release one SSE subscriber slot (never goes negative)."""
        with self._lock:
            self._sse_connections = max(0, int(getattr(self, "_sse_connections", 0)) - 1)
            return self._sse_connections

    def pending_run_ids(self) -> list[str]:
        """Run IDs currently waiting for a global execution slot (oldest first)."""
        pending = getattr(self, "_pending_runs", None)
        if pending is None:
            return []
        with self._lock:
            return [item[0] for item in pending]

    def _drain_pending(self) -> None:
        """Start as many queued runs as free slots allow."""
        slots = getattr(self, "_run_slots", None)
        pending = getattr(self, "_pending_runs", None)
        if slots is None or pending is None:
            return
        with self._lock:
            while pending:
                if not slots.acquire(blocking=False):
                    break
                pending_run_id, kwargs = pending.popleft()
                try:
                    self._start_thread(pending_run_id, **kwargs)
                except Exception:  # noqa: BLE001
                    slots.release()

    def _spawn(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        """Admit a background run: start it now if a global slot is free, else queue it."""
        # OBS-04: trace id 必须在**调用方线程**（请求线程）里固化后随 kwargs 带进后台
        # 线程；排队后由 _drain_pending 从 worker 线程启动时也能拿到同一个 trace。
        resolved_trace_id = trace_id or tracing.ensure_trace_id()
        kwargs: dict[str, Any] = {
            "resume": resume,
            "event_sink": event_sink,
            "note": note,
            "followup": followup,
            "image_attachments": image_attachments,
            "trace_id": resolved_trace_id,
        }
        slots = getattr(self, "_run_slots", None)
        pending = getattr(self, "_pending_runs", None)
        if slots is None or pending is None:
            # Defensive: a service built without __init__ runs unpaced.
            self._start_thread(run_id, **kwargs)
            return
        with self._lock:
            if slots.acquire(blocking=False):
                self._start_thread(run_id, **kwargs)
                return
            pending.append((run_id, kwargs))
            position = len(pending)
        event: dict[str, Any] | None = None
        try:
            max_runs = max(1, int(getattr(self.settings, "max_concurrent_runs", 4) or 4))
            event = self.db.add_event(
                run_id,
                "run_queued_for_slot",
                "已并发达上限，排队等待执行槽位。",
                data={"position": position, "max_concurrent_runs": max_runs},
                trace_id=resolved_trace_id,
            )
        except Exception:  # noqa: BLE001
            event = None
        if event_sink is not None and event is not None:
            try:
                event_sink(event)
            except Exception:  # noqa: BLE001
                pass

    def _start_thread(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        def target() -> None:
            # OBS-04: 裸 threading.Thread 不会继承 contextvars，必须显式进入 trace
            # 上下文；否则后台线程里 db.add_event 记的事件会丢 trace_id。
            # 线程内再派生的工作（子代理工具调用等）处于同一上下文，天然可继承。
            with tracing.trace_context(trace_id):
                try:
                    self._execute_guarded(
                        run_id,
                        resume=resume,
                        event_sink=event_sink,
                        note=note,
                        followup=followup,
                        image_attachments=image_attachments,
                        trace_id=trace_id,
                    )
                finally:
                    with self._lock:
                        current = self._threads.get(run_id)
                        if current is threading.current_thread():
                            self._threads.pop(run_id, None)
                    self._release_run_slot()

        thread = threading.Thread(target=target, name=f"multi-jagent-{run_id}", daemon=True)
        with self._lock:
            self.db.set_worker_pid(run_id, os.getpid())
            self._threads[run_id] = thread
        thread.start()

    def _execute_guarded(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        """OBS-04: 任何执行路径（后台线程 / background=False 同步）都先绑定 run 级 trace。

        ``trace_id=None`` 时复用调用方线程已绑定的 trace（HTTP 请求线程由中间件绑定），
        没有则新建，保证整个 run 期间 ``db.add_event`` 记到的事件带同一个 trace_id。
        """
        with tracing.trace_context(trace_id):
            self._execute_guarded_inner(
                run_id,
                resume=resume,
                event_sink=event_sink,
                note=note,
                followup=followup,
                image_attachments=image_attachments,
            )

    def _execute_guarded_inner(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
    ) -> None:
        try:
            sub_orch = SubAgentOrchestrator(
                self.settings,
                self.db,
                self.artifacts,
                test_runner=self.test_runner,
                deployment_manager=self.deployment_manager,
                event_sink=event_sink,
                live_sink=lambda payload: self.publish_live(run_id, payload),
            )
            with self._lock:
                self._orchestrators[run_id] = sub_orch
            try:
                sub_orch.run(
                    run_id,
                    resume=resume,
                    resume_note=note,
                    followup_message=followup,
                    image_attachments=image_attachments,
                )
            finally:
                with self._lock:
                    self._orchestrators.pop(run_id, None)
                self._live_hub.clear(run_id)
        except Exception as exc:  # noqa: BLE001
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
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------------- views
    def meta(self) -> dict[str, Any]:
        return {
            "app": "Multi-JAgent",
            "version": __version__,
            "provider": self.settings.public_dict(),
            "subagent_profiles": [profile.to_public_dict() for profile in BUILTIN_PROFILES.values()],
            "starter_goals": STARTER_GOALS,
            "stats": self.public_stats(),
            "harness": AgentHarness.policy_summary(),
        }

    def public_stats(self) -> dict[str, Any]:
        runs = self.db.list_runs(limit=1000)
        total = len(runs)
        completed = sum(1 for run in runs if run["status"] == "completed")
        failed = sum(1 for run in runs if run["status"] == "failed")
        artifacts = sum(int(run.get("artifact_count") or 0) for run in runs)
        subagents = sum(int(run.get("subagent_count") or 0) for run in runs)
        return {
            "runs": total,
            "completed": completed,
            "failed": failed,
            "active": sum(1 for run in runs if run["status"] in {"queued", "running"}),
            "success_rate": round(completed / total * 100, 1) if total else 0.0,
            "artifacts": artifacts,
            "subagents": subagents,
            "input_tokens": sum(int(run.get("input_tokens") or 0) for run in runs),
            "output_tokens": sum(int(run.get("output_tokens") or 0) for run in runs),
        }

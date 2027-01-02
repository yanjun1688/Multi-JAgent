"""Run lifecycle, subagents, files, checkpoints, approvals, and SSE routes."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from ..export import build_run_export
from ..models import TaskBrief
from ..service import STARTER_GOALS, RunService, ServiceError
from .schemas import (
    ApprovalDecisionRequest,
    AttachmentUploadRequest,
    CreateRunRequest,
    FollowUpRequest,
    PermissionUpdateRequest,
    PlanApproveRequest,
    PlanReviseRequest,
    RenameRunRequest,
    ResumeRequest,
    SteerRequest,
    WorkspaceUpdateRequest,
)


def register_run_routes(app: FastAPI, service: RunService) -> None:
    @app.get("/api/runs", tags=["runs"])
    def list_runs(limit: int = Query(default=60, ge=1, le=500)) -> list[dict[str, Any]]:
        return service.list_runs(limit=limit)

    @app.post("/api/runs", status_code=201, tags=["runs"])
    def create_run(request: CreateRunRequest) -> dict[str, Any]:
        if request.brief is not None:
            brief = request.brief
        elif request.goal and request.goal.strip():
            goal_text = request.goal.strip()
            title = (request.title or goal_text.splitlines()[0][:60]).strip()
            if len(title) < 2:
                title = "新对话任务"
            if len(goal_text) < 10:
                goal_text = goal_text + "（请完成任务并给出清晰可交付的结果）"
            att_note = service.format_attachments_note(request.attachment_ids)
            if att_note:
                goal_text = goal_text + att_note
            brief = TaskBrief(title=title, description=goal_text)
        else:
            brief = TaskBrief.model_validate(STARTER_GOALS[0]["brief"])
        try:
            images = service.load_image_attachments(request.attachment_ids)
            return service.start_run(
                brief,
                workspace_path=request.workspace_path,
                permission_mode=request.permission_mode,
                pace_mode=request.pace_mode,
                plan_mode=request.plan_mode,
                background=True,
                image_attachments=images,
            )
        except ServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"无法启动运行: {type(exc).__name__}: {exc}") from exc

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run(run_id: str) -> dict[str, Any]:
        return service.get_run(run_id)

    @app.post("/api/runs/{run_id}/followup", tags=["runs"])
    def followup_run(run_id: str, request: FollowUpRequest) -> dict[str, Any]:
        msg = request.message + service.format_attachments_note(request.attachment_ids)
        images = service.load_image_attachments(request.attachment_ids)
        return service.followup_run(
            run_id,
            msg,
            permission_mode=request.permission_mode,
            pace_mode=request.pace_mode,
            plan_mode=request.plan_mode,
            background=True,
            image_attachments=images,
        )

    @app.post("/api/runs/{run_id}/steer", tags=["runs"])
    def steer_run(run_id: str, request: SteerRequest) -> dict[str, Any]:
        return service.steer_run(run_id, request.message)

    @app.post("/api/runs/{run_id}/plan/approve", tags=["runs"])
    def approve_plan(run_id: str, request: PlanApproveRequest) -> dict[str, Any]:
        return service.approve_plan(run_id, note=request.note, background=True)

    @app.post("/api/runs/{run_id}/plan/revise", tags=["runs"])
    def revise_plan(run_id: str, request: PlanReviseRequest) -> dict[str, Any]:
        return service.revise_plan(run_id, feedback=request.feedback, background=True)

    @app.patch("/api/runs/{run_id}/permission", tags=["runs"])
    def update_run_permission(run_id: str, request: PermissionUpdateRequest) -> dict[str, Any]:
        return service.set_permission_mode(run_id, request.permission_mode)

    @app.patch("/api/runs/{run_id}/workspace", tags=["runs"])
    def update_run_workspace(run_id: str, request: WorkspaceUpdateRequest) -> dict[str, Any]:
        return service.set_workspace_path(run_id, request.workspace_path)

    @app.patch("/api/runs/{run_id}", tags=["runs"])
    def rename_run(run_id: str, request: RenameRunRequest) -> dict[str, Any]:
        return service.rename_run(run_id, request.title)

    @app.get("/api/runs/{run_id}/files", tags=["files"])
    def list_run_files(run_id: str) -> list[dict[str, Any]]:
        return service.list_workspace_files(run_id)

    @app.get("/api/runs/{run_id}/files/content", tags=["files"])
    def read_run_file(run_id: str, path: str = Query(min_length=1, max_length=500)) -> dict[str, Any]:
        return service.read_workspace_file(run_id, path)

    @app.get("/api/runs/{run_id}/context-snapshots/{step}", tags=["runs"])
    def get_context_snapshot(run_id: str, step: int) -> dict[str, Any]:
        if step < 1:
            raise HTTPException(status_code=400, detail="step 必须 >= 1")
        return service.get_context_snapshot(run_id, step)

    @app.get("/api/runs/{run_id}/checkpoints", tags=["runs"])
    def list_checkpoints(run_id: str) -> list[dict[str, Any]]:
        return service.list_checkpoints(run_id)

    @app.post("/api/runs/{run_id}/checkpoints/{cp_id}/rollback", tags=["runs"])
    def rollback_checkpoint(run_id: str, cp_id: str) -> dict[str, Any]:
        return service.rollback_checkpoint(run_id, cp_id)

    @app.get("/api/runs/{run_id}/approvals", tags=["runs"])
    def list_approvals(run_id: str) -> list[dict[str, Any]]:
        return service.list_pending_approvals(run_id)

    @app.post("/api/runs/{run_id}/approvals/{approval_id}", tags=["runs"])
    def resolve_approval(run_id: str, approval_id: str, request: ApprovalDecisionRequest) -> dict[str, Any]:
        return service.resolve_approval(run_id, approval_id, request.decision, comment=request.comment)

    @app.post("/api/attachments", status_code=201, tags=["files"])
    def upload_attachment(request: AttachmentUploadRequest) -> dict[str, Any]:
        return service.save_attachment(
            filename=request.filename,
            content_base64=request.content_base64,
            mime_type=request.mime_type,
        )

    @app.get("/api/runs/{run_id}/git", tags=["files"])
    def get_run_git(run_id: str) -> dict[str, Any]:
        return service.get_run_git_info(run_id)

    @app.get("/api/runs/{run_id}/rules", tags=["files"])
    def get_run_rules(run_id: str) -> dict[str, Any]:
        return service.get_run_rules(run_id)

    @app.get("/api/runs/{run_id}/tasks", tags=["files"])
    def list_run_tasks(run_id: str) -> list[dict[str, Any]]:
        """防虚报第一层：返回本 run 的结构化任务账本（run_tasks）。"""
        return service.list_run_tasks(run_id)

    @app.get("/api/runs/{run_id}/subagents", tags=["subagents"])
    def list_subagents(run_id: str) -> list[dict[str, Any]]:
        return service.list_subagents(run_id)

    @app.get("/api/runs/{run_id}/subagents/{subagent_id}", tags=["subagents"])
    def get_subagent(run_id: str, subagent_id: str) -> dict[str, Any]:
        return service.get_subagent(run_id, subagent_id)

    @app.post("/api/runs/{run_id}/subagents/{subagent_id}/cancel", tags=["subagents"])
    def cancel_subagent(run_id: str, subagent_id: str) -> dict[str, Any]:
        return service.cancel_subagent(run_id, subagent_id)

    @app.post("/api/runs/{run_id}/resume", tags=["runs"])
    def resume_run(run_id: str, request: ResumeRequest | None = None) -> dict[str, Any]:
        note = request.note if request is not None else None
        return service.resume_run(run_id, background=True, note=note)

    @app.post("/api/runs/{run_id}/cancel", tags=["runs"])
    def cancel_run(run_id: str) -> dict[str, Any]:
        return service.cancel_run(run_id)

    @app.delete("/api/runs/{run_id}", tags=["runs"])
    def delete_run(run_id: str) -> dict[str, Any]:
        return service.delete_run(run_id)

    @app.post("/api/runs/{run_id}/stop", tags=["runs"])
    def stop_run(run_id: str) -> dict[str, Any]:
        return service.stop_run(run_id)

    @app.get("/api/runs/{run_id}/export", tags=["runs"])
    def export_run(run_id: str) -> Response:
        try:
            data, filename = build_run_export(service.db, service.settings.runs_dir, run_id)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="运行不存在或运行目录缺失") from exc
        except ValueError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/runs/{run_id}/events/stream", tags=["runs"])
    async def stream_run_events(run_id: str, request: Request, after: int = Query(default=0, ge=0)) -> StreamingResponse:
        """Server-Sent Events for near-real-time UI updates (with polling fallback)."""
        service.get_run(run_id)
        terminal_statuses = {"completed", "failed", "interrupted", "cancelled"}

        async def _event_stream() -> Any:
            last_event_id = request.headers.get("last-event-id", "").strip()
            last_id = int(last_event_id) if (after == 0 and last_event_id.isdigit()) else after
            last_live_seq = 0
            last_keepalive = time.monotonic()
            zombie_since: float | None = None
            retry_ms = int(getattr(service.settings, "sse_retry_ms", 2000))
            heartbeat_seconds = int(getattr(service.settings, "sse_heartbeat_seconds", 10))
            poll_running = float(getattr(service.settings, "sse_poll_running_ms", 150)) / 1000.0
            poll_idle = float(getattr(service.settings, "sse_poll_idle_ms", 450)) / 1000.0
            snapshot_fn = getattr(service.db, "get_stream_snapshot", None)
            yield f"retry: {retry_ms}\n\n"
            while True:
                try:
                    if snapshot_fn is not None:
                        snapshot = snapshot_fn(run_id, last_id, limit=500)
                        events = list(snapshot.get("events") or [])
                        lifecycle = snapshot.get("lifecycle")
                    else:
                        events = service.db.get_events_after(run_id, last_id, limit=500)
                        lifecycle = service.db.get_run_lifecycle(run_id)
                    live_deltas = service.get_live_after(run_id, last_live_seq)
                except Exception as exc:  # noqa: BLE001
                    payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
                    yield f"event: stream_error\ndata: {payload}\n\n"
                    return
                for delta in live_deltas:
                    last_live_seq = max(last_live_seq, int(delta.get("seq") or 0))
                    yield f"event: live_delta\ndata: {json.dumps(delta, ensure_ascii=False)}\n\n"
                for event in events:
                    last_id = max(last_id, int(event["id"]))
                    yield f"id: {last_id}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if events or live_deltas:
                    zombie_since = None
                if lifecycle is None:
                    payload = json.dumps({"status": "missing"}, ensure_ascii=False)
                    yield f"event: stream_end\ndata: {payload}\n\n"
                    return
                if lifecycle["status"] in terminal_statuses and not events and not live_deltas:
                    payload = json.dumps({"status": lifecycle["status"]}, ensure_ascii=False)
                    yield f"event: stream_end\ndata: {payload}\n\n"
                    return
                if lifecycle["status"] in {"queued", "running"} and not events and not live_deltas:
                    if not service.db.worker_alive(run_id):
                        now_m = time.monotonic()
                        if zombie_since is None:
                            zombie_since = now_m
                        elif now_m - zombie_since >= 15.0:
                            payload = json.dumps({"status": "stalled", "reason": "worker_dead"}, ensure_ascii=False)
                            yield f"event: stream_end\ndata: {payload}\n\n"
                            return
                    else:
                        zombie_since = None
                if await request.is_disconnected():
                    return
                if time.monotonic() - last_keepalive > heartbeat_seconds:
                    yield ": keep-alive\n\n"
                    last_keepalive = time.monotonic()
                is_running = bool(live_deltas) or (lifecycle is not None and lifecycle["status"] == "running")
                await asyncio.sleep(poll_running if is_running else poll_idle)

        async def event_source() -> Any:
            service.inc_sse_connections()
            try:
                async for chunk in _event_stream():
                    yield chunk
            finally:
                service.dec_sse_connections()

        return StreamingResponse(
            event_source(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    @app.get("/api/artifacts/{artifact_id}", tags=["artifacts"])
    def get_artifact(artifact_id: int) -> dict[str, Any]:
        record = service.get_artifact(artifact_id)
        record.pop("path", None)
        return record

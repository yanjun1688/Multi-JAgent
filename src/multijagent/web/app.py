"""FastAPI control plane for the Multi-JAgent delivery dashboard."""

from __future__ import annotations

import asyncio
import hmac
import json
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Response as FastAPIResponse
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import __version__
from ..config import Settings, load_settings
from ..export import build_run_export
from ..models import TaskBrief
from ..service import RunService, ServiceError

WEB_DIR = Path(__file__).resolve().parent / "static"
AUTH_COOKIE = "multij_access"
PUBLIC_API_PATHS = {"/api/health", "/api/ready", "/api/auth/login", "/api/auth/status"}


class CreateRunRequest(BaseModel):
    brief: TaskBrief | None = None


class AuthRequest(BaseModel):
    token: str = Field(min_length=1, max_length=1024)


class ResumeRequest(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


def create_app(settings: Settings | None = None, service: RunService | None = None) -> FastAPI:
    settings = settings or load_settings()
    owns_service = service is None
    service = service or RunService(settings)
    if owns_service:
        # This dashboard process is now the sole owner of queued/running work.
        service.recover_interrupted()

    app = FastAPI(
        title="Multi-JAgent Control Plane",
        version=__version__,
        description="多 Agent DevOps 交付流水线的运行、产物与审计 API。",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.service = service
    app.state.settings = settings

    @app.middleware("http")
    async def hardened_headers(request: Request, call_next: Any) -> Response:
        path = request.url.path
        authorized = True
        if settings.access_token and path.startswith("/api/") and path not in PUBLIC_API_PATHS:
            supplied = ""
            header = request.headers.get("authorization", "")
            if header.lower().startswith("bearer "):
                supplied = header[7:].strip()
            if not supplied:
                supplied = request.cookies.get(AUTH_COOKIE, "")
            authorized = bool(supplied) and hmac.compare_digest(supplied, settings.access_token)
        if authorized:
            response: Response = await call_next(request)
        else:
            response = JSONResponse(
                status_code=401,
                content={
                    "detail": "需要访问令牌：请先登录控制台，或使用 Authorization: Bearer <MULTIJ_ACCESS_TOKEN>"
                },
            )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Any, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "multijagent", "version": __version__}

    @app.get("/api/auth/status", tags=["auth"])
    def auth_status(request: Request) -> dict[str, Any]:
        if not settings.access_token:
            return {"required": False, "authenticated": True}
        supplied = ""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            supplied = header[7:].strip()
        if not supplied:
            supplied = request.cookies.get(AUTH_COOKIE, "")
        return {
            "required": True,
            "authenticated": bool(supplied) and hmac.compare_digest(supplied, settings.access_token),
        }

    @app.post("/api/auth/login", tags=["auth"])
    def auth_login(payload: AuthRequest, response: FastAPIResponse) -> dict[str, Any]:
        if not settings.access_token:
            return {"ok": True, "required": False}
        if not hmac.compare_digest(payload.token, settings.access_token):
            raise HTTPException(status_code=401, detail="访问令牌不正确")
        response.set_cookie(
            AUTH_COOKIE,
            settings.access_token,
            httponly=True,
            samesite="strict",
            max_age=7 * 24 * 3600,
            path="/",
        )
        return {"ok": True, "required": True}

    @app.post("/api/auth/logout", tags=["auth"])
    def auth_logout(response: FastAPIResponse) -> dict[str, Any]:
        response.delete_cookie(AUTH_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/ready", tags=["system"])
    def ready() -> Response:
        try:
            service.db.list_runs(limit=1)
            db_ok = True
            db_error = None
        except Exception as exc:  # noqa: BLE001
            db_ok = False
            db_error = f"{type(exc).__name__}: {exc}"
        payload = {
            "status": "ready" if db_ok else "degraded",
            "database": "ok" if db_ok else "error",
            "database_error": db_error,
            "provider": settings.provider,
            "model": settings.public_dict()["model"],
            "api_key_configured": bool(settings.api_key),
            "version": __version__,
        }
        return JSONResponse(status_code=200 if db_ok else 503, content=payload)

    @app.get("/api/meta", tags=["system"])
    def meta() -> dict[str, Any]:
        payload = service.meta()
        payload["dashboard_url"] = f"http://127.0.0.1:{settings.port}"
        return payload

    @app.get("/api/runs", tags=["runs"])
    def list_runs(limit: int = Query(default=60, ge=1, le=500)) -> list[dict[str, Any]]:
        return service.list_runs(limit=limit)

    @app.post("/api/runs", status_code=201, tags=["runs"])
    def create_run(request: CreateRunRequest) -> dict[str, Any]:
        brief = request.brief or service.demo_brief()
        try:
            return service.start_run(brief, background=True)
        except ServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"无法启动运行: {type(exc).__name__}: {exc}") from exc

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run(run_id: str) -> dict[str, Any]:
        return service.get_run(run_id)

    @app.post("/api/runs/{run_id}/resume", tags=["runs"])
    def resume_run(run_id: str, request: ResumeRequest | None = None) -> dict[str, Any]:
        note = request.note if request is not None else None
        return service.resume_run(run_id, background=True, note=note)

    @app.post("/api/runs/{run_id}/cancel", tags=["runs"])
    def cancel_run(run_id: str) -> dict[str, Any]:
        return service.cancel_run(run_id)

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
        service.get_run(run_id)  # raises 404 before the stream starts
        terminal_statuses = {"completed", "failed", "interrupted", "cancelled"}

        async def event_source() -> Any:
            last_id = after
            last_keepalive = time.monotonic()
            while True:
                try:
                    events = service.db.get_events_after(run_id, last_id, limit=500)
                    lifecycle = service.db.get_run_lifecycle(run_id)
                except Exception as exc:  # noqa: BLE001 - end stream with an error event
                    payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
                    yield f"event: stream_error\ndata: {payload}\n\n"
                    return
                for event in events:
                    last_id = max(last_id, int(event["id"]))
                    yield f"id: {last_id}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                if lifecycle is None:
                    payload = json.dumps({"status": "missing"}, ensure_ascii=False)
                    yield f"event: stream_end\ndata: {payload}\n\n"
                    return
                if lifecycle["status"] in terminal_statuses and not events:
                    payload = json.dumps({"status": lifecycle["status"]}, ensure_ascii=False)
                    yield f"event: stream_end\ndata: {payload}\n\n"
                    return
                if await request.is_disconnected():
                    return
                if time.monotonic() - last_keepalive > 10:
                    yield ": keep-alive\n\n"
                    last_keepalive = time.monotonic()
                await asyncio.sleep(0.45)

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

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", media_type="text/html")

    return app


# Uvicorn factory target: `uvicorn multijagent.web.app:create_app --factory`.
# (The CLI passes an explicit Settings instance so env overrides are loaded once.)

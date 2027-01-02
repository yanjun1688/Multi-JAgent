"""FastAPI control plane for Multi-JAgent.

This module exposes a pure JSON/SSE API surface (`/api/*`, `/openapi.json`,
`/api/docs`). It does NOT serve any HTML/CSS/JS assets: the browser UI lives in
the standalone `frontend/` project (Vite dev server in development, static build
deployed separately in production) and talks to this service over HTTP.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from .. import __version__, tracing
from ..config import Settings, load_settings
from ..service import RunService, ServiceError
from ..users import USER_PUBLIC_PATHS, UserService, build_user_router, resolve_credential
from .routes_runs import register_run_routes
from .routes_workspace import AUTH_COOKIE, register_workspace_routes
from .schemas import (
    ApprovalDecisionRequest,
    AttachmentUploadRequest,
    AuthRequest,
    CreateRunRequest,
    CreateUserRequest,
    EvalRunRequest,
    FollowUpRequest,
    MCPServerSaveRequest,
    MCPServerTestRequest,
    MemoryCreateRequest,
    PermissionUpdateRequest,
    PlanApproveRequest,
    PlanReviseRequest,
    ProjectRulesSaveRequest,
    RenameRunRequest,
    ResumeRequest,
    RuntimeSettingsUpdateRequest,
    SteerRequest,
    WorkspaceUpdateRequest,
)

PUBLIC_API_PATHS = {"/api/health", "/api/ready", "/api/auth/login", "/api/auth/status"}
PUBLIC_API_PATHS |= set(USER_PUBLIC_PATHS)
SELF_GUARDED_API_PREFIXES: tuple[str, ...] = ("/api/users/", "/api/admin/users")

__all__ = [
    "AUTH_COOKIE",
    "PUBLIC_API_PATHS",
    "SELF_GUARDED_API_PREFIXES",
    "ApprovalDecisionRequest",
    "AttachmentUploadRequest",
    "AuthRequest",
    "CreateRunRequest",
    "CreateUserRequest",
    "EvalRunRequest",
    "FollowUpRequest",
    "MCPServerSaveRequest",
    "MCPServerTestRequest",
    "MemoryCreateRequest",
    "PermissionUpdateRequest",
    "PlanApproveRequest",
    "PlanReviseRequest",
    "ProjectRulesSaveRequest",
    "RenameRunRequest",
    "ResumeRequest",
    "RuntimeSettingsUpdateRequest",
    "SteerRequest",
    "WorkspaceUpdateRequest",
    "create_app",
]


def create_app(settings: Settings | None = None, service: RunService | None = None) -> FastAPI:
    settings = settings or load_settings()
    owns_service = service is None
    service = service or RunService(settings)
    if owns_service:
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
    user_service = UserService(settings, service.db)
    app.state.user_service = user_service

    @app.middleware("http")
    async def hardened_headers(request: Request, call_next: Any) -> Response:
        path = request.url.path
        principal = resolve_credential(request, settings, user_service)
        request.state.principal = principal
        authorized = True
        if (
            settings.access_token
            and (path.startswith("/api/") or path == "/openapi.json")
            and path not in PUBLIC_API_PATHS
            and not path.startswith(SELF_GUARDED_API_PREFIXES)
        ):
            authorized = bool(principal.authenticated)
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
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
            if not path.startswith("/api/docs"):
                response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response

    origins = list(getattr(settings, "allowed_origins", None) or [])
    if origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
            max_age=600,
        )

    @app.middleware("http")
    async def trace_id_middleware(request: Request, call_next: Any) -> Response:
        trace_id = tracing.normalize_trace_id(request.headers.get(tracing.TRACE_HEADER)) or tracing.new_trace_id()
        request.state.trace_id = trace_id
        token = tracing.set_trace_id(trace_id)
        try:
            response: Response = await call_next(request)
        finally:
            tracing.reset_trace_id(token)
        response.headers[tracing.TRACE_HEADER] = trace_id
        return response

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Any, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        trace_id = tracing.normalize_trace_id(getattr(getattr(request, "state", None), "trace_id", None))
        return JSONResponse(
            status_code=500,
            content={"detail": f"服务器内部错误：{type(exc).__name__}"},
            headers={tracing.TRACE_HEADER: trace_id or tracing.new_trace_id()},
        )

    register_workspace_routes(app, service, settings)
    app.include_router(build_user_router(user_service, settings))
    register_run_routes(app, service)

    return app

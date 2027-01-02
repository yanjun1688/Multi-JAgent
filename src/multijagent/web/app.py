"""FastAPI control plane for Multi-JAgent.

This module exposes a pure JSON/SSE API surface (`/api/*`, `/openapi.json`,
`/api/docs`). It does NOT serve any HTML/CSS/JS assets: the browser UI lives in
the standalone `frontend/` project (Vite dev server in development, static build
deployed separately in production) and talks to this service over HTTP.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import time
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Response as FastAPIResponse
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .. import __version__, tracing
from ..config import Settings, load_settings
from ..export import build_run_export
from ..metrics import collect_prometheus
from ..models import PaceMode, PermissionMode, TaskBrief
from ..ratelimit import SlidingWindowLimiter
from ..service import STARTER_GOALS, RunService, ServiceError
from ..users import USER_PUBLIC_PATHS, UserService, build_user_router, resolve_credential

AUTH_COOKIE = "multij_access"
PUBLIC_API_PATHS = {"/api/health", "/api/ready", "/api/auth/login", "/api/auth/status"}
# 用户模块公开端点（注册 / 登录）与 web 层共用同一常量源，避免两边漂移。
PUBLIC_API_PATHS |= set(USER_PUBLIC_PATHS)
# 用户模块路由自行鉴权（_require_auth / _require_admin / _require_user），
# 需要把未认证请求交给路由层，才能返回带 code 的统一错误体（unauthenticated / forbidden）。
SELF_GUARDED_API_PREFIXES: tuple[str, ...] = ("/api/users/", "/api/admin/users")


class CreateRunRequest(BaseModel):
    brief: TaskBrief | None = None
    goal: str | None = Field(default=None, max_length=6000)
    title: str | None = Field(default=None, max_length=120)
    workspace_path: str | None = Field(default=None, max_length=1000)
    permission_mode: PermissionMode = "workspace_write"
    pace_mode: PaceMode | None = None
    plan_mode: bool = False
    attachment_ids: list[str] = Field(default_factory=list, max_length=8)


class FollowUpRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    permission_mode: PermissionMode | None = None
    pace_mode: PaceMode | None = None
    plan_mode: bool | None = None
    attachment_ids: list[str] = Field(default_factory=list, max_length=8)


class SteerRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class PlanApproveRequest(BaseModel):
    note: str = Field(default="", max_length=4000)


class PlanReviseRequest(BaseModel):
    feedback: str = Field(min_length=1, max_length=4000)


class AttachmentUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, max_length=12_000_000)
    mime_type: str = Field(default="", max_length=120)


class MemoryCreateRequest(BaseModel):
    scope: str = Field(default="global", max_length=1000)
    category: str = Field(default="general", max_length=40)
    content: str = Field(min_length=1, max_length=4000)


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "member", "viewer"] = "member"
    department: str = Field(default="研发部", max_length=64)


class EvalRunRequest(BaseModel):
    suite: str = Field(default="default", max_length=64)


class RuntimeSettingsUpdateRequest(BaseModel):
    planner_model: str | None = Field(default=None, max_length=120)
    fast_model: str | None = Field(default=None, max_length=120)
    max_cost_usd: float | None = Field(default=None, ge=0.0, le=10000.0)
    require_approval: bool | None = None
    allow_shell: bool | None = None
    sandbox_mode: Literal["process", "docker"] | None = None
    allowed_domains: str | list[str] | None = None


class PermissionUpdateRequest(BaseModel):
    permission_mode: PermissionMode


class WorkspaceUpdateRequest(BaseModel):
    workspace_path: str | None = Field(default=None, max_length=1000)


class RenameRunRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class AuthRequest(BaseModel):
    token: str = Field(min_length=1, max_length=1024)


class ResumeRequest(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["allow_once", "allow_session", "deny"]
    comment: str = Field(default="", max_length=500)


class ProjectRulesSaveRequest(BaseModel):
    workspace_path: str | None = Field(default=None, max_length=1000)
    filename: str = Field(default="AGENTS.md", max_length=120)
    content: str = Field(default="", max_length=100_000)


class MCPServerSaveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scope: Literal["global", "project"] = "global"
    workspace_path: str | None = Field(default=None, max_length=1000)
    transport: Literal["http", "stdio"] = "http"
    url: str | None = Field(default=None, max_length=1000)
    auth_type: Literal["none", "bearer", "api_key", "custom"] = "none"
    auth_header_name: str | None = Field(default=None, max_length=120)
    auth_token: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    command: str | None = Field(default=None, max_length=500)
    args: str | list[str] | None = None
    env: dict[str, str] | None = None
    disabled: bool = False


class MCPServerTestRequest(BaseModel):
    name: str = Field(default="mcp-probe", max_length=80)
    scope: Literal["global", "project"] = "global"
    workspace_path: str | None = Field(default=None, max_length=1000)
    transport: Literal["http", "stdio"] = "http"
    url: str | None = Field(default=None, max_length=1000)
    auth_type: Literal["none", "bearer", "api_key", "custom"] = "none"
    auth_header_name: str | None = Field(default=None, max_length=120)
    auth_token: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    command: str | None = Field(default=None, max_length=500)
    args: str | list[str] | None = None
    env: dict[str, str] | None = None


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
    user_service = UserService(settings, service.db)
    app.state.user_service = user_service

    @app.middleware("http")
    async def hardened_headers(request: Request, call_next: Any) -> Response:
        path = request.url.path
        # open 模式（无共享令牌）直接返回 open 主体（视为 admin）；session 模式下
        # 同时兼容共享令牌、mja_/mj_ API Key 与 mjs_ 会话 Cookie。
        principal = resolve_credential(request, settings, user_service)
        request.state.principal = principal
        authorized = True
        # 本服务只提供 /api/* 数据面，鉴权仅覆盖 /api/ 前缀（/openapi.json、/api/docs
        # 等 FastAPI 自带端点维持既有行为，不额外拦截）。前端由独立工程承载。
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
            # 数据面（/api/*）禁止加载任何资源、禁止被嵌套；Swagger UI 挂在
            # /api/docs，单独排除，避免把自带文档页一起锁死。
            if not path.startswith("/api/docs"):
                response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response

    # 跨域默认完全不注册：只有显式配置 allowed_origins 才加 CORSMiddleware，
    # 保证同源部署与既有响应头契约不变。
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
        """OBS-04 全链路 trace（最外层中间件）：归一化请求头 → contextvar 绑定 → 响应头回传。

        注册位置在 hardened_headers / CORS 之后：Starlette ``add_middleware`` 每次
        ``insert(0, ...)``，而 build_middleware_stack 对 user_middleware 逆序包裹，
        因此「最后注册」= 最外层。由此本中间件先于鉴权短路执行，401 / 404 / 500 与
        SSE 流式响应都会带上 X-Trace-ID；``finally`` 保证异常路径也 reset，trace 不会
        泄漏到下一个请求。
        """
        trace_id = tracing.normalize_trace_id(request.headers.get(tracing.TRACE_HEADER)) or tracing.new_trace_id()
        # 交给最外层 ServerErrorMiddleware：那里 contextvar 已被 reset，只能从 scope 里的 state 取。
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
        """OBS-04：未捕获异常由 ServerErrorMiddleware 兜底（在本中间件之外），
        此时 contextvar 已 reset，所以从 request.state 取 trace id 并回写响应头。"""
        trace_id = tracing.normalize_trace_id(getattr(getattr(request, "state", None), "trace_id", None))
        return JSONResponse(
            status_code=500,
            content={"detail": f"服务器内部错误：{type(exc).__name__}"},
            headers={tracing.TRACE_HEADER: trace_id or tracing.new_trace_id()},
        )

    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "multijagent", "version": __version__}

    # 登录失败限流（内存滑窗）：只统计失败尝试，所以正常登录不会消耗配额；
    # 超限返回 429 + Retry-After。阈值可用 MULTIJ_LOGIN_RATE_LIMIT 调（0 = 关闭）。
    login_limiter = SlidingWindowLimiter(
        int(getattr(settings, "login_rate_limit", 20) or 0),
        float(getattr(settings, "login_rate_window_seconds", 60) or 60),
    )

    def _auth_client_key(request: Request) -> str:
        host = getattr(getattr(request, "client", None), "host", "") or "unknown"
        return f"shared-token:{host}"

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
    def auth_login(payload: AuthRequest, response: FastAPIResponse, request: Request) -> dict[str, Any]:
        if not settings.access_token:
            return {"ok": True, "required": False}
        rate_key = _auth_client_key(request)
        blocked, retry_after = login_limiter.blocked(rate_key)
        if blocked:
            raise HTTPException(
                status_code=429,
                detail="登录尝试过于频繁，请稍后再试",
                headers={"Retry-After": str(retry_after)},
            )
        if not hmac.compare_digest(payload.token, settings.access_token):
            login_limiter.record_failure(rate_key)
            raise HTTPException(status_code=401, detail="访问令牌不正确")
        login_limiter.record_success(rate_key)
        response.set_cookie(
            AUTH_COOKIE,
            settings.access_token,
            httponly=True,
            samesite="strict",
            secure=bool(getattr(settings, "cookie_secure", False)),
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

    @app.get("/api/workspace/browse", tags=["files"])
    def browse_workspace(path: str = Query(default="", max_length=1000)) -> dict[str, Any]:
        return service.browse_workspace(path)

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

    @app.get("/api/memories", tags=["memory"])
    def list_memories(scope: str | None = None, query: str = "", limit: int = Query(default=50, ge=1, le=200)) -> list[dict[str, Any]]:
        return service.list_memories(scope=scope, query=query, limit=limit)

    @app.post("/api/memories", status_code=201, tags=["memory"])
    def create_memory(request: MemoryCreateRequest) -> dict[str, Any]:
        return service.save_memory(scope=request.scope, content=request.content, category=request.category)

    @app.delete("/api/memories/{memory_id}", tags=["memory"])
    def delete_memory(memory_id: str) -> dict[str, Any]:
        return service.delete_memory(memory_id)

    @app.get("/api/projects", tags=["projects"])
    def list_projects() -> list[dict[str, Any]]:
        return service.list_projects()

    @app.get("/api/projects/rules", tags=["projects"])
    def get_project_rules(workspace_path: str | None = None) -> dict[str, Any]:
        return service.get_project_rules(workspace_path)

    @app.put("/api/projects/rules", tags=["projects"])
    def save_project_rules(request: ProjectRulesSaveRequest) -> dict[str, Any]:
        return service.save_project_rules(
            workspace_path=request.workspace_path,
            content=request.content,
            filename=request.filename,
        )

    @app.get("/api/mcp/servers", tags=["mcp"])
    def list_mcp_servers(workspace_path: str | None = None, probe: bool = False) -> list[dict[str, Any]]:
        return service.list_mcp_servers(workspace_path, probe=probe)

    @app.post("/api/mcp/servers", status_code=201, tags=["mcp"])
    def save_mcp_server(request: MCPServerSaveRequest) -> dict[str, Any]:
        return service.save_mcp_server(request.model_dump())

    @app.delete("/api/mcp/servers/{name}", tags=["mcp"])
    def delete_mcp_server(name: str, scope: str = "global", workspace_path: str | None = None) -> dict[str, Any]:
        return service.delete_mcp_server(name, scope=scope, workspace_path=workspace_path)

    @app.post("/api/mcp/test", tags=["mcp"])
    def test_mcp_server(request: MCPServerTestRequest) -> dict[str, Any]:
        return service.test_mcp_server(request.model_dump())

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

    @app.get("/api/analytics/usage", tags=["analytics"])
    def get_usage_analytics() -> dict[str, Any]:
        return service.get_usage_analytics()

    @app.get("/api/metrics", tags=["system"])
    def metrics_endpoint() -> Response:
        """Prometheus 文本抓取端点（走既有鉴权，不在 PUBLIC_API_PATHS 内）。"""
        return Response(
            collect_prometheus(service.db, service),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/api/evals", tags=["evals"])
    def list_evals(limit: int = Query(default=20, ge=1, le=100)) -> list[dict[str, Any]]:
        return service.list_eval_runs(limit=limit)

    @app.post("/api/evals/run", tags=["evals"])
    def run_evals(request: EvalRunRequest | None = None) -> dict[str, Any]:
        suite = request.suite if request is not None else "default"
        return service.run_eval_suite(suite=suite)

    @app.get("/api/evals/cases", tags=["evals"])
    def list_eval_cases(limit: int = Query(default=100, ge=1, le=200)) -> list[dict[str, Any]]:
        return service.list_eval_cases(limit=limit)

    @app.post("/api/evals/collect-failures", tags=["evals"])
    def collect_failed_eval_cases() -> dict[str, Any]:
        return service.collect_failed_eval_cases()

    @app.delete("/api/evals/cases/{case_id}", tags=["evals"])
    def delete_eval_case(case_id: str) -> dict[str, Any]:
        return service.delete_eval_case(case_id)

    # 用户模块路由（/api/users/* 与 /api/admin/users*）统一由 users 包提供。
    app.include_router(build_user_router(user_service, settings))

    @app.patch("/api/settings/runtime", tags=["system"])
    def update_runtime_settings(request: RuntimeSettingsUpdateRequest) -> dict[str, Any]:
        return service.update_runtime_settings(request.model_dump(exclude_unset=True))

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
        service.get_run(run_id)  # raises 404 before the stream starts
        terminal_statuses = {"completed", "failed", "interrupted", "cancelled"}

        async def _event_stream() -> Any:
            """Raw SSE generator (the outer event_source wrapper tracks the gauge)."""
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
                        # events + lifecycle 合并为一次连接查询，SSE 热路径每轮少开一个连接。
                        snapshot = snapshot_fn(run_id, last_id, limit=500)
                        events = list(snapshot.get("events") or [])
                        lifecycle = snapshot.get("lifecycle")
                    else:
                        # 防御性回退：老 DB 实现没有 get_stream_snapshot 时走原路径。
                        events = service.db.get_events_after(run_id, last_id, limit=500)
                        lifecycle = service.db.get_run_lifecycle(run_id)
                    live_deltas = service.get_live_after(run_id, last_live_seq)
                except Exception as exc:  # noqa: BLE001 - end stream with an error event
                    payload = json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)
                    yield f"event: stream_error\ndata: {payload}\n\n"
                    return
                for delta in live_deltas:
                    last_live_seq = max(last_live_seq, int(delta.get("seq") or 0))
                    # live_delta 不带 id: 字段，是为了与既有前端游标语义兼容：
                    # Last-Event-ID 只由 DB 事件推进，内存增量不会把重连游标带跑偏。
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
            """Count live SSE subscribers for /api/metrics; the gauge is always balanced."""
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

    return app


# Uvicorn factory target: `uvicorn multijagent.web.app:create_app --factory`.
# (The CLI passes an explicit Settings instance so env overrides are loaded once.)

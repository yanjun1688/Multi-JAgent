"""System, auth, workspace, memory, MCP, analytics, and eval routes."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Response as FastAPIResponse
from fastapi.responses import JSONResponse, Response

from .. import __version__
from ..config import Settings
from ..metrics import collect_prometheus
from ..ratelimit import SlidingWindowLimiter
from ..service import RunService
from .schemas import (
    AuthRequest,
    EvalRunRequest,
    MCPServerSaveRequest,
    MCPServerTestRequest,
    MemoryCreateRequest,
    ProjectRulesSaveRequest,
    RuntimeSettingsUpdateRequest,
)

AUTH_COOKIE = "multij_access"


def register_workspace_routes(app: FastAPI, service: RunService, settings: Settings) -> None:
    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {"status": "ok", "service": "multijagent", "version": __version__}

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

    @app.get("/api/workspace/browse", tags=["files"])
    def browse_workspace(path: str = Query(default="", max_length=1000)) -> dict[str, Any]:
        return service.browse_workspace(path)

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

    @app.patch("/api/settings/runtime", tags=["system"])
    def update_runtime_settings(request: RuntimeSettingsUpdateRequest) -> dict[str, Any]:
        return service.update_runtime_settings(request.model_dump(exclude_unset=True))

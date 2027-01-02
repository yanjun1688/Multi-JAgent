"""用户模块 HTTP 路由：/api/users/*（自助端）与 /api/admin/users*（管理端）。

设计要点：
* **所有 SQL 都走** :class:`~multijagent.users.service.UserService`，本文件不写 SQL。
* 异常在路由内就地转换（``UserError`` / ``PasswordPolicyError`` / ``ValueError``），
  不依赖 app 级全局异常处理器（app.py 的处理器会把未知异常吞成 500 或旧格式）。
* open 模式（``settings.access_token`` 为空）走 ``resolve_credential`` 返回的
  open Principal：放行并视为 admin（``GET /api/users/me`` 返回 ``user=None``）。
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..ratelimit import SlidingWindowLimiter
from .models import (
    ALL_PERMISSIONS,
    MANAGE_READ_PERMISSION,
    MANAGE_WRITE_PERMISSION,
    UserError,
)
from .passwords import PasswordPolicyError
from .session import AUTH_COOKIE, Principal, resolve_credential

# ------------------------------------------------------------------ 通用助手

#: 被当作“真”的查询参数取值（大小写不敏感）。
_TRUTHY_FLAG_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on", "y"})


def _truthy_flag(raw: str | None) -> bool:
    """把 ``paged=true / paged=1 / paged=yes`` 之类的文本查询参数解析成布尔值。

    空值、``None`` 与其它非真值一律视为 ``False``，从而保证不传参数时
    仍然返回裸数组（向后兼容既有前端与测试）。
    """
    if raw is None:
        return False
    return raw.strip().lower() in _TRUTHY_FLAG_VALUES


# ------------------------------------------------------------------ 请求模型


class RegisterRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)
    display_name: str = Field(default="", max_length=64)
    department: str = Field(default="", max_length=64)
    email: str = Field(default="", max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class AdminCreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)
    role: str = Field(default="member", max_length=16)
    department: str = Field(default="", max_length=64)
    display_name: str = Field(default="", max_length=64)
    email: str = Field(default="", max_length=128)


class AdminPasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=1, max_length=200)
    force_logout: bool = True


# ------------------------------------------------------------------ 错误映射
def _error_response(exc: UserError) -> JSONResponse:
    """``UserError`` → ``{"detail", "code", **extra}``。"""
    content: dict[str, Any] = {"detail": exc.detail, "code": exc.code}
    if getattr(exc, "extra", None):
        content.update(exc.extra)
    return JSONResponse(status_code=int(exc.status_code), content=content)


def _guarded(func: Callable[..., Any]) -> Callable[..., Any]:
    """把用户模块的异常就地转成 JSON 响应（不依赖 app 级异常处理器）。"""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except UserError as exc:
            return _error_response(exc)
        except PasswordPolicyError as exc:
            # 口令策略不合规：与设计文档一致，返回 422 weak_password
            return JSONResponse(
                status_code=422, content={"detail": str(exc), "code": "weak_password"}
            )
        except ValueError as exc:  # 其余参数级业务校验
            return JSONResponse(
                status_code=400, content={"detail": str(exc), "code": "invalid_request"}
            )

    return wrapper


def build_user_router(service_holder: Any, settings: Any) -> APIRouter:
    """构建用户模块路由。

    ``service_holder`` 可以是 :class:`UserService` 实例，也可以是返回它的零参可调用对象
    （便于应用在运行期替换 service）。
    """
    router = APIRouter(tags=["users"])

    # 登录/注册失败限流（内存滑窗）：只统计失败尝试，正常登录不消耗配额；
    # 超限返回 429 + Retry-After。阈值可用 MULTIJ_LOGIN_RATE_LIMIT 调（0 = 关闭）。
    login_limiter = SlidingWindowLimiter(
        int(getattr(settings, "login_rate_limit", 20) or 0),
        float(getattr(settings, "login_rate_window_seconds", 60) or 60),
    )

    def _login_rate_key(request: Request, username: str) -> str:
        host = getattr(getattr(request, "client", None), "host", "") or "unknown"
        return f"user:{host}:{(username or '').strip().lower()[:64]}"

    def _service() -> Any:
        target = service_holder
        if callable(target) and not hasattr(target, "register"):
            target = target()
        if hasattr(target, "user_service") and not hasattr(target, "register"):
            target = target.user_service()
        return target

    def _principal(request: Request) -> Principal:
        existing = getattr(request.state, "principal", None)
        if isinstance(existing, Principal):
            return existing
        principal = resolve_credential(request, settings, _service())
        try:
            request.state.principal = principal
        except Exception:  # pragma: no cover - 非 Starlette 请求对象
            pass
        return principal

    def _client_ip(request: Request) -> str:
        try:
            return str(request.client.host) if request.client else ""
        except Exception:  # pragma: no cover
            return ""

    def _user_agent(request: Request) -> str:
        return (request.headers.get("user-agent") or "")[:200]

    def _set_session_cookie(response: Any, token: str) -> None:
        ttl_hours = int(getattr(settings, "session_ttl_hours", 12) or 12)
        response.set_cookie(
            AUTH_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            path="/",
            secure=bool(getattr(settings, "cookie_secure", False)),
            max_age=max(1, ttl_hours) * 3600,
        )

    def _clear_session_cookie(response: Any) -> None:
        response.delete_cookie(AUTH_COOKIE, path="/")

    # -------------------------------------------------------------- 认证依赖
    def _require_auth(request: Request) -> Principal:
        principal = _principal(request)
        if not principal.authenticated:
            raise UserError(401, "未登录或会话已过期", "unauthenticated")
        return principal

    def _require_user(request: Request) -> tuple[Principal, str]:
        principal = _require_auth(request)
        if not principal.user:
            raise UserError(
                400, "当前凭据没有用户档案（open 模式或共享令牌）", "no_user_context"
            )
        return principal, str(principal.user.get("id") or "")

    def _require_manage(request: Request, permission: str) -> Principal:
        principal = _require_auth(request)
        if not principal.is_admin and not principal.can(permission):
            service = _service()
            recorder = getattr(service, "record_denied", None)
            if callable(recorder):
                try:
                    recorder(principal, request.url.path, permission, ip=_client_ip(request))
                except Exception:  # pragma: no cover - 审计失败不影响 403
                    pass
            raise UserError(403, "权限不足：需要管理员权限", "forbidden")
        return principal

    # -------------------------------------------------------------- 公开端点
    @router.post("/api/users/register", status_code=201)
    @_guarded
    def register(payload: RegisterRequest, request: Request) -> Any:
        result = _service().register(
            username=payload.username,
            password=payload.password,
            display_name=payload.display_name,
            email=payload.email,
            department=payload.department,
            user_agent=_user_agent(request),
            ip=_client_ip(request),
        )
        response = JSONResponse(status_code=201, content=result)
        if result.get("token"):
            _set_session_cookie(response, str(result["token"]))
        return response

    @router.post("/api/users/login")
    @_guarded
    def login(payload: LoginRequest, request: Request) -> Any:
        rate_key = _login_rate_key(request, payload.username)
        blocked, retry_after = login_limiter.blocked(rate_key)
        if blocked:
            return JSONResponse(
                status_code=429,
                content={"detail": "登录尝试过于频繁，请稍后再试", "code": "rate_limited"},
                headers={"Retry-After": str(retry_after)},
            )
        try:
            result = _service().login(
                username=payload.username,
                password=payload.password,
                user_agent=_user_agent(request),
                ip=_client_ip(request),
            )
        except UserError:
            login_limiter.record_failure(rate_key)
            raise
        login_limiter.record_success(rate_key)
        response = JSONResponse(status_code=200, content=result)
        if result.get("token"):
            _set_session_cookie(response, str(result["token"]))
        return response

    @router.post("/api/users/logout")
    @_guarded
    def logout(
        request: Request, payload: dict[str, Any] | None = Body(default=None)
    ) -> Any:
        principal = _require_auth(request)
        all_sessions = bool((payload or {}).get("all") or (payload or {}).get("all_sessions"))
        result = _service().logout(principal, all_sessions=all_sessions, ip=_client_ip(request))
        response = JSONResponse(status_code=200, content=result)
        _clear_session_cookie(response)
        return response

    # -------------------------------------------------------------- 自助端点
    @router.get("/api/users/me")
    @_guarded
    def read_me(request: Request) -> Any:
        principal = _require_auth(request)
        user = principal.user
        permissions = list(principal.permissions) or list(ALL_PERMISSIONS)
        return {
            "user": user,
            "mode": principal.mode,
            "source": principal.source,
            "role": principal.role,
            "permissions": permissions,
            "locked": bool(user.get("locked")) if isinstance(user, dict) else False,
        }

    @router.patch("/api/users/me")
    @_guarded
    def patch_me(
        request: Request, payload: dict[str, Any] = Body(default_factory=dict)
    ) -> Any:
        principal, user_id = _require_user(request)
        return _service().update_profile(
            user_id, payload or {}, actor=principal, ip=_client_ip(request)
        )

    @router.post("/api/users/me/password")
    @_guarded
    def change_my_password(payload: PasswordChangeRequest, request: Request) -> Any:
        principal, user_id = _require_user(request)
        return _service().change_password(
            user_id,
            current_password=payload.current_password,
            new_password=payload.new_password,
            current_session_id=principal.session_id,
            actor=principal,
            ip=_client_ip(request),
        )

    @router.post("/api/users/me/api-key/rotate")
    @_guarded
    def rotate_my_api_key(request: Request) -> Any:
        principal, user_id = _require_user(request)
        return _service().rotate_api_key(user_id, actor=principal, ip=_client_ip(request))

    @router.get("/api/users/me/sessions")
    @_guarded
    def list_my_sessions(request: Request) -> Any:
        principal, user_id = _require_user(request)
        return _service().list_sessions(user_id, principal.session_id)

    @router.delete("/api/users/me/sessions/{session_id}")
    @_guarded
    def revoke_my_session(session_id: str, request: Request) -> Any:
        principal, user_id = _require_user(request)
        return _service().revoke_session(
            user_id, session_id, actor=principal, ip=_client_ip(request)
        )

    # -------------------------------------------------------------- 管理端点
    @router.get("/api/admin/users")
    @_guarded
    def admin_list_users(
        request: Request,
        paged: str | None = Query(
            default=None,
            description="真值（1/true/yes/on/y，大小写不敏感）时返回分页对象；"
            "留空、0 或 false 时返回裸数组（向后兼容）。",
        ),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=200),
        q: str = Query(default="", max_length=64),
        role: str = Query(default="", max_length=16),
        status: str = Query(default="", max_length=16),
        sort: str = Query(default="created_at", max_length=32),
        order: str = Query(default="desc", max_length=8),
    ) -> Any:
        """列出用户。

        默认（不传 ``paged`` / ``paged=0`` / ``paged=false``）返回用户数组；
        传入 ``paged=1`` / ``paged=true`` / ``paged=yes`` 时返回
        ``{items, total, page, page_size, pages, filters}`` 分页对象。
        两种取值都不会触发 422：``paged`` 以字符串接收后再解析。
        """
        _require_manage(request, MANAGE_READ_PERMISSION)
        service = _service()
        if _truthy_flag(paged):
            return service.list_users(
                q=q,
                role=role,
                status=status,
                page=page,
                page_size=page_size,
                sort=sort,
                order=order,
                paged=True,
            )
        return service.list_users(
            q=q, role=role, status=status, sort=sort, order=order, paged=False
        )

    @router.post("/api/admin/users", status_code=201)
    @_guarded
    def admin_create_user(payload: AdminCreateUserRequest, request: Request) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        result = _service().create_user(
            username=payload.username,
            password=payload.password,
            role=payload.role,
            department=payload.department,
            display_name=payload.display_name,
            email=payload.email,
            actor=principal,
            ip=_client_ip(request),
        )
        return JSONResponse(status_code=201, content=result)

    # 注意：/audit 必须先于 /{user_id} 注册，否则会被路径参数吞掉
    @router.get("/api/admin/users/audit")
    @_guarded
    def admin_audit(
        request: Request,
        action: str = Query(default="", max_length=64),
        actor_id: str = Query(default="", max_length=64),
        result: str = Query(default="", max_length=16),
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> Any:
        _require_manage(request, MANAGE_READ_PERMISSION)
        return _service().list_audit(
            action=action, actor_id=actor_id, result=result, limit=limit, offset=offset
        )

    @router.get("/api/admin/users/{user_id}")
    @_guarded
    def admin_get_user(user_id: str, request: Request) -> Any:
        _require_manage(request, MANAGE_READ_PERMISSION)
        return _service().get_user(user_id)

    @router.patch("/api/admin/users/{user_id}")
    @_guarded
    def admin_update_user(
        user_id: str,
        request: Request,
        payload: dict[str, Any] = Body(default_factory=dict),
    ) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        return _service().update_user(
            user_id, payload or {}, actor=principal, ip=_client_ip(request)
        )

    @router.post("/api/admin/users/{user_id}/password")
    @_guarded
    def admin_reset_password(
        user_id: str, payload: AdminPasswordResetRequest, request: Request
    ) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        return _service().reset_password(
            user_id,
            new_password=payload.new_password,
            force_logout=payload.force_logout,
            actor=principal,
            ip=_client_ip(request),
        )

    @router.post("/api/admin/users/{user_id}/status")
    @_guarded
    def admin_set_status(
        user_id: str, request: Request, payload: dict[str, Any] = Body(default_factory=dict)
    ) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        return _service().set_status(
            user_id,
            str((payload or {}).get("status") or ""),
            actor=principal,
            ip=_client_ip(request),
        )

    @router.post("/api/admin/users/{user_id}/unlock")
    @_guarded
    def admin_unlock_user(user_id: str, request: Request) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        return _service().unlock_user(user_id, actor=principal, ip=_client_ip(request))

    @router.post("/api/admin/users/{user_id}/api-key/rotate")
    @_guarded
    def admin_rotate_api_key(user_id: str, request: Request) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        return _service().rotate_api_key(user_id, actor=principal, ip=_client_ip(request))

    @router.delete("/api/admin/users/{user_id}")
    @_guarded
    def admin_delete_user(user_id: str, request: Request) -> Any:
        principal = _require_manage(request, MANAGE_WRITE_PERMISSION)
        return _service().delete_user(user_id, actor=principal, ip=_client_ip(request))

    return router

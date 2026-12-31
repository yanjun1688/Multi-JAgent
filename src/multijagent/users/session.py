"""凭据解析与会话令牌：``Principal``、HMAC 签名、会话 / API Key 认证。

设计要点：
- 共享令牌（``MULTIJ_ACCESS_TOKEN``）与 open 模式（令牌为空）保持 100% 向后兼容；
- 会话令牌形如 ``mjs_<sid>.<hmac>``，HMAC 密钥派生自共享令牌，DB 只存 sha256(token)；
- 任何解析失败都静默降级为匿名 ``Principal``，由中间件统一决定是否返回 401。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..db import utc_now
from .models import ALL_PERMISSIONS, permissions_for_role, to_user_out

if TYPE_CHECKING:  # pragma: no cover - 仅供类型检查
    from ..config import Settings

#: 与 web/app.py 的 AUTH_COOKIE 保持同一常量（同一 cookie 名，避免两边漂移）。
AUTH_COOKIE = "multij_access"

SESSION_TOKEN_PREFIX = "mjs_"
API_KEY_PREFIX = "mja_"
LEGACY_API_KEY_PREFIX = "mj_"


@dataclass(slots=True)
class Principal:
    """当前请求的凭据主体。"""

    kind: str = "anonymous"  # open | shared_token | session | api_key | anonymous
    user: dict[str, Any] | None = None
    role: str = ""
    permissions: list[str] = field(default_factory=list)
    source: str = "none"
    session_id: str | None = None
    token: str = ""

    @property
    def authenticated(self) -> bool:
        return self.kind != "anonymous"

    @property
    def is_open(self) -> bool:
        return self.kind == "open"

    @property
    def is_admin(self) -> bool:
        return self.kind in {"open", "shared_token"} or self.role == "admin"

    @property
    def mode(self) -> str:
        return self.kind

    def can(self, permission: str) -> bool:
        if self.kind in {"open", "shared_token"}:
            return True
        return permission in self.permissions

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.kind,
            "source": self.source,
            "role": self.role,
            "permissions": list(self.permissions),
            "session_id": self.session_id,
        }


def open_principal() -> Principal:
    """open 模式（未配置共享令牌）：完全放行，视为 admin。"""
    return Principal(kind="open", role="admin", permissions=list(ALL_PERMISSIONS), source="open")


def shared_token_principal(source: str = "authorization") -> Principal:
    """共享令牌兜底：视为 admin / root。"""
    return Principal(kind="shared_token", role="admin", permissions=list(ALL_PERMISSIONS), source=source)


def anonymous_principal() -> Principal:
    return Principal(kind="anonymous", role="", permissions=[], source="none")


# ------------------------------------------------------------------ 令牌签名
def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def sign_session(session_id: str, expires_at: str, secret: str) -> str:
    """对 ``<sid>.<expires_at>`` 做 HMAC-SHA256，截断为 32 字符 URL 安全串。"""
    mac = hmac.new(
        secret.encode("utf-8"),
        f"{session_id}.{expires_at}".encode(),
        hashlib.sha256,
    ).digest()
    return _b64(mac)[:32]


def build_session_token(session_id: str, expires_at: str, secret: str) -> str:
    return f"{SESSION_TOKEN_PREFIX}{session_id}.{sign_session(session_id, expires_at, secret)}"


def parse_session_token(token: str) -> tuple[str, str] | None:
    """拆分 ``mjs_<sid>.<sig>``；格式非法返回 None。"""
    if not token.startswith(SESSION_TOKEN_PREFIX):
        return None
    body = token[len(SESSION_TOKEN_PREFIX) :]
    if "." not in body:
        return None
    sid, sig = body.rsplit(".", 1)
    if not sid or not sig:
        return None
    return sid, sig


def token_fingerprint(token: str) -> str:
    """会话令牌落库前的不可逆指纹。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ 凭据提取
def extract_credential(request: Any) -> tuple[str, str]:
    """按 Bearer → X-API-Key → cookie 的优先级提取凭据，返回 ``(token, source)``。"""
    header = (request.headers.get("authorization") or "").strip()
    if header.lower().startswith("bearer "):
        supplied = header[7:].strip()
        if supplied:
            return supplied, "authorization"
    api_key = (request.headers.get("x-api-key") or "").strip()
    if api_key:
        return api_key, "api_key_header"
    cookie = ""
    try:
        cookie = (request.cookies.get(AUTH_COOKIE) or "").strip()
    except AttributeError:  # pragma: no cover - 非 Starlette Request 对象
        cookie = ""
    if cookie:
        return cookie, "cookie"
    return "", "none"


# ------------------------------------------------------------------ 解析入口
def resolve_credential(request: Any, settings: Settings, user_service: Any) -> Principal:
    """把请求凭据解析为 ``Principal``；永不抛异常，失败即匿名。"""
    if not settings.access_token:
        return open_principal()
    token, source = extract_credential(request)
    if not token:
        return anonymous_principal()
    if hmac.compare_digest(token, settings.access_token):
        return shared_token_principal(source)
    if token.startswith(SESSION_TOKEN_PREFIX):
        return _resolve_session(token, settings, user_service, source)
    if token.startswith((API_KEY_PREFIX, LEGACY_API_KEY_PREFIX)):
        return _resolve_api_key(token, user_service, source)
    return anonymous_principal()


def _resolve_session(token: str, settings: Settings, user_service: Any, source: str) -> Principal:
    parsed = parse_session_token(token)
    if parsed is None:
        return anonymous_principal()
    sid, sig = parsed
    row = user_service.find_session_by_token(token)
    if not row or str(row.get("id") or "") != sid:
        return anonymous_principal()
    if row.get("revoked_at"):
        return anonymous_principal()
    expires_at = str(row.get("expires_at") or "")
    now = utc_now()
    if not expires_at or expires_at <= now:
        return anonymous_principal()
    expected = sign_session(sid, expires_at, settings.access_token)
    if not hmac.compare_digest(sig, expected):
        return anonymous_principal()
    user_row = user_service.get_user_row(str(row.get("user_id") or ""))
    if user_row is None or (user_row.get("status") or "active") != "active":
        return anonymous_principal()
    user_service.touch_session(sid, now)
    user = to_user_out(user_row, now)
    return Principal(
        kind="session",
        user=user,
        role=user["role"],
        permissions=permissions_for_role(user["role"]),
        source=source,
        session_id=sid,
        token=token,
    )


def _resolve_api_key(token: str, user_service: Any, source: str) -> Principal:
    row = user_service.find_user_by_api_key(token)
    if row is None:
        return anonymous_principal()
    if (row.get("status") or "active") != "active":
        return anonymous_principal()
    now = utc_now()
    user = to_user_out(row, now)
    return Principal(
        kind="api_key",
        user=user,
        role=user["role"],
        permissions=permissions_for_role(user["role"]),
        source=source,
        token=token,
    )

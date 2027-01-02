"""用户模块业务服务层（唯一业务真相层）。

职责：装配鉴权 / 管理 / 审计 Mixin，提供用户名与密码策略校验及基础查询。
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..db import Database
from .admin_mixin import UserAdminMixin
from .audit_mixin import UserAuditMixin
from .auth_mixin import UserAuthMixin
from .models import USER_COLUMNS, UserError
from .passwords import PasswordPolicyError, validate_password

if TYPE_CHECKING:  # pragma: no cover - 仅供类型检查
    from ..config import Settings

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PROFILE_FIELDS: tuple[str, ...] = ("display_name", "email", "department")


class UserService(UserAuthMixin, UserAdminMixin, UserAuditMixin):
    """用户与会话服务：支持自助注册、登录、会话、权限与审计。"""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db

    # ------------------------------------------------------------ 配置读取
    @property
    def allow_self_register(self) -> bool:
        return bool(getattr(self.settings, "allow_self_register", True))

    @property
    def session_ttl_hours(self) -> int:
        try:
            value = int(getattr(self.settings, "session_ttl_hours", 12) or 12)
        except (TypeError, ValueError):
            value = 12
        return max(1, value)

    @property
    def lockout_threshold(self) -> int:
        try:
            return max(0, int(getattr(self.settings, "lockout_threshold", 5)))
        except (TypeError, ValueError):
            return 5

    @property
    def lockout_minutes(self) -> int:
        try:
            return max(1, int(getattr(self.settings, "lockout_minutes", 10)))
        except (TypeError, ValueError):
            return 10

    @property
    def cookie_secure(self) -> bool:
        return bool(getattr(self.settings, "cookie_secure", False))

    # ------------------------------------------------------------ 审计

    @staticmethod
    def _row(conn: Any, user_id: str) -> dict[str, Any]:
        row = conn.execute(f"SELECT {USER_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise UserError(404, "用户不存在", "user_not_found")
        return dict(row)

    def get_user_row(self, user_id: str) -> dict[str, Any] | None:
        if not user_id:
            return None
        with self.db._read() as conn:
            row = conn.execute(f"SELECT {USER_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row is not None else None

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        clean = (username or "").strip()
        if not clean:
            return None
        with self.db._read() as conn:
            row = conn.execute(
                f"SELECT {USER_COLUMNS} FROM users WHERE username = ?", (clean,)
            ).fetchone()
            if row is None and clean.lower() != clean:
                row = conn.execute(
                    f"SELECT {USER_COLUMNS} FROM users WHERE username = ?", (clean.lower(),)
                ).fetchone()
        return dict(row) if row is not None else None


    def _normalize_username(self, username: str) -> str:
        clean = (username or "").strip().lower()
        if not USERNAME_RE.match(clean):
            raise UserError(
                422, "用户名需为 3-32 位字母、数字、下划线、点或连字符", "invalid_username"
            )
        return clean

    def _check_password_policy(self, password: str, username: str = "") -> None:
        try:
            validate_password(password or "", username=username)
        except PasswordPolicyError as exc:
            raise UserError(422, f"密码强度不足: {exc}", "weak_password") from exc

    @staticmethod
    def _clean_text(value: Any, label: str, limit: int) -> str:
        text = str(value or "").strip()
        if len(text) > limit:
            raise UserError(422, f"{label}长度不得超过 {limit} 个字符", "invalid_field")
        return text

    def _clean_email(self, value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        if len(text) > 128 or not EMAIL_RE.match(text):
            raise UserError(422, "邮箱格式不正确", "invalid_email")
        return text

    # ------------------------------------------------------------ 会话签发

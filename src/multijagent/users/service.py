"""用户模块业务服务层（唯一业务真相层）。

职责：注册 / 登录 / 锁定 / 会话 / 资料 / 密码 / API Key / 管理员 CRUD / 审计写入。
所有 SQL 均通过 ``Database._connect()`` / ``_read()`` 访问，参数化传参，
并复用既有写锁与事务语义（不在本模块内自行开连接）。
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..db import Database, utc_now
from .models import (
    DEFAULT_DEPARTMENT,
    ROLES,
    USER_COLUMNS,
    USER_STATUSES,
    UserError,
    to_audit_out,
    to_user_out,
)
from .passwords import (
    PasswordPolicyError,
    dummy_verify,
    hash_password,
    validate_password,
    verify_password,
)
from .session import (
    API_KEY_PREFIX,
    LEGACY_API_KEY_PREFIX,
    Principal,
    build_session_token,
    token_fingerprint,
)

if TYPE_CHECKING:  # pragma: no cover - 仅供类型检查
    from ..config import Settings

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PROFILE_FIELDS: tuple[str, ...] = ("display_name", "email", "department")
ADMIN_UPDATE_FIELDS: tuple[str, ...] = ("role", "department", "display_name", "email", "status")
AUDIT_COLUMNS = (
    "id, ts, actor_id, actor_name, actor_role, action, target_id, target_name, result, detail_json, ip"
)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _actor_meta(actor: Any) -> tuple[str, str, str]:
    """把 ``Principal`` / users 行 / None 统一成审计所需的 (id, name, role)。"""
    if actor is None:
        return "system", "system", "system"
    if isinstance(actor, Principal):
        user = actor.user or {}
        return (
            str(user.get("id") or actor.kind),
            str(user.get("username") or actor.kind),
            str(actor.role or actor.kind),
        )
    if isinstance(actor, Mapping):
        return (
            str(actor.get("id") or "system"),
            str(actor.get("username") or "system"),
            str(actor.get("role") or "system"),
        )
    return "system", "system", "system"


class UserService:
    """用户模块的全部业务逻辑。"""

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
    def _audit(
        self,
        conn: Any,
        actor: Any,
        action: str,
        *,
        target_id: str | None = None,
        target_name: str = "",
        result: str = "ok",
        detail: Mapping[str, Any] | None = None,
        ip: str = "",
    ) -> None:
        """写一条审计日志；``detail`` 内绝不写入密码 / 令牌 / API Key 明文。"""
        actor_id, actor_name, actor_role = _actor_meta(actor)
        conn.execute(
            "INSERT INTO user_audit_logs (ts, actor_id, actor_name, actor_role, action, "
            "target_id, target_name, result, detail_json, ip) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                utc_now(),
                actor_id,
                actor_name,
                actor_role,
                action,
                target_id,
                (target_name or "")[:128],
                result,
                json.dumps(dict(detail or {}), ensure_ascii=False),
                (ip or "")[:64],
            ),
        )

    # ------------------------------------------------------------ 行读取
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

    def find_user_by_api_key(self, api_key: str) -> dict[str, Any] | None:
        token = (api_key or "").strip()
        if not token:
            return None
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self.db._read() as conn:
            row = conn.execute(
                f"SELECT {USER_COLUMNS} FROM users WHERE api_key_hash = ?", (digest,)
            ).fetchone()
        return dict(row) if row is not None else None

    def find_session_by_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with self.db._read() as conn:
            row = conn.execute(
                "SELECT id, user_id, token_hash, created_at, expires_at, last_seen_at, revoked_at "
                "FROM user_sessions WHERE token_hash = ?",
                (token_fingerprint(token),),
            ).fetchone()
        return dict(row) if row is not None else None

    def touch_session(self, session_id: str, now: str | None = None) -> None:
        """节流更新 ``last_seen_at``（>60s 才写，避免 WAL 写放大）。"""
        moment = now or utc_now()
        cutoff = _iso(datetime.now(UTC) - timedelta(seconds=60))
        with self.db._connect() as conn:
            conn.execute(
                "UPDATE user_sessions SET last_seen_at = ? WHERE id = ? "
                "AND (last_seen_at IS NULL OR last_seen_at < ?)",
                (moment, session_id, cutoff),
            )

    # ------------------------------------------------------------ 校验工具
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
    def _create_session(
        self,
        conn: Any,
        user_row: Mapping[str, Any],
        *,
        now_dt: datetime,
        user_agent: str = "",
        ip: str = "",
    ) -> dict[str, Any]:
        session_id = f"sess_{uuid.uuid4().hex[:20]}"
        created = _iso(now_dt)
        expires = _iso(now_dt + timedelta(hours=self.session_ttl_hours))
        secret = self.settings.access_token or "multijagent-open-mode-session"
        token = build_session_token(session_id, expires, secret)
        conn.execute(
            "INSERT INTO user_sessions (id, user_id, token_hash, created_at, expires_at, "
            "last_seen_at, revoked_at, user_agent, ip) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                session_id,
                str(user_row["id"]),
                token_fingerprint(token),
                created,
                expires,
                created,
                (user_agent or "")[:400],
                (ip or "")[:64],
            ),
        )
        return {
            "session_id": session_id,
            "token": token,
            "expires_at": expires,
            "created_at": created,
        }

    # ------------------------------------------------------------ 注册 / 登录
    def register(
        self,
        *,
        username: str,
        password: str,
        display_name: str = "",
        email: str = "",
        department: str = "",
        user_agent: str = "",
        ip: str = "",
    ) -> dict[str, Any]:
        if not self.allow_self_register:
            raise UserError(403, "自注册已关闭", "self_register_disabled")
        clean = self._normalize_username(username)
        self._check_password_policy(password, username=clean)
        display = self._clean_text(display_name, "显示名称", 64)
        mail = self._clean_email(email)
        dept = self._clean_text(department, "部门", 64) or DEFAULT_DEPARTMENT
        now_dt = datetime.now(UTC)
        now = _iso(now_dt)
        with self.db._connect() as conn:
            dup = conn.execute("SELECT id FROM users WHERE username = ?", (clean,)).fetchone()
            if dup is not None:
                raise UserError(409, "用户名已被占用", "username_taken")
            user_id = f"u_{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO users (id, username, role, department, password_hash, api_key_hash, "
                "created_at, display_name, email, status, updated_at, password_changed_at) "
                "VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, 'active', ?, ?)",
                (
                    user_id,
                    clean,
                    "member",
                    dept,
                    hash_password(password),
                    now,
                    display,
                    mail,
                    now,
                    now,
                ),
            )
            row = self._row(conn, user_id)
            session = self._create_session(conn, row, now_dt=now_dt, user_agent=user_agent, ip=ip)
            self._audit(
                conn,
                row,
                "user.register",
                target_id=user_id,
                target_name=clean,
                detail={"role": "member", "department": dept},
                ip=ip,
            )
        return {
            "user": to_user_out(row, now),
            "token": session["token"],
            "expires_at": session["expires_at"],
            "mode": "session",
            "session_id": session["session_id"],
        }

    def login(
        self,
        *,
        username: str,
        password: str,
        user_agent: str = "",
        ip: str = "",
    ) -> dict[str, Any]:
        clean = (username or "").strip()
        row = self.get_user_by_username(clean)
        now_dt = datetime.now(UTC)
        now = _iso(now_dt)
        if row is None:
            dummy_verify(password or "")  # 抹平耗时差异，防用户名枚举
            with self.db._connect() as conn:
                self._audit(
                    conn,
                    None,
                    "user.login.failed",
                    target_name=clean[:64],
                    result="failed",
                    detail={"reason": "unknown_user"},
                    ip=ip,
                )
            raise UserError(401, "用户名或密码错误", "invalid_credentials")

        locked_until = str(row.get("locked_until") or "")
        if locked_until and locked_until > now:
            retry_after = 1
            moment = _parse_iso(locked_until)
            if moment is not None:
                retry_after = max(1, int((moment - now_dt).total_seconds()))
            with self.db._connect() as conn:
                self._audit(
                    conn,
                    row,
                    "user.login.locked",
                    target_id=row["id"],
                    target_name=row["username"],
                    result="denied",
                    detail={"retry_after_seconds": retry_after},
                    ip=ip,
                )
            raise UserError(
                423,
                "账号已被临时锁定，请稍后再试",
                "locked",
                {"retry_after_seconds": retry_after},
            )

        if (row.get("status") or "active") != "active":
            dummy_verify(password or "")
            with self.db._connect() as conn:
                self._audit(
                    conn,
                    row,
                    "user.login.failed",
                    target_id=row["id"],
                    target_name=row["username"],
                    result="failed",
                    detail={"reason": "disabled"},
                    ip=ip,
                )
            raise UserError(401, "用户名或密码错误", "invalid_credentials")

        if not verify_password(password or "", str(row.get("password_hash") or "")):
            self._register_failure(row, now_dt, ip=ip)
            raise UserError(401, "用户名或密码错误", "invalid_credentials")

        with self.db._connect() as conn:
            conn.execute(
                "UPDATE users SET failed_login_count = 0, locked_until = NULL, last_login_at = ?, "
                "updated_at = ? WHERE id = ?",
                (now, now, row["id"]),
            )
            fresh = self._row(conn, row["id"])
            session = self._create_session(conn, fresh, now_dt=now_dt, user_agent=user_agent, ip=ip)
            self._audit(
                conn,
                fresh,
                "user.login.success",
                target_id=fresh["id"],
                target_name=fresh["username"],
                detail={"session_id": session["session_id"]},
                ip=ip,
            )
        return {
            "user": to_user_out(fresh, now),
            "token": session["token"],
            "expires_at": session["expires_at"],
            "mode": "session",
            "session_id": session["session_id"],
        }

    def _register_failure(self, row: Mapping[str, Any], now_dt: datetime, *, ip: str = "") -> None:
        """记录一次登录失败。

        计数与上锁判定都在**单条原子 UPDATE** 内完成（不再依赖请求开始时读到的
        ``row`` 快照），因此并发失败请求不会相互覆盖导致少计数。
        """
        threshold = self.lockout_threshold
        lock_deadline = _iso(now_dt + timedelta(minutes=self.lockout_minutes))
        now = _iso(now_dt)
        with self.db._connect() as conn:
            cursor = conn.execute(
                "UPDATE users "
                "   SET failed_login_count = COALESCE(failed_login_count, 0) + 1, "
                "       locked_until = CASE WHEN ? > 0 "
                "                            AND COALESCE(failed_login_count, 0) + 1 >= ? "
                "                       THEN ? ELSE locked_until END, "
                "       updated_at = ? "
                " WHERE id = ? "
                "RETURNING failed_login_count, locked_until",
                (threshold, threshold, lock_deadline, now, row["id"]),
            )
            fresh = cursor.fetchone()
            count = int(fresh["failed_login_count"]) if fresh is not None else 0
            locked_until = (fresh["locked_until"] if fresh is not None else None) or None
            self._audit(
                conn,
                row,
                "user.login.failed",
                target_id=row["id"],
                target_name=row["username"],
                result="failed",
                detail={"failed_count": count, "locked": bool(locked_until)},
                ip=ip,
            )

    def logout(
        self, principal: Principal | None, *, all_sessions: bool = False, ip: str = ""
    ) -> dict[str, Any]:
        if principal is None or principal.kind != "session" or not principal.session_id:
            return {"ok": True, "revoked": 0}
        user_id = str((principal.user or {}).get("id") or "")
        now = utc_now()
        with self.db._connect() as conn:
            if all_sessions and user_id:
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                    (now, user_id),
                )
            else:
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                    (now, principal.session_id),
                )
            revoked = max(0, int(cursor.rowcount or 0))
            self._audit(
                conn,
                principal,
                "user.logout",
                target_id=principal.session_id,
                target_name=str((principal.user or {}).get("username") or ""),
                detail={"revoked": revoked, "all": bool(all_sessions)},
                ip=ip,
            )
        return {"ok": True, "revoked": revoked}

    # ------------------------------------------------------------ 会话管理
    def list_sessions(self, user_id: str, current_session_id: str | None = None) -> dict[str, Any]:
        now = utc_now()
        with self.db._read() as conn:
            rows = conn.execute(
                "SELECT id, created_at, expires_at, last_seen_at, revoked_at, ip, user_agent "
                "FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL "
                "ORDER BY created_at DESC LIMIT 200",
                (user_id,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            expires_at = str(row["expires_at"] or "")
            if expires_at and expires_at <= now:
                continue
            items.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "expires_at": expires_at,
                    "last_seen_at": row["last_seen_at"],
                    "ip": row["ip"] or "",
                    "user_agent": row["user_agent"] or "",
                    "current": row["id"] == current_session_id,
                }
            )
        return {"items": items, "total": len(items)}

    def revoke_session(
        self, user_id: str, session_id: str, actor: Any = None, *, ip: str = ""
    ) -> dict[str, Any]:
        now = utc_now()
        with self.db._connect() as conn:
            row = conn.execute(
                "SELECT id, user_id FROM user_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if row is None or str(row["user_id"]) != user_id:
                raise UserError(404, "会话不存在", "session_not_found")
            conn.execute(
                "UPDATE user_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (now, session_id),
            )
            self._audit(
                conn,
                actor,
                "user.session.revoke",
                target_id=session_id,
                detail={"user_id": user_id},
                ip=ip,
            )
        return {"ok": True, "revoked": session_id}

    # ------------------------------------------------------------ 自助资料
    def update_profile(
        self, user_id: str, payload: Mapping[str, Any], actor: Any = None, *, ip: str = ""
    ) -> dict[str, Any]:
        forbidden = [key for key in payload if key not in PROFILE_FIELDS]
        if forbidden:
            raise UserError(
                422, f"不允许修改字段：{', '.join(sorted(forbidden))}", "field_not_allowed"
            )
        assignments: dict[str, str] = {}
        if "display_name" in payload:
            assignments["display_name"] = self._clean_text(payload["display_name"], "显示名称", 64)
        if "department" in payload:
            assignments["department"] = (
                self._clean_text(payload["department"], "部门", 64) or DEFAULT_DEPARTMENT
            )
        if "email" in payload:
            assignments["email"] = self._clean_email(payload["email"])
        if not assignments:
            raise UserError(422, "至少需要提供一个可修改字段", "empty_update")
        now = utc_now()
        with self.db._connect() as conn:
            self._row(conn, user_id)
            sets = ", ".join(f"{column} = ?" for column in assignments)
            conn.execute(
                f"UPDATE users SET {sets}, updated_at = ? WHERE id = ?",
                [*assignments.values(), now, user_id],
            )
            row = self._row(conn, user_id)
            self._audit(
                conn,
                actor,
                "user.profile.update",
                target_id=user_id,
                target_name=row["username"],
                detail={"fields": sorted(assignments)},
                ip=ip,
            )
        return {"user": to_user_out(row, now)}

    def change_password(
        self,
        user_id: str,
        *,
        current_password: str,
        new_password: str,
        current_session_id: str | None = None,
        actor: Any = None,
        ip: str = "",
    ) -> dict[str, Any]:
        with self.db._read() as conn:
            row = self._row(conn, user_id)
        if not verify_password(current_password or "", str(row.get("password_hash") or "")):
            raise UserError(400, "当前密码不正确", "invalid_current_password")
        self._check_password_policy(new_password, username=str(row.get("username") or ""))
        now = utc_now()
        revoked = 0
        with self.db._connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ?, updated_at = ? "
                "WHERE id = ?",
                (hash_password(new_password), now, now, user_id),
            )
            if current_session_id:
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND id != ? "
                    "AND revoked_at IS NULL",
                    (now, user_id, current_session_id),
                )
            else:
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                    (now, user_id),
                )
            revoked = max(0, int(cursor.rowcount or 0))
            self._audit(
                conn,
                actor,
                "user.password.change",
                target_id=user_id,
                target_name=str(row.get("username") or ""),
                detail={"revoked_sessions": revoked},
                ip=ip,
            )
        return {"ok": True, "revoked_sessions": revoked}

    # ------------------------------------------------------------ API Key
    def rotate_api_key(self, user_id: str, actor: Any = None, *, ip: str = "") -> dict[str, Any]:
        raw = f"{API_KEY_PREFIX}{secrets.token_urlsafe(32)}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        prefix = raw[:8]
        now = utc_now()
        with self.db._connect() as conn:
            row = self._row(conn, user_id)
            conn.execute(
                "UPDATE users SET api_key_hash = ?, api_key_prefix = ?, api_key_rotated_at = ?, "
                "updated_at = ? WHERE id = ?",
                (digest, prefix, now, now, user_id),
            )
            self._audit(
                conn,
                actor,
                "user.apikey.rotate",
                target_id=user_id,
                target_name=row["username"],
                detail={"prefix": prefix},
                ip=ip,
            )
        return {"api_key": raw, "prefix": prefix, "rotated_at": now}

    # ------------------------------------------------------------ 管理端
    def list_users(
        self,
        *,
        q: str = "",
        role: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 20,
        sort: str = "created_at",
        order: str = "desc",
        paged: bool = False,
    ) -> Any:
        now = utc_now()
        clauses: list[str] = []
        params: list[Any] = []
        keyword = (q or "").strip()
        if keyword:
            clauses.append(
                "(username LIKE ? OR display_name LIKE ? OR email LIKE ? OR department LIKE ?)"
            )
            like = f"%{keyword}%"
            params.extend([like, like, like, like])
        role_value = (role or "").strip().lower()
        if role_value:
            clauses.append("role = ?")
            params.append(role_value)
        status_value = (status or "").strip().lower()
        if status_value:
            clauses.append("status = ?")
            params.append(status_value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        sort_column = (
            sort if sort in {"created_at", "username", "last_login_at"} else "created_at"
        )
        direction = "ASC" if str(order or "").lower() == "asc" else "DESC"

        with self.db._read() as conn:
            if not paged:
                rows = conn.execute(
                    f"SELECT {USER_COLUMNS} FROM users{where} "
                    f"ORDER BY {sort_column} {direction}, username ASC",
                    params,
                ).fetchall()
                return [to_user_out(row, now) for row in rows]
            total = int(
                conn.execute(f"SELECT COUNT(*) AS total FROM users{where}", params).fetchone()[
                    "total"
                ]
            )
            offset = max(0, (max(1, page) - 1) * page_size)
            rows = conn.execute(
                f"SELECT {USER_COLUMNS} FROM users{where} "
                f"ORDER BY {sort_column} {direction}, username ASC LIMIT ? OFFSET ?",
                [*params, page_size, offset],
            ).fetchall()
        pages = max(1, (total + page_size - 1) // page_size) if page_size else 1
        return {
            "items": [to_user_out(row, now) for row in rows],
            "total": total,
            "page": max(1, page),
            "page_size": page_size,
            "pages": pages,
            "filters": {"q": keyword, "role": role_value, "status": status_value},
        }

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str = "member",
        department: str = "",
        display_name: str = "",
        email: str = "",
        actor: Any = None,
        ip: str = "",
    ) -> dict[str, Any]:
        """管理端创建用户：宽松口令策略 + 签发 ``mj_`` 前缀 API Key（旧契约兼容）。"""
        clean = (username or "").strip()
        if not clean or len(clean) > 64:
            raise UserError(422, "用户名不能为空且长度不得超过 64 个字符", "invalid_username")
        secret = password or ""
        if len(secret) < 6 or len(secret) > 128:
            raise UserError(422, "密码长度需为 6-128 位", "invalid_password")
        role_value = (role or "member").strip().lower()
        if role_value not in ROLES:
            raise UserError(422, f"角色必须是 {'/'.join(ROLES)} 之一", "invalid_role")
        dept = self._clean_text(department, "部门", 64) or DEFAULT_DEPARTMENT
        display = self._clean_text(display_name, "显示名称", 64)
        mail = self._clean_email(email)
        api_key = f"{LEGACY_API_KEY_PREFIX}{secrets.token_hex(16)}"
        digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        now = utc_now()
        with self.db._connect() as conn:
            dup = conn.execute("SELECT id FROM users WHERE username = ?", (clean,)).fetchone()
            if dup is not None:
                raise UserError(409, "用户名已被占用", "username_taken")
            user_id = f"u_{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO users (id, username, role, department, password_hash, api_key_hash, "
                "created_at, display_name, email, status, updated_at, api_key_prefix, "
                "api_key_rotated_at, password_changed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)",
                (
                    user_id,
                    clean,
                    role_value,
                    dept,
                    hash_password(secret),
                    digest,
                    now,
                    display,
                    mail,
                    now,
                    api_key[:8],
                    now,
                    now,
                ),
            )
            row = self._row(conn, user_id)
            self._audit(
                conn,
                actor,
                "admin.user.create",
                target_id=user_id,
                target_name=clean,
                detail={"role": role_value, "department": dept},
                ip=ip,
            )
        out = to_user_out(row, now)
        return {
            "id": out["id"],
            "username": out["username"],
            "role": out["role"],
            "department": out["department"],
            "created_at": out["created_at"],
            "updated_at": out["updated_at"],
            "api_key": api_key,
            "user": out,
        }

    def get_user(self, user_id: str) -> dict[str, Any]:
        row = self.get_user_row(user_id)
        if row is None:
            raise UserError(404, "用户不存在", "user_not_found")
        return {"user": to_user_out(row, utc_now())}

    @staticmethod
    def _ensure_not_last_admin(conn: Any, user_id: str) -> None:
        """除 ``user_id`` 外是否还有可用管理员；没有则 400 last_admin。"""
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM users WHERE role = 'admin' AND id != ? "
            "AND COALESCE(status, 'active') = 'active'",
            (user_id,),
        ).fetchone()
        if int(row["total"] or 0) <= 0:
            raise UserError(400, "系统必须保留至少一名可用管理员", "last_admin")

    def update_user(
        self, user_id: str, payload: Mapping[str, Any], actor: Any = None, *, ip: str = ""
    ) -> dict[str, Any]:
        forbidden = [key for key in payload if key not in ADMIN_UPDATE_FIELDS]
        if forbidden:
            raise UserError(
                422, f"不允许修改字段：{', '.join(sorted(forbidden))}", "field_not_allowed"
            )
        if not payload:
            raise UserError(422, "至少需要提供一个可修改字段", "empty_update")
        assignments: dict[str, Any] = {}
        if "role" in payload:
            role_value = str(payload["role"] or "").strip().lower()
            if role_value not in ROLES:
                raise UserError(422, f"角色必须是 {'/'.join(ROLES)} 之一", "invalid_role")
            assignments["role"] = role_value
        if "status" in payload:
            status_value = str(payload["status"] or "").strip().lower()
            if status_value not in USER_STATUSES:
                raise UserError(422, "状态必须是 active 或 disabled", "invalid_status")
            assignments["status"] = status_value
        if "department" in payload:
            assignments["department"] = (
                self._clean_text(payload["department"], "部门", 64) or DEFAULT_DEPARTMENT
            )
        if "display_name" in payload:
            assignments["display_name"] = self._clean_text(payload["display_name"], "显示名称", 64)
        if "email" in payload:
            assignments["email"] = self._clean_email(payload["email"])
        now = utc_now()
        revoked = 0
        disable_requested = False
        with self.db._connect() as conn:
            row = self._row(conn, user_id)
            old_role = str(row.get("role") or "member")
            old_status = str(row.get("status") or "active")
            new_role = str(assignments.get("role", old_role))
            new_status = str(assignments.get("status", old_status))
            if old_role == "admin" and new_role != "admin":
                self._ensure_not_last_admin(conn, user_id)
            if old_status == "active" and new_status == "disabled" and old_role == "admin":
                self._ensure_not_last_admin(conn, user_id)
            sets = ", ".join(f"{column} = ?" for column in assignments)
            conn.execute(
                f"UPDATE users SET {sets}, updated_at = ? WHERE id = ?",
                [*assignments.values(), now, user_id],
            )
            if new_status == "disabled" and old_status != "disabled":
                disable_requested = True
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                    (now, user_id),
                )
                revoked = max(0, int(cursor.rowcount or 0))
            fresh = self._row(conn, user_id)
            self._audit(
                conn,
                actor,
                "admin.user.disable" if disable_requested else "admin.user.update",
                target_id=user_id,
                target_name=fresh["username"],
                detail={"fields": sorted(assignments), "revoked_sessions": revoked},
                ip=ip,
            )
        return {"user": to_user_out(fresh, now), "revoked_sessions": revoked}

    def set_status(
        self, user_id: str, status: str, actor: Any = None, *, ip: str = ""
    ) -> dict[str, Any]:
        value = (status or "").strip().lower()
        if value not in USER_STATUSES:
            raise UserError(422, "状态必须是 active 或 disabled", "invalid_status")
        now = utc_now()
        revoked = 0
        with self.db._connect() as conn:
            row = self._row(conn, user_id)
            if value == "disabled" and str(row.get("role") or "") == "admin":
                self._ensure_not_last_admin(conn, user_id)
            conn.execute(
                "UPDATE users SET status = ?, updated_at = ? WHERE id = ?", (value, now, user_id)
            )
            if value == "disabled":
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                    (now, user_id),
                )
                revoked = max(0, int(cursor.rowcount or 0))
            fresh = self._row(conn, user_id)
            self._audit(
                conn,
                actor,
                "admin.user.disable" if value == "disabled" else "admin.user.enable",
                target_id=user_id,
                target_name=fresh["username"],
                detail={"status": value, "revoked_sessions": revoked},
                ip=ip,
            )
        return {"user": to_user_out(fresh, now), "revoked_sessions": revoked}

    def reset_password(
        self,
        user_id: str,
        *,
        new_password: str,
        force_logout: bool = True,
        actor: Any = None,
        ip: str = "",
    ) -> dict[str, Any]:
        with self.db._read() as conn:
            row = self._row(conn, user_id)
        self._check_password_policy(new_password, username=str(row.get("username") or ""))
        now = utc_now()
        revoked = 0
        with self.db._connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ?, updated_at = ?, "
                "failed_login_count = 0, locked_until = NULL WHERE id = ?",
                (hash_password(new_password), now, now, user_id),
            )
            if force_logout:
                cursor = conn.execute(
                    "UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                    (now, user_id),
                )
                revoked = max(0, int(cursor.rowcount or 0))
            self._audit(
                conn,
                actor,
                "admin.user.password_reset",
                target_id=user_id,
                target_name=str(row.get("username") or ""),
                detail={"revoked_sessions": revoked, "force_logout": bool(force_logout)},
                ip=ip,
            )
        return {"ok": True, "revoked_sessions": revoked}

    def unlock_user(self, user_id: str, actor: Any = None, *, ip: str = "") -> dict[str, Any]:
        now = utc_now()
        with self.db._connect() as conn:
            self._row(conn, user_id)
            conn.execute(
                "UPDATE users SET failed_login_count = 0, locked_until = NULL, updated_at = ? "
                "WHERE id = ?",
                (now, user_id),
            )
            fresh = self._row(conn, user_id)
            self._audit(
                conn,
                actor,
                "admin.user.unlock",
                target_id=user_id,
                target_name=fresh["username"],
                ip=ip,
            )
        return {"user": to_user_out(fresh, now)}

    def delete_user(self, user_id: str, actor: Any = None, *, ip: str = "") -> dict[str, Any]:
        actor_id = ""
        if isinstance(actor, Principal) and actor.user:
            actor_id = str(actor.user.get("id") or "")
        if actor_id and actor_id == user_id:
            raise UserError(400, "不能删除当前登录的账号", "cannot_delete_self")
        with self.db._connect() as conn:
            row = self._row(conn, user_id)
            if str(row.get("role") or "") == "admin":
                self._ensure_not_last_admin(conn, user_id)
            conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._audit(
                conn,
                actor,
                "admin.user.delete",
                target_id=user_id,
                target_name=str(row.get("username") or ""),
                ip=ip,
            )
        return {"ok": True, "deleted": user_id}

    def list_audit(
        self,
        *,
        action: str = "",
        actor_id: str = "",
        result: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if action:
            clauses.append("action = ?")
            params.append(action)
        if actor_id:
            clauses.append("actor_id = ?")
            params.append(actor_id)
        if result:
            clauses.append("result = ?")
            params.append(result)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db._read() as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS total FROM user_audit_logs{where}", params
                ).fetchone()["total"]
            )
            rows = conn.execute(
                f"SELECT {AUDIT_COLUMNS} FROM user_audit_logs{where} ORDER BY id DESC "
                "LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return {"items": [to_audit_out(row) for row in rows], "total": total}

    # ------------------------------------------------------------ 杂项
    def record_denied(
        self, principal: Principal | None, path: str, required: str = "", *, ip: str = ""
    ) -> None:
        """记录越权访问（403）到审计日志。"""
        with self.db._connect() as conn:
            self._audit(
                conn,
                principal,
                "auth.denied",
                target_name=path[:128],
                result="denied",
                detail={"path": path, "required": required},
                ip=ip,
            )

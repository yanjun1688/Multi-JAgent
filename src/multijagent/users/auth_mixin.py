"""User authentication, registration, login lockout, and session management mixin."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from ..db import utc_now
from .models import DEFAULT_DEPARTMENT, USER_COLUMNS, UserError, to_user_out
from .passwords import dummy_verify, hash_password, verify_password
from .session import Principal, build_session_token, token_fingerprint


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




class UserAuthMixin:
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

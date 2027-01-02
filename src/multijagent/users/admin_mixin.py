"""User profile self-service and admin CRUD mixin."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Mapping
from typing import Any

from ..db import utc_now
from .models import DEFAULT_DEPARTMENT, ROLES, USER_COLUMNS, USER_STATUSES, UserError, to_user_out
from .passwords import hash_password, verify_password
from .session import API_KEY_PREFIX, LEGACY_API_KEY_PREFIX, Principal

PROFILE_FIELDS: tuple[str, ...] = ("display_name", "email", "department")
ADMIN_UPDATE_FIELDS: tuple[str, ...] = ("role", "department", "display_name", "email", "status")


class UserAdminMixin:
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


"""用户模块的数据契约：DDL、幂等迁移、角色权限矩阵与输出裁剪。

本模块只依赖标准库，**不得**在模块顶层 import ``multijagent.db``（避免循环依赖）。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

# --------------------------------------------------------------------- 常量
ROLES: tuple[str, ...] = ("admin", "member", "viewer")
USER_STATUSES: tuple[str, ...] = ("active", "disabled")
DEFAULT_DEPARTMENT = "研发部"

#: 公开（无需凭据）路径 —— 中间件与路由共用同一常量源，避免两边漂移。
USER_PUBLIC_PATHS: frozenset[str] = frozenset({"/api/users/register", "/api/users/login"})

#: 自助权限（任何已认证用户都有）。
SELF_PERMISSIONS: tuple[str, ...] = (
    "user.self.read",
    "user.self.update",
    "user.self.password",
    "user.self.apikey",
    "user.self.session",
)

ALL_PERMISSIONS: tuple[str, ...] = (
    *SELF_PERMISSIONS,
    "user.manage.read",
    "user.manage.write",
    "run.create",
    "run.cancel",
    "analytics.read",
)

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "admin": ALL_PERMISSIONS,
    "member": (*SELF_PERMISSIONS, "run.create", "run.cancel", "analytics.read"),
    "viewer": (*SELF_PERMISSIONS, "analytics.read"),
}

MANAGE_READ_PERMISSION = "user.manage.read"
MANAGE_WRITE_PERMISSION = "user.manage.write"

# --------------------------------------------------------------------- DDL
# 说明：``users`` 的完整定义放在这里，仅为了 ensure_user_schema 可以独立自洽；
# 对既有库而言 CREATE TABLE IF NOT EXISTS 是 no-op，随后由显式 ALTER 补列。
USER_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    department TEXT NOT NULL DEFAULT '研发部',
    password_hash TEXT NOT NULL,
    api_key_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen_at TEXT,
    revoked_at TEXT,
    user_agent TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS user_audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor_id TEXT NOT NULL DEFAULT 'system',
    actor_name TEXT NOT NULL DEFAULT 'system',
    actor_role TEXT NOT NULL DEFAULT 'system',
    action TEXT NOT NULL,
    target_id TEXT,
    target_name TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT 'ok',
    detail_json TEXT NOT NULL DEFAULT '{}',
    ip TEXT NOT NULL DEFAULT ''
);
"""

#: (列名, ADD COLUMN 定义) —— 只做加法，全部带默认值，旧 7 列库可平滑升级。
USER_COLUMN_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("display_name", "display_name TEXT NOT NULL DEFAULT ''"),
    ("email", "email TEXT NOT NULL DEFAULT ''"),
    ("status", "status TEXT NOT NULL DEFAULT 'active'"),
    ("updated_at", "updated_at TEXT NOT NULL DEFAULT ''"),
    ("last_login_at", "last_login_at TEXT"),
    ("failed_login_count", "failed_login_count INTEGER NOT NULL DEFAULT 0"),
    ("locked_until", "locked_until TEXT"),
    ("api_key_prefix", "api_key_prefix TEXT NOT NULL DEFAULT ''"),
    ("api_key_rotated_at", "api_key_rotated_at TEXT"),
    ("password_changed_at", "password_changed_at TEXT"),
)

USER_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, expires_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_sessions_expires ON user_sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_user_audit_ts ON user_audit_logs(ts DESC);
CREATE INDEX IF NOT EXISTS idx_user_audit_actor ON user_audit_logs(actor_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_user_audit_action ON user_audit_logs(action, ts DESC);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_api_key_hash ON users(api_key_hash);
"""

#: 依赖 ``status`` 列的索引，必须在列迁移之后创建。
USER_POST_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);
"""

#: 用户查询统一使用的显式列清单（避免 SELECT * 与新列顺序耦合）。
USER_COLUMNS = (
    "id, username, role, department, password_hash, api_key_hash, created_at, "
    "display_name, email, status, updated_at, last_login_at, failed_login_count, "
    "locked_until, api_key_prefix, api_key_rotated_at, password_changed_at"
)

USER_PUBLIC_COLUMNS = (
    "id, username, role, department, created_at, display_name, email, status, "
    "updated_at, last_login_at, locked_until, api_key_prefix, api_key_rotated_at"
)


def _run_ddl(conn: sqlite3.Connection, script: str) -> None:
    """逐条执行 DDL 脚本（取代 ``conn.executescript``）。

    ``executescript`` 会先隐式 COMMIT 掉外部事务，破坏 ``db._initialize()``
    的原子性；这里按 ``";"`` 切分后逐条 ``execute``，语义等价但保留事务。
    """
    for raw in script.split(";"):
        stmt = raw.strip()
        if stmt:
            conn.execute(stmt)


def ensure_user_schema(conn: sqlite3.Connection) -> None:
    """幂等地建表 / 补列 / 建索引。

    只接受外部传入的 conn（由 ``Database._connect()`` 提供的事务连接），
    绝不自己开连接，从而复用既有写锁与 commit/rollback 语义。
    """
    _run_ddl(conn, USER_TABLES_SQL)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
    for name, ddl in USER_COLUMN_MIGRATIONS:
        if name not in columns:
            conn.execute(f"ALTER TABLE users ADD COLUMN {ddl}")  # noqa: S608 - 常量白名单
    _run_ddl(conn, USER_INDEX_SQL)
    _run_ddl(conn, USER_POST_INDEX_SQL)


# --------------------------------------------------------------- 输出裁剪
def to_user_out(row: Mapping[str, Any] | sqlite3.Row, now: str = "") -> dict[str, Any]:
    """把 users 行裁剪成对外 ``UserOut``（永不包含 password_hash / api_key_hash）。"""
    data = dict(row)
    locked_until = data.get("locked_until") or None
    locked = bool(locked_until and (not now or str(locked_until) > now))
    return {
        "id": data.get("id") or "",
        "username": data.get("username") or "",
        "display_name": data.get("display_name") or "",
        "email": data.get("email") or "",
        "role": data.get("role") or "member",
        "department": data.get("department") or DEFAULT_DEPARTMENT,
        "status": data.get("status") or "active",
        "created_at": data.get("created_at") or "",
        "updated_at": data.get("updated_at") or "",
        "last_login_at": data.get("last_login_at") or None,
        "locked_until": locked_until,
        "api_key_prefix": data.get("api_key_prefix") or "",
        "api_key_rotated_at": data.get("api_key_rotated_at") or None,
        "locked": locked,
    }


def to_audit_out(row: Mapping[str, Any] | sqlite3.Row) -> dict[str, Any]:
    """把审计行裁剪成 ``AuditOut``（detail_json 解析后返回）。"""
    import json

    data = dict(row)
    raw = data.get("detail_json") or "{}"
    try:
        detail = json.loads(raw)
    except (TypeError, ValueError):
        detail = {}
    return {
        "id": data.get("id"),
        "ts": data.get("ts") or "",
        "actor_id": data.get("actor_id") or "system",
        "actor_name": data.get("actor_name") or "system",
        "actor_role": data.get("actor_role") or "system",
        "action": data.get("action") or "",
        "target_id": data.get("target_id"),
        "target_name": data.get("target_name") or "",
        "result": data.get("result") or "ok",
        "detail": detail if isinstance(detail, dict) else {},
        "ip": data.get("ip") or "",
    }


def permissions_for_role(role: str) -> list[str]:
    """按角色返回权限清单；未知角色按最小权限处理。"""
    return list(ROLE_PERMISSIONS.get((role or "").strip().lower(), ROLE_PERMISSIONS["viewer"]))


# ------------------------------------------------------------------- 错误
class UserError(Exception):
    """用户模块业务错误：携带 HTTP 状态码、中文文案与机器可读 code。"""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.extra: dict[str, Any] = dict(extra or {})

    def payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {"detail": self.detail}
        if self.code:
            body["code"] = self.code
        body.update(self.extra)
        return body

"""DeskFlow 后端基础设施层：常量、时间、错误模型、口令哈希、SQLite 存储与种子数据。

契约源：product/contracts.md §1（领域实体）、§4（校验）、§5（存储契约）；
requirements.json BR-01~BR-08。本层不做业务判断，只提供被 services / main 复用的能力。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

VERSION = "1.0.0"

# ---- 枚举（不得增删：requirements.json BR-02/BR-03/BR-04） ----
STATUSES = ("new", "in_progress", "resolved", "closed")
PRIORITIES = ("low", "medium", "high", "urgent")
PRIORITY_WEIGHT = {"low": 1, "medium": 2, "high": 3, "urgent": 4}
CATEGORIES = ("账号与权限", "硬件", "网络与 VPN", "软件与许可", "邮箱与协作", "其他")
ROLES = ("employee", "agent", "manager")
STAFF_ROLES = ("agent", "manager")
STATUS_FILTERS = ("open", "new", "in_progress", "resolved", "closed")
SORTS = ("priority_created", "updated_desc", "created_asc", "created_desc")
SLA_FILTERS = ("ok", "near", "breached")
# BR-03：优先级 → (首次响应目标小时, 解决目标小时)
SLA_TARGET_HOURS = {"urgent": (1, 4), "high": (4, 24), "medium": (8, 48), "low": (16, 72)}
NEAR_RATIO = 0.25
SORT_STATUS_RANK = {"new": 0, "in_progress": 0, "resolved": 1, "closed": 2}

SESSION_COOKIE = "deskflow_session"
SESSION_TTL_DAYS = 7
PBKDF2_ITERS = 120000
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MAX_QUERY_LEN = 120

# BR-08：预置演示账号（口令仅供内部演示，登录页由 /api/auth/demo-accounts 读取）
DEMO_PASSWORD = "deskflow123"
DEMO_ACCOUNTS = (
    {"username": "zhang.min", "password": DEMO_PASSWORD, "display_name": "张敏", "role": "employee", "team": "人力资源部"},
    {"username": "zhao.lei", "password": DEMO_PASSWORD, "display_name": "赵磊", "role": "employee", "team": "市场部"},
    {"username": "li.wei", "password": DEMO_PASSWORD, "display_name": "李伟", "role": "agent", "team": "IT 服务台"},
    {"username": "wang.fang", "password": DEMO_PASSWORD, "display_name": "王芳", "role": "agent", "team": "IT 服务台"},
    {"username": "chen.jing", "password": DEMO_PASSWORD, "display_name": "陈静", "role": "manager", "team": "IT 服务台"},
)


# ---- 时间：统一 UTC ISO-8601 秒精度（固定宽度，可字符串比较） ----
def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: Any) -> datetime:
    text = str(value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return utcnow()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def escape_like(value: str) -> str:
    """转义 LIKE 通配符，配合 ESCAPE '\\' 使用（% _ \\ 均按字面量匹配）。"""
    return str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---- 统一错误模型：{"error": {"code", "message", "fields"}} ----
class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str, fields: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.fields = dict(fields or {})


def error_body(code: str, message: str, fields: dict[str, str] | None = None) -> dict:
    return {"error": {"code": code, "message": message, "fields": dict(fields or {})}}


TYPE_MESSAGES = {
    "missing": "该字段为必填项",
    "extra_forbidden": "请求包含未定义的字段",
    "string_type": "必须为文本",
    "int_type": "必须为整数",
    "int_parsing": "必须为整数",
    "bool_type": "必须为布尔值",
    "bool_parsing": "必须为布尔值",
    "list_type": "必须为数组",
    "dict_type": "必须为对象",
}


def field_message(err: dict) -> str:
    """把 Pydantic 错误转成中文可读的字段级提示。"""
    ctx = err.get("ctx") or {}
    raw = ctx.get("error")
    if raw is not None:
        return str(raw)
    msg = str(err.get("msg") or "参数不合法")
    for prefix in ("Value error, ", "Assertion failed, "):
        if msg.startswith(prefix):
            msg = msg[len(prefix):]
            break
    kind = str(err.get("type") or "")
    if kind in TYPE_MESSAGES:
        return TYPE_MESSAGES[kind]
    if kind.startswith("string_too_short"):
        return "文本长度不足"
    if kind.startswith("string_too_long"):
        return "文本过长"
    return msg or "参数不合法"


def payload_error(errors: list[dict]) -> ApiError:
    fields: dict[str, str] = {}
    for err in errors:
        loc = [str(p) for p in (err.get("loc") or [])]
        key = loc[-1] if loc else "body"
        if key not in fields:
            fields[key] = field_message(err)
    first = next(iter(fields.values()), "请求参数不合法")
    return ApiError(400, "VALIDATION_ERROR", first, fields)


# ---- 口令哈希：pbkdf2_sha256$<iters>$<salt_hex>$<hash_hex> ----
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS)
    return f"pbkdf2_sha256${PBKDF2_ITERS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters_text, salt_hex, hash_hex = str(stored).split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters_text))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), hash_hex)


# ---- SQLite 存储 ----
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('employee', 'agent', 'manager')),
    team TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'medium'
        CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    status TEXT NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'in_progress', 'resolved', 'closed')),
    requester_id INTEGER NOT NULL REFERENCES users(id),
    assignee_id INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    first_response_at TEXT,
    resolved_at TEXT,
    closed_at TEXT,
    resolution_note TEXT,
    sla_response_due TEXT NOT NULL,
    sla_resolve_due TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_tickets_requester ON tickets(requester_id);
CREATE INDEX IF NOT EXISTS idx_tickets_assignee ON tickets(assignee_id);
CREATE INDEX IF NOT EXISTS idx_tickets_created ON tickets(created_at);

CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    author_id INTEGER NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    is_internal INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_ticket ON comments(ticket_id, created_at);

CREATE TABLE IF NOT EXISTS ticket_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    actor_id INTEGER NOT NULL REFERENCES users(id),
    action TEXT NOT NULL,
    from_value TEXT,
    to_value TEXT,
    note TEXT,
    visibility TEXT NOT NULL DEFAULT 'public' CHECK (visibility IN ('public', 'internal')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ticket ON ticket_events(ticket_id, created_at);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
"""


def resolve_db_path(db_path: Any = None) -> str:
    """显式路径 > 环境变量 DESKFLOW_DB > <workspace>/data/deskflow.db。"""
    candidate: str | None = None
    if db_path is not None and str(db_path).strip() != "":
        candidate = str(db_path).strip()
    else:
        env_value = os.environ.get("DESKFLOW_DB", "").strip()
        if env_value:
            candidate = env_value
    if candidate is None:
        candidate = str(Path(__file__).resolve().parent.parent / "data" / "deskflow.db")
    path = Path(candidate).expanduser()
    if path.parent and str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass
    return conn


def seed_demo_users(conn: sqlite3.Connection) -> None:
    """仅在空库时写入演示账号，重复调用幂等（不重复插入）。"""
    count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
    if int(count or 0) > 0:
        return
    now_iso = iso(utcnow())
    for acc in DEMO_ACCOUNTS:
        conn.execute(
            "INSERT INTO users (username, password_hash, display_name, role, team, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (acc["username"], hash_password(acc["password"]), acc["display_name"], acc["role"], acc["team"], now_iso),
        )
    conn.commit()


def init_db(db_path: str, seed: bool = True) -> str:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
        if seed:
            seed_demo_users(conn)
    finally:
        conn.close()
    return db_path


def ticket_code(ticket_id: int) -> str:
    return f"DF-{int(ticket_id):06d}"

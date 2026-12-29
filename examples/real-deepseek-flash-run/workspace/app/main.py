"""DeskFlow 后端应用入口：FastAPI 路由、鉴权、工单状态机、列表与概览指标。

契约源：product/contracts.md §2（HTTP API）、§4（可测试性）、§5（部署契约）。
基础设施（枚举/时间/错误模型/建库/种子）在 core.py；请求体校验在 schemas.py；
筛选参数校验在 filters.py；SLA 派生统计与响应序列化在 services.py（SLA 唯一实现处，RISK-04）。
本文件只做编排：列表与概览共用 query_tickets() 单一口径（AC-016）。

状态动作的检查顺序（AC-014 硬性要求）：工单存在 → closed 只读（409 TICKET_CLOSED）→
角色权限（403）→ 状态机白名单（409 INVALID_TRANSITION / ALREADY_CLAIMED）。

测试约定：`create_app(tmp_path / "x.db", seed=False)` 隔离库；`seed=True` 仅在空库写入演示账号。
"""
from __future__ import annotations

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .core import (
    CATEGORIES,
    DEMO_ACCOUNTS,
    PRIORITIES,
    PRIORITY_WEIGHT,
    ROLES,
    SESSION_COOKIE,
    SESSION_TTL_DAYS,
    SORT_STATUS_RANK,
    STAFF_ROLES,
    VERSION,
    ApiError,
    connect,
    error_body,
    escape_like,
    init_db,
    iso,
    parse_iso,
    payload_error,
    resolve_db_path,
    ticket_code,
    utcnow,
    verify_password,
)
from .filters import base_filters, parse_filters
from .schemas import (
    AssignPayload,
    CommentPayload,
    LoginPayload,
    PriorityPayload,
    ReopenPayload,
    ResolvePayload,
    TicketCreatePayload,
)
from .services import (
    COMMENT_SELECT,
    TICKET_SELECT,
    add_event,
    can_see_internal,
    comment_to_dict,
    compute_due,
    list_comments,
    list_events,
    require_ticket,
    require_view,
    row_to_item,
)

DEFAULT_OVERVIEW_DAYS = 7
MAX_OVERVIEW_DAYS = 30
HISTORY_ROW_LIMIT = 10000
CLOSED_MESSAGE = "工单已关闭，仅可查看"
STAFF_MESSAGE = "只有支持工程师或服务台负责人可以执行该操作"
FALLBACK_HTML = (
    "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
    "<title>DeskFlow 内部 IT 服务台</title></head><body>"
    "<div id=\"app\"><h1>DeskFlow 内部 IT 服务台</h1>"
    "<p>前端静态资源缺失，请确认 app/static/index.html 存在。</p></div></body></html>"
)


# --------------------------------------------------------------------------------------
# 公共依赖：数据库连接、当前用户、角色守卫
# --------------------------------------------------------------------------------------
def get_db(request: Request):
    """每请求一个 SQLite 连接（同一请求内依赖会被缓存复用）。"""
    conn = connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


def user_public(row: Any) -> dict:
    """对外暴露的用户字段（永不包含 password_hash）。"""
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "team": row["team"],
    }


def current_user(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    token = str(request.cookies.get(SESSION_COOKIE) or "").strip()
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "请先登录后再访问")
    row = conn.execute(
        "SELECT s.expires_at AS session_expires_at, u.id, u.username, u.display_name, u.role, u.team"
        " FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
        (token,),
    ).fetchone()
    if row is None:
        raise ApiError(401, "UNAUTHENTICATED", "登录状态已失效，请重新登录")
    if str(row["session_expires_at"]) <= iso(utcnow()):
        raise ApiError(401, "UNAUTHENTICATED", "登录状态已过期，请重新登录")
    return user_public(row)


def staff_user(user: dict = Depends(current_user)) -> dict:
    if user["role"] not in STAFF_ROLES:
        raise ApiError(403, "FORBIDDEN", STAFF_MESSAGE)
    return user


def manager_user(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "manager":
        raise ApiError(403, "FORBIDDEN", "只有服务台负责人可以查看概览")
    return user


def _require_open(row: Any) -> None:
    """closed 为只读终态：任何写操作先于权限判断返回 409（AC-014）。"""
    if row["status"] == "closed":
        raise ApiError(409, "TICKET_CLOSED", CLOSED_MESSAGE)


def _require_staff(user: dict) -> None:
    if user["role"] not in STAFF_ROLES:
        raise ApiError(403, "FORBIDDEN", STAFF_MESSAGE)


def _require_requester(row: Any, user: dict, message: str) -> None:
    if int(row["requester_id"]) != int(user["id"]):
        raise ApiError(403, "FORBIDDEN", message)


@contextmanager
def _tx(conn: sqlite3.Connection):
    """写操作事务：成功提交，异常回滚（状态变更与事件写入同事务）。"""
    try:
        yield conn
        conn.commit()
    except sqlite3.Error as exc:  # pragma: no cover - 仅在磁盘/锁异常时触发
        conn.rollback()
        raise ApiError(500, "INTERNAL_ERROR", "服务器内部错误，请稍后重试") from exc
    except Exception:
        conn.rollback()
        raise


# --------------------------------------------------------------------------------------
# 单一筛选函数：列表与概览共用（AC-016 计数一致）
# --------------------------------------------------------------------------------------
def _where(filters: dict, user: dict) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if filters["scope"] == "mine" or user.get("role") == "employee":
        clauses.append("t.requester_id = ?")
        params.append(int(user["id"]))

    status = filters["status"]
    if status == "open":
        clauses.append("t.status <> 'closed'")
    else:
        clauses.append("t.status = ?")
        params.append(status)

    if filters["priority"]:
        clauses.append("t.priority = ?")
        params.append(filters["priority"])

    if filters["category"]:
        clauses.append("t.category = ?")
        params.append(filters["category"])

    assignee = filters["assignee"]
    if assignee == "me":
        clauses.append("t.assignee_id = ?")
        params.append(int(user["id"]))
    elif assignee == "unassigned":
        clauses.append("t.assignee_id IS NULL")
    elif isinstance(assignee, int):
        clauses.append("t.assignee_id = ?")
        params.append(assignee)

    if filters["q"]:
        # LIKE 通配符转义：% _ \ 全部按字面量匹配（contracts.md §2.3）
        pattern = f"%{escape_like(filters['q'].lower())}%"
        clauses.append(
            "(LOWER(t.title) LIKE ? ESCAPE '\\' OR LOWER(t.description) LIKE ? ESCAPE '\\'"
            " OR LOWER(t.code) LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern])

    sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return sql, params


def _sort_rows(rows: list[sqlite3.Row], sort: str) -> list[sqlite3.Row]:
    if sort == "updated_desc":
        return sorted(rows, key=lambda r: (r["updated_at"], r["id"]), reverse=True)
    if sort == "created_asc":
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]))
    if sort == "created_desc":
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]), reverse=True)
    # priority_created（默认）：状态序（new/in_progress→0、resolved→1、closed→2）→ 优先级降序 → 创建时间升序
    return sorted(
        rows,
        key=lambda r: (
            SORT_STATUS_RANK.get(r["status"], 3),
            -PRIORITY_WEIGHT.get(r["priority"], 2),
            r["created_at"],
            r["id"],
        ),
    )


def query_tickets(conn: sqlite3.Connection, user: dict, filters: dict, now) -> tuple[list[dict], int]:
    """按筛选字典查询工单，返回 (当前页 items, 分页前 total)。列表与概览的唯一入口。"""
    where, params = _where(filters, user)
    rows = conn.execute(TICKET_SELECT + where, params).fetchall()
    rows = _sort_rows(rows, filters["sort"])
    items = [row_to_item(r, now) for r in rows]
    sla_filter = filters["sla"]
    if sla_filter:
        items = [it for it in items if it["sla"]["risk"] == sla_filter]
    total = len(items)
    size = int(filters["page_size"])
    start = (int(filters["page"]) - 1) * size
    return (items[start : start + size] if start < total else []), total


def _drill(**params: str) -> str:
    return "/api/tickets?" + urlencode({"scope": "all", **params})


def build_overview(conn: sqlite3.Connection, now, days: int) -> dict:
    """概览指标：口径统一为 status != 'closed'，closed_total 单独给出（AC-016）。"""
    admin = {"id": 0, "role": "manager", "username": "", "display_name": "", "team": None}

    def count(**overrides: Any) -> int:
        merged: dict[str, Any] = {"status": "open"}
        merged.update(overrides)
        _, total = query_tickets(conn, admin, base_filters(**merged), now)
        return int(total)

    open_total = count()
    closed_total = count(status="closed")
    by_status = {key: count(status=key) for key in ("new", "in_progress", "resolved")}
    by_priority = {key: count(priority=key) for key in PRIORITIES}
    by_category = {key: count(category=key) for key in CATEGORIES}
    sla_breached = count(sla="breached")
    sla_near = count(sla="near")

    resolved_rows = conn.execute(
        "SELECT created_at, resolved_at FROM tickets WHERE resolved_at IS NOT NULL ORDER BY id LIMIT ?",
        (HISTORY_ROW_LIMIT,),
    ).fetchall()
    sample = len(resolved_rows)
    if sample:
        hours = sum(
            max(0.0, (parse_iso(r["resolved_at"]) - parse_iso(r["created_at"])).total_seconds() / 3600.0)
            for r in resolved_rows
        )
        avg_resolve_hours = round(hours / sample, 2)
    else:
        avg_resolve_hours = 0.0

    today = now.date()
    start_date = today - timedelta(days=days - 1)
    start_text = start_date.isoformat()
    buckets: dict[str, dict] = {}
    for i in range(days):
        key = (start_date + timedelta(days=i)).isoformat()
        buckets[key] = {"date": key, "created": 0, "resolved": 0}
    for row in conn.execute(
        "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS c FROM tickets"
        " WHERE substr(created_at, 1, 10) >= ? GROUP BY d",
        (start_text,),
    ).fetchall():
        bucket = buckets.get(row["d"])
        if bucket is not None:
            bucket["created"] = int(row["c"])
    for row in conn.execute(
        "SELECT substr(resolved_at, 1, 10) AS d, COUNT(*) AS c FROM tickets"
        " WHERE resolved_at IS NOT NULL AND substr(resolved_at, 1, 10) >= ? GROUP BY d",
        (start_text,),
    ).fetchall():
        bucket = buckets.get(row["d"])
        if bucket is not None:
            bucket["resolved"] = int(row["c"])
    daily = [buckets[key] for key in sorted(buckets)]

    drill = {
        "open_total": _drill(status="open"),
        "closed_total": _drill(status="closed"),
    }
    for key in ("new", "in_progress", "resolved"):
        drill[f"by_status.{key}"] = _drill(status=key)
    for key in PRIORITIES:
        drill[f"by_priority.{key}"] = _drill(status="open", priority=key)
    for key in CATEGORIES:
        drill[f"by_category.{key}"] = _drill(status="open", category=key)
    drill["sla_breached"] = _drill(status="open", sla="breached")
    drill["sla_near"] = _drill(status="open", sla="near")

    return {
        "generated_at": iso(now),
        "scope": "open",
        "days": days,
        "open_total": open_total,
        "closed_total": closed_total,
        "by_status": by_status,
        "by_priority": by_priority,
        "by_category": by_category,
        "sla_breached": sla_breached,
        "sla_near": sla_near,
        "sla": {"breached": sla_breached, "near": sla_near},
        "avg_resolve_hours": avg_resolve_hours,
        "resolved_sample": sample,
        "daily": daily,
        "drill": drill,
    }


# --------------------------------------------------------------------------------------
# 应用工厂
# --------------------------------------------------------------------------------------
def create_app(db_path: Any = None, *, seed: bool = True) -> FastAPI:
    """创建 FastAPI 应用。库路径优先级：显式参数 > DESKFLOW_DB > <workspace>/data/deskflow.db。"""
    resolved_db = resolve_db_path(db_path)
    init_db(resolved_db, seed=seed)  # 无论 seed 与否都建表（测试隔离依赖此点）

    app = FastAPI(
        title="DeskFlow 内部 IT 服务台 API",
        version=VERSION,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.db_path = resolved_db
    app.state.seed = bool(seed)
    static_dir = Path(__file__).resolve().parent / "static"
    index_file = static_dir / "index.html"

    # ---- 统一错误体：{"error": {"code", "message", "fields"}} ----
    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.code, exc.message, exc.fields))

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        err = payload_error(list(exc.errors()))
        return JSONResponse(status_code=err.status_code, content=error_body(err.code, err.message, err.fields))

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            code, message = "NOT_FOUND", "接口或资源不存在"
        elif exc.status_code == 405:
            code, message = "METHOD_NOT_ALLOWED", "不支持该请求方法"
        else:
            code, message = "HTTP_ERROR", str(exc.detail or "请求无法完成")
        return JSONResponse(status_code=exc.status_code, content=error_body(code, message))

    # ---- 健康检查（真实查询数据库） ----
    @app.get("/api/health")
    def health(conn: sqlite3.Connection = Depends(get_db)) -> dict:
        try:
            conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        except sqlite3.Error as exc:
            raise ApiError(503, "SERVICE_UNAVAILABLE", "数据库暂时不可用，请稍后重试") from exc
        return {"status": "ok", "version": VERSION, "time": iso(utcnow())}

    # ---- 认证 ----
    @app.post("/api/auth/login")
    def login(payload: LoginPayload, response: Response, conn: sqlite3.Connection = Depends(get_db)) -> dict:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (payload.username,)).fetchone()
        if row is None or not verify_password(payload.password, row["password_hash"]):
            # 凭据错误是认证失败，HTTP 401；字段级提示仍保留在 fields 中供表单展示。
            raise ApiError(
                401,
                "INVALID_CREDENTIALS",
                "用户名或密码不正确",
                {"username": "用户名或密码不正确", "password": "用户名或密码不正确"},
            )
        now = utcnow()
        now_iso = iso(now)
        token = secrets.token_urlsafe(32)
        expires = iso(now + timedelta(days=SESSION_TTL_DAYS))
        with _tx(conn):
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_iso,))
            conn.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token, int(row["id"]), now_iso, expires),
            )
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_TTL_DAYS * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {"user": user_public(row)}

    @app.post("/api/auth/logout")
    def logout(
        request: Request,
        response: Response,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        token = str(request.cookies.get(SESSION_COOKIE) or "")
        with _tx(conn):
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: dict = Depends(current_user)) -> dict:
        return {"user": user}

    @app.get("/api/auth/demo-accounts")
    def demo_accounts(conn: sqlite3.Connection = Depends(get_db)) -> dict:
        # With seed=False the database has no demo users, so its public demo
        # account directory must be empty as well (never advertise unusable accounts).
        existing = {row["username"] for row in conn.execute("SELECT username FROM users").fetchall()}
        return {
            "accounts": [
                {
                    "username": acc["username"],
                    "password": acc["password"],
                    "display_name": acc["display_name"],
                    "role": acc["role"],
                }
                for acc in DEMO_ACCOUNTS
                if acc["username"] in existing
            ]
        }

    # ---- 用户（指派浮层用：负责人可见全部账号，工程师仅见可受理人员） ----
    @app.get("/api/users")
    def list_users(
        request: Request,
        user: dict = Depends(staff_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        role = str(request.query_params.get("role") or "").strip().lower()
        base_sql = "SELECT id, username, display_name, role, team FROM users"
        if role:
            if role not in ROLES:
                message = "role 仅支持 employee、agent 或 manager"
                raise ApiError(400, "VALIDATION_ERROR", message, {"role": message})
            rows = conn.execute(base_sql + " WHERE role = ? ORDER BY id", (role,)).fetchall()
        elif user["role"] == "manager":
            rows = conn.execute(base_sql + " ORDER BY id").fetchall()
        else:
            rows = conn.execute(base_sql + " WHERE role IN ('agent', 'manager') ORDER BY id").fetchall()
        return {"items": [dict(r) for r in rows]}

    # ---- 工单：创建 / 列表 / 详情 ----
    @app.post("/api/tickets", status_code=201)
    def create_ticket(
        payload: TicketCreatePayload,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        response_due, resolve_due = compute_due(now_iso, payload.priority)
        temp_code = f"TMP-{secrets.token_hex(8)}"
        with _tx(conn):
            cursor = conn.execute(
                "INSERT INTO tickets (code, title, description, category, priority, status, requester_id,"
                " assignee_id, created_at, updated_at, sla_response_due, sla_resolve_due)"
                " VALUES (?, ?, ?, ?, ?, 'new', ?, NULL, ?, ?, ?, ?)",
                (
                    temp_code,
                    payload.title,
                    payload.description,
                    payload.category,
                    payload.priority,
                    int(user["id"]),
                    now_iso,
                    now_iso,
                    response_due,
                    resolve_due,
                ),
            )
            ticket_id = int(cursor.lastrowid)
            code = ticket_code(ticket_id)
            conn.execute("UPDATE tickets SET code = ? WHERE id = ?", (code, ticket_id))
            add_event(conn, ticket_id, int(user["id"]), "created", to_value="new", created_at=now_iso)
        row = require_ticket(conn, code)
        return {"ticket": row_to_item(row, now, detail=True)}

    @app.get("/api/tickets")
    def list_tickets(
        request: Request,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        filters = parse_filters(dict(request.query_params), user)
        items, total = query_tickets(conn, user, filters, now)
        return {"items": items, "total": total, "page": filters["page"], "page_size": filters["page_size"]}

    @app.get("/api/tickets/{code}")
    def get_ticket(
        code: str,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        row = require_ticket(conn, code)
        require_view(row, user)
        include_internal = can_see_internal(user)
        ticket_id = int(row["id"])
        return {
            "ticket": row_to_item(row, now, detail=True),
            "events": list_events(conn, ticket_id, include_internal),
            "comments": list_comments(conn, ticket_id, include_internal),
        }

    @app.get("/api/tickets/{code}/comments")
    def get_ticket_comments(
        code: str,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        row = require_ticket(conn, code)
        require_view(row, user)
        return {"items": list_comments(conn, int(row["id"]), can_see_internal(user))}

    @app.get("/api/tickets/{code}/events")
    def get_ticket_events(
        code: str,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        row = require_ticket(conn, code)
        require_view(row, user)
        return {"items": list_events(conn, int(row["id"]), can_see_internal(user))}

    @app.post("/api/tickets/{code}/comments", status_code=201)
    def create_comment(
        code: str,
        payload: CommentPayload,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        require_view(row, user)
        _require_open(row)
        if payload.is_internal and not can_see_internal(user):
            raise ApiError(403, "INTERNAL_NOTE_FORBIDDEN", "只有支持工程师可以添加内部备注")
        ticket_id = int(row["id"])
        with _tx(conn):
            cursor = conn.execute(
                "INSERT INTO comments (ticket_id, author_id, body, is_internal, created_at) VALUES (?, ?, ?, ?, ?)",
                (ticket_id, int(user["id"]), payload.body, 1 if payload.is_internal else 0, now_iso),
            )
            comment_id = int(cursor.lastrowid)
            # 内部备注的事件不落地正文（仅 visibility='internal'），避免二次泄露（AC-012）
            add_event(
                conn,
                ticket_id,
                int(user["id"]),
                "commented",
                note=None if payload.is_internal else payload.body,
                visibility="internal" if payload.is_internal else "public",
                created_at=now_iso,
            )
            conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now_iso, ticket_id))
        created = conn.execute(COMMENT_SELECT + " WHERE c.id = ?", (comment_id,)).fetchone()
        return {"comment": comment_to_dict(created)}

    # ---- 工单状态动作：claim / priority / assign / resolve / close / reopen ----
    @app.post("/api/tickets/{code}/claim")
    def claim_ticket(
        code: str,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        _require_open(row)          # AC-014：closed 一律 409，先于权限与冲突判断
        _require_staff(user)
        if row["assignee_id"] is not None:
            name = row["assignee_name"] or "其他工程师"
            raise ApiError(409, "ALREADY_CLAIMED", f"该工单已被 {name} 受理")
        if row["status"] != "new":
            raise ApiError(409, "INVALID_TRANSITION", "只有新建状态的工单可以受理")
        first_response = row["first_response_at"] or now_iso
        with _tx(conn):
            conn.execute(
                "UPDATE tickets SET status = 'in_progress', assignee_id = ?, first_response_at = ?, updated_at = ?"
                " WHERE id = ?",
                (int(user["id"]), first_response, now_iso, int(row["id"])),
            )
            add_event(
                conn,
                int(row["id"]),
                int(user["id"]),
                "claimed",
                from_value="new",
                to_value="in_progress",
                created_at=now_iso,
            )
        return {"ticket": row_to_item(require_ticket(conn, code), now, detail=True)}

    @app.post("/api/tickets/{code}/priority")
    def change_priority(
        code: str,
        payload: PriorityPayload,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        _require_open(row)
        _require_staff(user)
        old_priority = row["priority"]
        new_priority = payload.priority
        # BR-03：改优先级按 created_at 重算两个截止时间
        response_due, resolve_due = compute_due(row["created_at"], new_priority)
        with _tx(conn):
            conn.execute(
                "UPDATE tickets SET priority = ?, sla_response_due = ?, sla_resolve_due = ?, updated_at = ?"
                " WHERE id = ?",
                (new_priority, response_due, resolve_due, now_iso, int(row["id"])),
            )
            if old_priority != new_priority:
                add_event(
                    conn,
                    int(row["id"]),
                    int(user["id"]),
                    "priority_changed",
                    from_value=old_priority,
                    to_value=new_priority,
                    created_at=now_iso,
                )
        return {"ticket": row_to_item(require_ticket(conn, code), now, detail=True)}

    @app.post("/api/tickets/{code}/assign")
    def assign_ticket(
        code: str,
        payload: AssignPayload,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        _require_open(row)
        _require_staff(user)
        target_id = payload.assignee_id
        target = None
        if target_id is not None:
            target = conn.execute(
                "SELECT id, display_name, role FROM users WHERE id = ?", (int(target_id),)
            ).fetchone()
            if target is None or target["role"] not in STAFF_ROLES:
                message = "指派的受理人不存在或不可受理工单"
                raise ApiError(400, "VALIDATION_ERROR", message, {"assignee_id": message})
        old_id = row["assignee_id"]
        old_name = row["assignee_name"]
        if old_id == target_id:
            return {"ticket": row_to_item(row, now, detail=True)}
        with _tx(conn):
            conn.execute(
                "UPDATE tickets SET assignee_id = ?, updated_at = ? WHERE id = ?",
                (target_id, now_iso, int(row["id"])),
            )
            if target is None:
                add_event(
                    conn,
                    int(row["id"]),
                    int(user["id"]),
                    "unassigned",
                    from_value=old_name,
                    to_value=None,
                    created_at=now_iso,
                )
            else:
                add_event(
                    conn,
                    int(row["id"]),
                    int(user["id"]),
                    "assigned",
                    from_value=old_name,
                    to_value=target["display_name"],
                    created_at=now_iso,
                )
        return {"ticket": row_to_item(require_ticket(conn, code), now, detail=True)}

    @app.post("/api/tickets/{code}/resolve")
    def resolve_ticket(
        code: str,
        payload: ResolvePayload,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        _require_open(row)
        _require_staff(user)
        if row["status"] != "in_progress":
            raise ApiError(409, "INVALID_TRANSITION", "只有处理中的工单可以标记为已解决")
        with _tx(conn):
            conn.execute(
                "UPDATE tickets SET status = 'resolved', resolved_at = ?, resolution_note = ?, updated_at = ?"
                " WHERE id = ?",
                (now_iso, payload.resolution_note, now_iso, int(row["id"])),
            )
            add_event(
                conn,
                int(row["id"]),
                int(user["id"]),
                "resolved",
                from_value="in_progress",
                to_value="resolved",
                note=payload.resolution_note,
                created_at=now_iso,
            )
        return {"ticket": row_to_item(require_ticket(conn, code), now, detail=True)}

    @app.post("/api/tickets/{code}/close")
    def close_ticket(
        code: str,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        _require_open(row)
        _require_requester(row, user, "只有工单提交人可以关闭工单")
        if row["status"] != "resolved":
            raise ApiError(409, "INVALID_TRANSITION", "只有已解决的工单可以关闭")
        with _tx(conn):
            conn.execute(
                "UPDATE tickets SET status = 'closed', closed_at = ?, updated_at = ? WHERE id = ?",
                (now_iso, now_iso, int(row["id"])),
            )
            add_event(
                conn,
                int(row["id"]),
                int(user["id"]),
                "closed",
                from_value="resolved",
                to_value="closed",
                created_at=now_iso,
            )
        return {"ticket": row_to_item(require_ticket(conn, code), now, detail=True)}

    @app.post("/api/tickets/{code}/reopen")
    def reopen_ticket(
        code: str,
        payload: ReopenPayload,
        user: dict = Depends(current_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        now = utcnow()
        now_iso = iso(now)
        row = require_ticket(conn, code)
        _require_open(row)
        _require_requester(row, user, "只有工单提交人可以重新打开工单")
        if row["status"] != "resolved":
            raise ApiError(409, "INVALID_TRANSITION", "只有已解决的工单可以重新打开")
        with _tx(conn):
            conn.execute(
                "UPDATE tickets SET status = 'in_progress', resolved_at = NULL, resolution_note = NULL,"
                " updated_at = ? WHERE id = ?",
                (now_iso, int(row["id"])),
            )
            add_event(
                conn,
                int(row["id"]),
                int(user["id"]),
                "reopened",
                from_value="resolved",
                to_value="in_progress",
                note=payload.reason,
                created_at=now_iso,
            )
        return {"ticket": row_to_item(require_ticket(conn, code), now, detail=True)}

    # ---- 概览指标（仅负责人；口径与工作台列表完全一致） ----
    @app.get("/api/metrics/overview")
    def metrics_overview(
        request: Request,
        user: dict = Depends(manager_user),
        conn: sqlite3.Connection = Depends(get_db),
    ) -> dict:
        raw_days = str(request.query_params.get("days") or "").strip()
        if raw_days == "":
            days = DEFAULT_OVERVIEW_DAYS
        else:
            message = "days 必须为 1–30 的整数"
            try:
                days = int(raw_days)
            except ValueError:
                raise ApiError(400, "VALIDATION_ERROR", message, {"days": message}) from None
            if days < 1 or days > MAX_OVERVIEW_DAYS:
                raise ApiError(400, "VALIDATION_ERROR", message, {"days": message})
        return build_overview(conn, utcnow(), days)

    # ---- 静态资源与首页（同源托管，无构建链、无 CDN） ----
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> Response:
        if index_file.is_file():
            return FileResponse(str(index_file), media_type="text/html; charset=utf-8")
        return HTMLResponse(FALLBACK_HTML)

    return app


app = create_app()

"""DeskFlow 业务服务层：SLA 唯一实现、响应序列化、事件/评论读取。

契约源：product/contracts.md §1.7（SLA 口径）、§2（响应结构）。
关键约束：SLA 计算只在本文件 build_sla() 一处实现（RISK-04）；列表、详情、概览全部复用。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from .core import NEAR_RATIO, SLA_TARGET_HOURS, STAFF_ROLES, ApiError, iso, parse_iso

TICKET_SELECT = """
SELECT t.id, t.code, t.title, t.description, t.category, t.priority, t.status,
       t.requester_id, t.assignee_id, t.created_at, t.updated_at,
       t.first_response_at, t.resolved_at, t.closed_at, t.resolution_note,
       t.sla_response_due, t.sla_resolve_due,
       ru.display_name AS requester_name, ru.role AS requester_role,
       au.display_name AS assignee_name, au.role AS assignee_role
FROM tickets t
JOIN users ru ON ru.id = t.requester_id
LEFT JOIN users au ON au.id = t.assignee_id
"""

EVENT_SELECT = """
SELECT e.id, e.ticket_id, e.actor_id, e.action, e.from_value, e.to_value, e.note,
       e.visibility, e.created_at, u.display_name AS actor_name, u.role AS actor_role
FROM ticket_events e
JOIN users u ON u.id = e.actor_id
"""

COMMENT_SELECT = """
SELECT c.id, c.ticket_id, c.author_id, c.body, c.is_internal, c.created_at,
       u.display_name AS author_name, u.role AS author_role
FROM comments c
JOIN users u ON u.id = c.author_id
"""


def _get(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except (IndexError, KeyError):
        return default


def compute_due(created_at: str, priority: str) -> tuple[str, str]:
    """按 BR-03 优先级目标，从 created_at 计算 (首次响应截止, 解决截止)。"""
    response_hours, resolve_hours = SLA_TARGET_HOURS.get(priority, SLA_TARGET_HOURS["medium"])
    created = parse_iso(created_at)
    return (
        iso(created + timedelta(hours=response_hours)),
        iso(created + timedelta(hours=resolve_hours)),
    )


def build_sla(row: Any, now: datetime) -> dict:
    """SLA 派生统计（唯一实现）。

    - new → 看首次响应截止；in_progress → 看解决截止；resolved/closed → risk=none 且不参与 SLA 计数；
    - remaining < 0 → breached；remaining_ratio < 0.25 → near；否则 ok。
    """
    priority = str(_get(row, "priority") or "medium")
    response_hours, resolve_hours = SLA_TARGET_HOURS.get(priority, SLA_TARGET_HOURS["medium"])
    response_due = str(_get(row, "sla_response_due") or "")
    resolve_due = str(_get(row, "sla_resolve_due") or "")
    status = str(_get(row, "status") or "new")
    if status == "new":
        active, window_seconds = response_due, response_hours * 3600
    elif status == "in_progress":
        active, window_seconds = resolve_due, resolve_hours * 3600
    else:
        active, window_seconds = "", resolve_hours * 3600
    remaining: int | None = None
    ratio: float | None = None
    risk = "none"
    if active:
        remaining = int(round((parse_iso(active) - now).total_seconds()))
        ratio = round(remaining / window_seconds, 4) if window_seconds else None
        if remaining < 0:
            risk = "breached"
        elif ratio is not None and ratio < NEAR_RATIO:
            risk = "near"
        else:
            risk = "ok"
    first_response = _get(row, "first_response_at")
    resolved_at = _get(row, "resolved_at")
    response_dt = parse_iso(response_due) if response_due else now
    resolve_dt = parse_iso(resolve_due) if resolve_due else now
    return {
        "response_due": response_due or None,
        "resolve_due": resolve_due or None,
        "active_deadline": active or None,
        "remaining_seconds": remaining,
        "remaining_ratio": ratio,
        "risk": risk,
        "breached_response": (parse_iso(first_response) > response_dt) if first_response else (now > response_dt),
        "breached_resolve": (parse_iso(resolved_at) > resolve_dt) if resolved_at else (now > resolve_dt),
    }


def row_to_item(row: Any, now: datetime, detail: bool = False) -> dict:
    """工单行 → API 响应对象。列表项不含 description / resolution_note。"""
    assignee_id = _get(row, "assignee_id")
    item: dict[str, Any] = {
        "id": _get(row, "id"),
        "code": _get(row, "code"),
        "title": _get(row, "title"),
        "category": _get(row, "category"),
        "priority": _get(row, "priority"),
        "status": _get(row, "status"),
        "requester": {
            "id": _get(row, "requester_id"),
            "display_name": _get(row, "requester_name"),
            "role": _get(row, "requester_role"),
        },
        "requester_name": _get(row, "requester_name"),
        "assignee": (
            {
                "id": assignee_id,
                "display_name": _get(row, "assignee_name"),
                "role": _get(row, "assignee_role"),
            }
            if assignee_id
            else None
        ),
        "assignee_name": _get(row, "assignee_name"),
        "created_at": _get(row, "created_at"),
        "updated_at": _get(row, "updated_at"),
        "resolved_at": _get(row, "resolved_at"),
        "sla": build_sla(row, now),
    }
    if detail:
        item.update(
            {
                "description": _get(row, "description"),
                "resolution_note": _get(row, "resolution_note"),
                "first_response_at": _get(row, "first_response_at"),
                "closed_at": _get(row, "closed_at"),
            }
        )
    return item


def event_to_dict(row: Any) -> dict:
    return {
        "id": _get(row, "id"),
        "ticket_id": _get(row, "ticket_id"),
        "action": _get(row, "action"),
        "actor": {
            "id": _get(row, "actor_id"),
            "display_name": _get(row, "actor_name"),
            "role": _get(row, "actor_role"),
        },
        "actor_name": _get(row, "actor_name"),
        "from_value": _get(row, "from_value"),
        "to_value": _get(row, "to_value"),
        "note": _get(row, "note"),
        "visibility": _get(row, "visibility"),
        "is_internal": _get(row, "visibility") == "internal",
        "created_at": _get(row, "created_at"),
    }


def comment_to_dict(row: Any) -> dict:
    internal = bool(_get(row, "is_internal"))
    return {
        "id": _get(row, "id"),
        "ticket_id": _get(row, "ticket_id"),
        "author": {
            "id": _get(row, "author_id"),
            "display_name": _get(row, "author_name"),
            "role": _get(row, "author_role"),
        },
        "author_name": _get(row, "author_name"),
        "body": _get(row, "body"),
        "is_internal": internal,
        "visibility": "internal" if internal else "public",
        "created_at": _get(row, "created_at"),
    }


def add_event(
    conn: sqlite3.Connection,
    ticket_id: int,
    actor_id: int,
    action: str,
    *,
    from_value: str | None = None,
    to_value: str | None = None,
    note: str | None = None,
    visibility: str = "public",
    created_at: str,
) -> None:
    conn.execute(
        "INSERT INTO ticket_events (ticket_id, actor_id, action, from_value, to_value, note, visibility, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (ticket_id, actor_id, action, from_value, to_value, note, visibility, created_at),
    )


def fetch_ticket(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return conn.execute(TICKET_SELECT + " WHERE t.code = ? COLLATE NOCASE", (str(code).strip(),)).fetchone()


def require_ticket(conn: sqlite3.Connection, code: str) -> sqlite3.Row:
    row = fetch_ticket(conn, code)
    if row is None:
        raise ApiError(404, "NOT_FOUND", "工单不存在或已被移除")
    return row


def can_see_internal(user: dict) -> bool:
    """内部备注与 internal 事件仅 agent/manager 可见（AC-012）。"""
    return user.get("role") in STAFF_ROLES


def require_view(row: Any, user: dict) -> None:
    """提交人可看自己的工单；其他员工 403 且不泄露任何内容（AC-007）。"""
    if can_see_internal(user):
        return
    if int(_get(row, "requester_id") or 0) != int(user["id"]):
        raise ApiError(403, "FORBIDDEN", "你没有权限访问该工单")


def list_events(conn: sqlite3.Connection, ticket_id: int, include_internal: bool) -> list[dict]:
    rows = conn.execute(
        EVENT_SELECT + " WHERE e.ticket_id = ? AND (? = 1 OR e.visibility = 'public')"
        " ORDER BY e.created_at ASC, e.id ASC",
        (ticket_id, 1 if include_internal else 0),
    ).fetchall()
    return [event_to_dict(r) for r in rows]


def list_comments(conn: sqlite3.Connection, ticket_id: int, include_internal: bool) -> list[dict]:
    rows = conn.execute(
        COMMENT_SELECT + " WHERE c.ticket_id = ? AND (? = 1 OR c.is_internal = 0)"
        " ORDER BY c.created_at ASC, c.id ASC",
        (ticket_id, 1 if include_internal else 0),
    ).fetchall()
    return [comment_to_dict(r) for r in rows]

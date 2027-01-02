"""User audit logging and audit query mixin."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from ..db import utc_now
from .models import to_audit_out
from .session import Principal

AUDIT_COLUMNS = (
    "id, ts, actor_id, actor_name, actor_role, action, target_id, target_name, result, detail_json, ip"
)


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




class UserAuditMixin:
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

"""Run task ledger persistence mixin."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from .helpers import utc_now


class TasksMixin:
    def _task_public(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "run_id": row["run_id"],
            "title": row["title"],
            "status": row["status"],
            "acceptance_criteria": row["acceptance_criteria"],
            "evidence": row["evidence"],
            "blocked_reason": row["blocked_reason"],
            "position": int(row["position"] or 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_tasks(self, run_id: str, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Append tasks to the run ledger; blank titles are skipped."""
        from ..task_ledger import TASK_STATUSES

        now = utc_now()
        created: list[dict[str, Any]] = []
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), 0) AS p FROM run_tasks WHERE run_id = ?", (run_id,)
            ).fetchone()
            position = int(row["p"] or 0) if row is not None else 0
            for item in tasks:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                status = str(item.get("status") or "pending").strip().lower()
                if status not in TASK_STATUSES:
                    status = "pending"
                task_id = f"task-{uuid.uuid4().hex[:8]}"
                position += 1
                conn.execute(
                    """
                    INSERT INTO run_tasks (id, run_id, title, status, acceptance_criteria, evidence,
                                           blocked_reason, position, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        run_id,
                        title[:300],
                        status,
                        str(item.get("acceptance_criteria") or "")[:800],
                        str(item.get("evidence") or "")[:2000],
                        str(item.get("blocked_reason") or "")[:800],
                        position,
                        now,
                        now,
                    ),
                )
                created.append(
                    {
                        "id": task_id,
                        "run_id": run_id,
                        "title": title[:300],
                        "status": status,
                        "acceptance_criteria": str(item.get("acceptance_criteria") or "")[:800],
                        "evidence": str(item.get("evidence") or "")[:2000],
                        "blocked_reason": str(item.get("blocked_reason") or "")[:800],
                        "position": position,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
        return created

    def update_task(
        self,
        run_id: str,
        task_id: str,
        *,
        status: str | None = None,
        evidence: str | None = None,
        blocked_reason: str | None = None,
        title: str | None = None,
        acceptance_criteria: str | None = None,
    ) -> dict[str, Any] | None:
        """Patch one ledger task; returns the updated row or ``None`` when not found."""
        from ..task_ledger import TASK_STATUSES

        existing = self.get_task(run_id, task_id)
        if existing is None:
            return None
        new_status = existing["status"]
        if status is not None:
            candidate = str(status).strip().lower()
            if candidate not in TASK_STATUSES:
                raise ValueError(f"不支持的任务状态: {status}（允许 {', '.join(TASK_STATUSES)}）")
            new_status = candidate
        new_evidence = existing["evidence"] if evidence is None else str(evidence)[:2000]
        new_reason = existing["blocked_reason"] if blocked_reason is None else str(blocked_reason)[:800]
        new_title = existing["title"] if title is None else (str(title).strip()[:300] or existing["title"])
        new_criteria = (
            existing["acceptance_criteria"]
            if acceptance_criteria is None
            else str(acceptance_criteria)[:800]
        )
        if new_status == "blocked" and not new_reason.strip():
            raise ValueError("状态改为 blocked 时必须提供 blocked_reason，说明卡在哪里")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE run_tasks
                   SET title = ?, status = ?, acceptance_criteria = ?, evidence = ?,
                       blocked_reason = ?, updated_at = ?
                 WHERE run_id = ? AND id = ?
                """,
                (
                    new_title,
                    new_status,
                    new_criteria,
                    new_evidence,
                    new_reason,
                    utc_now(),
                    run_id,
                    task_id,
                ),
            )
        return self.get_task(run_id, task_id)

    def get_task(self, run_id: str, task_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute(
                "SELECT * FROM run_tasks WHERE run_id = ? AND id = ?", (run_id, task_id)
            ).fetchone()
        return self._task_public(row) if row is not None else None

    def list_tasks(self, run_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM run_tasks WHERE run_id = ? ORDER BY position ASC, created_at ASC", (run_id,)
            ).fetchall()
        return [self._task_public(row) for row in rows]

    def open_tasks(self, run_id: str) -> list[dict[str, Any]]:
        """Tasks still blocking completion (pending / in_progress)."""
        return [task for task in self.list_tasks(run_id) if task["status"] in {"pending", "in_progress"}]


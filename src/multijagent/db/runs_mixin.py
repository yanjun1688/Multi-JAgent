"""Runs, conversation turns, and subagents persistence mixin."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..models import TaskBrief
from .helpers import (
    _RUN_PUBLIC_COLS,
    _SUBAGENT_PUBLIC_COLS,
    _artifact_public,
    _event_public,
    _extract_conversation,
    _loads,
    _pid_alive,
    _subagent_message_public,
    _subagent_public,
    utc_now,
)


class RunsMixin:
    def create_run(
        self,
        *,
        run_id: str,
        brief: TaskBrief,
        provider: str,
        model: str,
        workspace_path: str,
        permission_mode: str = "workspace_write",
        worker_pid: int | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (id, title, task_json, provider, model, status, workspace_path, permission_mode, worker_pid, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    brief.title,
                    brief.model_dump_json(),
                    provider,
                    model,
                    workspace_path,
                    permission_mode,
                    worker_pid,
                    now,
                    now,
                ),
            )
        return self.get_run(run_id) or {}

    def _run_public(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "brief": _loads(row["task_json"], {}),
            "provider": row["provider"],
            "model": row["model"],
            "status": row["status"],
            "current_stage": row["current_stage"],
            "error": row["error"],
            "final_response": row["final_response"],
            "workspace_path": row["workspace_path"],
            "permission_mode": dict(row).get("permission_mode", "workspace_write"),
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
            "finished_at": row["finished_at"],
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "cancel_requested": bool(row["cancel_requested"]),
            "owner_id": dict(row).get("owner_id", "local"),
            "department": dict(row).get("department", "研发部"),
            "meta": _loads(row["meta_json"], {}),
        }

    def get_run(self, run_id: str, *, include_events: bool = True) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute(f"SELECT {_RUN_PUBLIC_COLS} FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            run = self._run_public(row)
            latest_artifacts = conn.execute(
                """
                SELECT a.* FROM artifacts a
                JOIN (
                    SELECT stage_id, name, MAX(version) AS max_version
                    FROM artifacts WHERE run_id = ? GROUP BY stage_id, name
                ) latest
                  ON a.stage_id = latest.stage_id
                 AND a.name = latest.name
                 AND a.version = latest.max_version
                WHERE a.run_id = ?
                ORDER BY a.id
                """,
                (run_id, run_id),
            ).fetchall()
            run["artifacts"] = [_artifact_public(item) for item in latest_artifacts]
            subagents = conn.execute(
                f"SELECT {_SUBAGENT_PUBLIC_COLS} FROM subagents WHERE run_id = ? ORDER BY created_at, id",
                (run_id,),
            ).fetchall()
            run["subagents"] = [_subagent_public(item) for item in subagents]
            subagent_msgs = conn.execute(
                "SELECT * FROM subagent_messages WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
            run["subagent_messages"] = [_subagent_message_public(item) for item in subagent_msgs]
            events = []
            if include_events:
                events = [
                    _event_public(item)
                    for item in conn.execute(
                        "SELECT * FROM events WHERE run_id = ? ORDER BY id", (run_id,)
                    ).fetchall()
                ]
                run["event_count"] = len(events)
                followup_events = [e for e in events if e.get("type") == "run_followup_queued"]
            else:
                run["event_count"] = conn.execute(
                    "SELECT COUNT(*) FROM events WHERE run_id = ?", (run_id,)
                ).fetchone()[0]
                followup_events = [
                    _event_public(item)
                    for item in conn.execute(
                        "SELECT * FROM events WHERE run_id = ? AND type = 'run_followup_queued' ORDER BY id",
                        (run_id,),
                    ).fetchall()
                ]
            run["events"] = events
            transcript = [
                {
                    "role": turn["role"],
                    "kind": turn["kind"],
                    "content": turn["content"],
                    "ts": turn["ts"],
                }
                for turn in conn.execute(
                    "SELECT role, kind, content, ts FROM conversation_turns WHERE run_id = ? ORDER BY id",
                    (run_id,),
                ).fetchall()
            ]
            # New runs (and backfilled ones) use the durable transcript. Runs created
            # before this table existed still fall back to the legacy reconstruction.
            run["conversation"] = transcript or _extract_conversation(row, followup_events)
            return run

    def delete_run(self, run_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            return bool(cursor.rowcount)

    def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                """
                SELECT r.id, r.title, r.task_json, r.provider, r.model, r.status,
                       r.current_stage, r.error, r.final_response, r.workspace_path,
                       r.permission_mode, r.created_at, r.started_at, r.updated_at,
                       r.finished_at, r.input_tokens, r.output_tokens, r.cancel_requested,
                       r.owner_id, r.department, r.meta_json,
                       (SELECT COUNT(*) FROM artifacts a WHERE a.run_id = r.id) AS artifact_count,
                       (SELECT COUNT(*) FROM subagents sa WHERE sa.run_id = r.id) AS subagent_count,
                       (SELECT COUNT(*) FROM subagents sa WHERE sa.run_id = r.id AND sa.status = 'completed') AS completed_subagents,
                       (SELECT COUNT(*) FROM events e WHERE e.run_id = r.id) AS event_count
                FROM runs r
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT ?
                """,
                (max(1, min(limit, 500)),),
            ).fetchall()
            result = []
            for row in rows:
                item = self._run_public(row)
                item["artifact_count"] = row["artifact_count"]
                item["subagent_count"] = row["subagent_count"]
                item["completed_subagents"] = row["completed_subagents"]
                item["event_count"] = row["event_count"]
                result.append(item)
            return result

    def set_run_queued(self, run_id: str) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs SET status = 'queued', error = NULL, finished_at = NULL, cancel_requested = 0,
                                worker_pid = NULL,
                                updated_at = ? WHERE id = ?
                """,
                (now, run_id),
            )

    def mark_run_running(self, run_id: str) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs SET status = 'running', error = NULL,
                                started_at = COALESCE(started_at, ?),
                                finished_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (now, now, run_id),
            )

    def request_cancel(self, run_id: str) -> bool:
        now = utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE runs SET cancel_requested = 1, updated_at = ?
                WHERE id = ? AND status IN ('queued', 'running')
                """,
                (now, run_id),
            )
            return bool(cursor.rowcount)

    def is_cancel_requested(self, run_id: str) -> bool:
        with self._read() as conn:
            row = conn.execute("SELECT cancel_requested FROM runs WHERE id = ?", (run_id,)).fetchone()
            return bool(row is not None and row["cancel_requested"])

    def set_run_permission_mode(self, run_id: str, permission_mode: str) -> dict[str, Any] | None:
        now = utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE runs SET permission_mode = ?, updated_at = ? WHERE id = ?",
                (permission_mode, now, run_id),
            )
            if not cursor.rowcount:
                return None
        return self.get_run(run_id)

    def rename_run(self, run_id: str, title: str) -> dict[str, Any] | None:
        now = utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE runs SET title = ?, updated_at = ? WHERE id = ?",
                (title, now, run_id),
            )
            if not cursor.rowcount:
                return None
        return self.get_run(run_id)

    def update_run_meta(self, run_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            row = conn.execute("SELECT meta_json FROM runs WHERE id = ?", (run_id,)).fetchone()
            current = _loads(row["meta_json"], {}) if row is not None else {}
            if not isinstance(current, dict):
                current = {}
            merged = {**current, **patch}
            conn.execute(
                "UPDATE runs SET meta_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(merged, ensure_ascii=False), now, run_id),
            )
        return merged

    def set_run_awaiting_plan(self, run_id: str, plan: dict[str, Any], summary_md: str) -> None:
        now = utc_now()
        with self._connect() as conn:
            row = conn.execute("SELECT meta_json FROM runs WHERE id = ?", (run_id,)).fetchone()
            current = _loads(row["meta_json"], {}) if row is not None else {}
            if not isinstance(current, dict):
                current = {}
            merged = {
                **current,
                "plan": plan,
                "plan_status": "awaiting_approval",
                "plan_approved": False,
            }
            conn.execute(
                """
                UPDATE runs SET status = 'awaiting_plan', current_stage = 'plan-review',
                                final_response = ?, meta_json = ?, worker_pid = NULL,
                                error = NULL, updated_at = ?
                WHERE id = ?
                """,
                (summary_md, json.dumps(merged, ensure_ascii=False), now, run_id),
            )

    def save_run_messages(self, run_id: str, messages: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET messages_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(messages, ensure_ascii=False), utc_now(), run_id),
            )

    def get_run_messages(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT messages_json FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return []
            loaded = _loads(row["messages_json"], [])
            return loaded if isinstance(loaded, list) else []

    # -------------------------------------------------------- conversation log
    # ``messages_json`` is a rolling prompt window: the DSH-style context
    # manager (prune_tool_results / summary checkpoints) replaces old messages
    # in it. The public conversation must instead be append-only so old turns
    # keep their position.
    def list_conversation_turns(self, run_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT role, kind, content, ts FROM conversation_turns WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
            return [
                {"role": row["role"], "kind": row["kind"], "content": row["content"], "ts": row["ts"]}
                for row in rows
            ]

    def has_conversation_turns(self, run_id: str) -> bool:
        with self._read() as conn:
            row = conn.execute(
                "SELECT 1 FROM conversation_turns WHERE run_id = ? LIMIT 1",
                (run_id,),
            ).fetchone()
            return row is not None

    def append_conversation_turn(
        self,
        run_id: str,
        *,
        role: str,
        kind: str,
        content: str,
        ts: str | None = None,
    ) -> int | None:
        text = str(content or "")
        if not text.strip():
            return None
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO conversation_turns (run_id, role, kind, content, ts) VALUES (?, ?, ?, ?, ?)",
                (run_id, role, kind, text, ts or utc_now()),
            )
            return int(cursor.lastrowid) if cursor.lastrowid is not None else None

    def seed_conversation_turns(self, run_id: str, turns: list[dict[str, Any]]) -> int:
        """Materialise a legacy conversation once, without overwriting a live transcript."""
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM conversation_turns WHERE run_id = ? LIMIT 1", (run_id,)
            ).fetchone()
            if exists is not None:
                return 0
            inserted = 0
            for turn in turns:
                if not isinstance(turn, dict):
                    continue
                role = turn.get("role")
                content = str(turn.get("content") or "")
                if role not in {"user", "assistant"} or not content.strip():
                    continue
                conn.execute(
                    "INSERT INTO conversation_turns (run_id, role, kind, content, ts) VALUES (?, ?, ?, ?, ?)",
                    (run_id, role, str(turn.get("kind") or ""), content, turn.get("ts")),
                )
                inserted += 1
            return inserted

    def finish_run(self, run_id: str, status: str, error: str | None = None) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs SET status = ?, error = ?, finished_at = ?, updated_at = ?,
                                worker_pid = NULL WHERE id = ?
                """,
                (status, error, now, now, run_id),
            )
            if status in {"failed", "cancelled", "interrupted"}:
                sa_status = status if status in {"cancelled", "interrupted"} else "failed"
                conn.execute(
                    """
                    UPDATE subagents
                    SET status = ?,
                        finished_at = COALESCE(finished_at, ?),
                        error = COALESCE(error, ?)
                    WHERE run_id = ? AND status IN ('queued', 'running', 'waiting')
                    """,
                    (sa_status, now, error or f"run_{status}", run_id),
                )

    def set_worker_pid(self, run_id: str, pid: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET worker_pid = ?, updated_at = ? WHERE id = ?",
                (int(pid), utc_now(), run_id),
            )

    def get_worker_pid(self, run_id: str) -> int | None:
        """Return the recorded owner pid for a run, or None when unowned."""
        with self._read() as conn:
            row = conn.execute("SELECT worker_pid FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["worker_pid"] is None:
                return None
            return int(row["worker_pid"])

    def worker_alive(self, run_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT worker_pid FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["worker_pid"] is None:
                return False
            return _pid_alive(int(row["worker_pid"]))

    def get_run_cost_usd(self, run_id: str) -> float:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT data_json FROM events WHERE run_id = ? AND type = 'llm_call'",
                (run_id,),
            ).fetchall()
        total = 0.0
        for row in rows:
            data = _loads(row["data_json"], {})
            if isinstance(data, dict):
                try:
                    total += float(data.get("cost_usd") or 0.0)
                except (TypeError, ValueError):
                    continue
        return total

    def recover_interrupted(self) -> int:
        now = utc_now()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, worker_pid FROM runs WHERE status IN ('queued', 'running')"
            ).fetchall()
            # A worker may live in another process (CLI + dashboard share SQLite).
            # Only records without a live owner are stale and safe to interrupt.
            stale = [
                row["id"]
                for row in rows
                if row["worker_pid"] is None or not _pid_alive(int(row["worker_pid"]))
            ]
            for run_id in stale:
                conn.execute(
                    """
                    UPDATE runs SET status = 'interrupted', updated_at = ?, worker_pid = NULL,
                           error = COALESCE(error, '服务进程中断，可从当前阶段恢复')
                    WHERE id = ? AND status IN ('queued', 'running')
                    """,
                    (now, run_id),
                )
                conn.execute(
                    "UPDATE subagents SET status = 'interrupted' WHERE run_id = ? AND status IN ('queued', 'running')",
                    (run_id,),
                )
            return len(stale)

    def add_tokens(
        self,
        run_id: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        if input_tokens <= 0 and output_tokens <= 0 and cached_tokens <= 0 and cost_usd <= 0.0:
            return
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ?,
                                cached_tokens = cached_tokens + ?, cost_usd = cost_usd + ?,
                                updated_at = ? WHERE id = ?
                """,
                (input_tokens, output_tokens, cached_tokens, cost_usd, utc_now(), run_id),
            )

    def set_run_workspace(self, run_id: str, workspace_path: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET workspace_path = ?, updated_at = ? WHERE id = ?",
                (workspace_path, utc_now(), run_id),
            )
        return self.get_run(run_id)


    def set_run_current_agent(self, run_id: str, agent_label: str | None) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET current_stage = ?, updated_at = ? WHERE id = ?",
                (agent_label, now, run_id),
            )

    def set_run_final_response(self, run_id: str, final_response: str) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET final_response = ?, updated_at = ? WHERE id = ?",
                (final_response, now, run_id),
            )

    def create_subagent(
        self,
        *,
        subagent_id: str,
        run_id: str,
        parent_id: str | None,
        agent_type: str,
        role: str,
        task: str,
        write_scope: list[str],
        depth: int,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO subagents (
                    id, run_id, parent_id, agent_type, role, task, write_scope_json,
                    depth, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)
                """,
                (
                    subagent_id,
                    run_id,
                    parent_id,
                    agent_type,
                    role,
                    task,
                    json.dumps(write_scope, ensure_ascii=False),
                    depth,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM subagents WHERE id = ?", (subagent_id,)).fetchone()
            assert row is not None
            return _subagent_public(row)

    def start_subagent(self, subagent_id: str) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE subagents SET status = 'running', started_at = COALESCE(started_at, ?) WHERE id = ?",
                (now, subagent_id),
            )

    def update_subagent_progress(
        self,
        subagent_id: str,
        *,
        turns: int,
        files_changed: list[str],
        artifacts: list[str],
        messages: list[dict[str, Any]],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE subagents
                SET turns = ?, files_changed_json = ?, artifacts_json = ?, messages_json = ?
                WHERE id = ?
                """,
                (
                    turns,
                    json.dumps(files_changed, ensure_ascii=False),
                    json.dumps(artifacts, ensure_ascii=False),
                    json.dumps(messages, ensure_ascii=False),
                    subagent_id,
                ),
            )

    def add_subagent_tokens(
        self,
        run_id: str,
        subagent_id: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
    ) -> None:
        if input_tokens <= 0 and output_tokens <= 0 and cached_tokens <= 0:
            return
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE subagents
                SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ?
                WHERE id = ?
                """,
                (input_tokens, output_tokens, subagent_id),
            )
            conn.execute(
                """
                UPDATE runs
                SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ?,
                    cached_tokens = cached_tokens + ?, updated_at = ?
                WHERE id = ?
                """,
                (input_tokens, output_tokens, cached_tokens, now, run_id),
            )

    def finish_subagent(
        self,
        subagent_id: str,
        *,
        status: str,
        summary: str,
        reply: str,
        files_changed: list[str],
        artifacts: list[str],
        turns: int,
        messages: list[dict[str, Any]],
        error: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE subagents
                SET status = ?, summary = ?, reply = ?, files_changed_json = ?, artifacts_json = ?,
                    turns = ?, messages_json = ?, error = ?, finished_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    summary[:2000],
                    reply[:20000],
                    json.dumps(files_changed, ensure_ascii=False),
                    json.dumps(artifacts, ensure_ascii=False),
                    turns,
                    json.dumps(messages, ensure_ascii=False),
                    error[:2000] if error else None,
                    now,
                    subagent_id,
                ),
            )
            row = conn.execute("SELECT * FROM subagents WHERE id = ?", (subagent_id,)).fetchone()
            assert row is not None
            return _subagent_public(row)

    def get_subagent(self, subagent_id: str, *, include_messages: bool = False) -> dict[str, Any] | None:
        cols = "*" if include_messages else _SUBAGENT_PUBLIC_COLS
        with self._read() as conn:
            row = conn.execute(f"SELECT {cols} FROM subagents WHERE id = ?", (subagent_id,)).fetchone()
            if row is None:
                return None
            return _subagent_public(row, include_messages=include_messages)

    def list_subagents(self, run_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT {_SUBAGENT_PUBLIC_COLS} FROM subagents WHERE run_id = ? ORDER BY created_at, id",
                (run_id,),
            ).fetchall()
            return [_subagent_public(row) for row in rows]

    def add_subagent_message(
        self,
        run_id: str,
        subagent_id: str,
        *,
        direction: str,
        sender: str,
        recipient: str,
        content: str,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO subagent_messages (run_id, subagent_id, ts, direction, sender, recipient, content)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, subagent_id, now, direction, sender, recipient, content),
            )
            row = conn.execute("SELECT * FROM subagent_messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
            assert row is not None
            return _subagent_message_public(row)

    def list_subagent_messages(self, run_id: str, subagent_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if subagent_id is not None:
                rows = conn.execute(
                    "SELECT * FROM subagent_messages WHERE run_id = ? AND subagent_id = ? ORDER BY id",
                    (run_id, subagent_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM subagent_messages WHERE run_id = ? ORDER BY id", (run_id,)
                ).fetchall()
            return [_subagent_message_public(row) for row in rows]


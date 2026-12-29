"""SQLite persistence: runs, stages, artifact metadata and the audit journal."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import TaskBrief
from .pipeline import STAGE_IDS


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _artifact_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "stage_id": row["stage_id"],
        "version": row["version"],
        "name": row["name"],
        "title": row["title"],
        "media_type": row["media_type"],
        "size": row["size"],
        "sha256": row["sha256"],
        "created_at": row["created_at"],
        "url": f"/api/artifacts/{row['id']}",
    }


def _event_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "ts": row["ts"],
        "type": row["type"],
        "stage_id": row["stage_id"],
        "agent": row["agent"],
        "message": row["message"],
        "data": _loads(row["data_json"], {}),
    }


class Database:
    """Small repository with one short-lived connection per operation.

    Every write is committed immediately, so a dashboard restart never loses
    audit evidence. WAL mode keeps polling reads responsive during a run.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self) -> Iterable[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    task_json TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_stage TEXT,
                    error TEXT,
                    workspace_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    worker_pid INTEGER,
                    meta_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS stages (
                    run_id TEXT NOT NULL,
                    stage_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempt INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    handoff TEXT NOT NULL DEFAULT '',
                    started_at TEXT,
                    finished_at TEXT,
                    checks_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (run_id, stage_id),
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    stage_id TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    path TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (run_id, stage_id, version, name),
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    type TEXT NOT NULL,
                    stage_id TEXT,
                    agent TEXT,
                    message TEXT NOT NULL,
                    data_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_artifacts_run ON artifacts(run_id, stage_id);
                CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
                """
            )
            # Additive, idempotent migration for databases created before v2.0.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "cancel_requested" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
            if "worker_pid" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN worker_pid INTEGER")

    # ------------------------------------------------------------------ runs
    def create_run(
        self,
        *,
        run_id: str,
        brief: TaskBrief,
        provider: str,
        model: str,
        workspace_path: str,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (id, title, task_json, provider, model, status, workspace_path, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)
                """,
                (
                    run_id,
                    brief.title,
                    brief.model_dump_json(),
                    provider,
                    model,
                    workspace_path,
                    now,
                    now,
                ),
            )
            conn.executemany(
                "INSERT INTO stages (run_id, stage_id, position) VALUES (?, ?, ?)",
                [(run_id, stage_id, position) for position, stage_id in enumerate(STAGE_IDS)],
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
            "workspace_path": row["workspace_path"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
            "finished_at": row["finished_at"],
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "cancel_requested": bool(row["cancel_requested"]),
            "meta": _loads(row["meta_json"], {}),
        }

    def get_run(self, run_id: str, *, include_events: bool = True) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            run = self._run_public(row)
            stages = conn.execute(
                "SELECT * FROM stages WHERE run_id = ? ORDER BY position", (run_id,)
            ).fetchall()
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
            artifacts = [_artifact_public(item) for item in latest_artifacts]
            by_stage: dict[str, list[dict[str, Any]]] = {}
            for artifact in artifacts:
                by_stage.setdefault(artifact["stage_id"], []).append(artifact)
            run["stages"] = [
                {
                    "run_id": stage["run_id"],
                    "stage_id": stage["stage_id"],
                    "position": stage["position"],
                    "status": stage["status"],
                    "attempt": stage["attempt"],
                    "summary": stage["summary"],
                    "handoff": stage["handoff"],
                    "started_at": stage["started_at"],
                    "finished_at": stage["finished_at"],
                    "checks": _loads(stage["checks_json"], []),
                    "artifacts": by_stage.get(stage["stage_id"], []),
                }
                for stage in stages
            ]
            run["artifacts"] = artifacts
            run["event_count"] = conn.execute(
                "SELECT COUNT(*) FROM events WHERE run_id = ?", (run_id,)
            ).fetchone()[0]
            events = []
            if include_events:
                events = [
                    _event_public(item)
                    for item in conn.execute(
                        "SELECT * FROM events WHERE run_id = ? ORDER BY id", (run_id,)
                    ).fetchall()
                ]
            run["events"] = events
            return run

    def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT r.*,
                       (SELECT COUNT(*) FROM artifacts a WHERE a.run_id = r.id) AS artifact_count,
                       (SELECT COUNT(*) FROM stages s WHERE s.run_id = r.id AND s.status = 'completed') AS completed_stages,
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
                item["completed_stages"] = row["completed_stages"]
                item["event_count"] = row["event_count"]
                item["stage_count"] = len(STAGE_IDS)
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
                UPDATE runs SET status = 'running', error = NULL, finished_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (now, run_id),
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
        with self._connect() as conn:
            row = conn.execute("SELECT cancel_requested FROM runs WHERE id = ?", (run_id,)).fetchone()
            return bool(row is not None and row["cancel_requested"])

    def cancel_active_stage(self, run_id: str, summary: str = "用户取消运行") -> int:
        now = utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE stages SET status = 'cancelled', summary = ?, finished_at = ?, checks_json = '[]'
                WHERE run_id = ? AND status = 'running'
                """,
                (summary[:2000], now, run_id),
            )
            return int(cursor.rowcount)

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

    def set_worker_pid(self, run_id: str, pid: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET worker_pid = ?, updated_at = ? WHERE id = ?",
                (int(pid), utc_now(), run_id),
            )

    def worker_alive(self, run_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT worker_pid FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or row["worker_pid"] is None:
                return False
            return _pid_alive(int(row["worker_pid"]))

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
                    "UPDATE stages SET status = 'interrupted' WHERE run_id = ? AND status = 'running'",
                    (run_id,),
                )
            return len(stale)

    def delete_run(self, run_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))

    def add_tokens(self, run_id: str, input_tokens: int, output_tokens: int) -> None:
        if input_tokens <= 0 and output_tokens <= 0:
            return
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ?,
                                updated_at = ? WHERE id = ?
                """,
                (input_tokens, output_tokens, utc_now(), run_id),
            )

    def get_token_totals(self, run_id: str) -> dict[str, int]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT input_tokens, output_tokens FROM runs WHERE id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            return {
                "input_tokens": int(row["input_tokens"]),
                "output_tokens": int(row["output_tokens"]),
                "total_tokens": int(row["input_tokens"]) + int(row["output_tokens"]),
            }

    # ---------------------------------------------------------------- stages
    def start_stage(self, run_id: str, stage_id: str) -> int:
        now = utc_now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT attempt FROM stages WHERE run_id = ? AND stage_id = ?", (run_id, stage_id)
            ).fetchone()
            if row is None:
                raise KeyError(f"未知阶段: {stage_id}")
            attempt = int(row["attempt"]) + 1
            conn.execute(
                """
                UPDATE stages SET status = 'running', attempt = ?, started_at = ?, finished_at = NULL,
                                  summary = '', handoff = '', checks_json = '[]'
                WHERE run_id = ? AND stage_id = ?
                """,
                (attempt, now, run_id, stage_id),
            )
            conn.execute(
                """
                UPDATE runs SET status = 'running', current_stage = ?, error = NULL, updated_at = ?,
                                started_at = COALESCE(started_at, ?), finished_at = NULL
                WHERE id = ?
                """,
                (stage_id, now, now, run_id),
            )
            return attempt

    def complete_stage(self, run_id: str, stage_id: str, summary: str, handoff: str, checks: list[dict]) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE stages SET status = 'completed', summary = ?, handoff = ?, finished_at = ?,
                                  checks_json = ? WHERE run_id = ? AND stage_id = ?
                """,
                (summary, handoff, now, json.dumps(checks, ensure_ascii=False), run_id, stage_id),
            )
            conn.execute("UPDATE runs SET updated_at = ? WHERE id = ?", (now, run_id))

    def fail_stage(self, run_id: str, stage_id: str, summary: str, checks: list[dict] | None = None) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE stages SET status = 'failed', summary = ?, finished_at = ?, checks_json = ?
                WHERE run_id = ? AND stage_id = ?
                """,
                (summary, now, json.dumps(checks or [], ensure_ascii=False), run_id, stage_id),
            )
            conn.execute("UPDATE runs SET updated_at = ? WHERE id = ?", (now, run_id))

    def reset_stages_from(self, run_id: str, position: int) -> None:
        """Invalidate a stage and everything downstream before a rework pass."""
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE stages SET status = 'pending', summary = '', handoff = '', started_at = NULL,
                                  finished_at = NULL, checks_json = '[]'
                WHERE run_id = ? AND position >= ?
                """,
                (run_id, position),
            )
            conn.execute("UPDATE runs SET updated_at = ? WHERE id = ?", (now, run_id))

    # -------------------------------------------------------------- artifacts
    def add_artifact(
        self,
        *,
        run_id: str,
        stage_id: str,
        version: int,
        name: str,
        title: str,
        media_type: str,
        path: str,
        size: int,
        sha256: str,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (run_id, stage_id, version, name, title, media_type, path, size,
                                       sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, stage_id, version, name) DO UPDATE SET
                    title = excluded.title, media_type = excluded.media_type, path = excluded.path,
                    size = excluded.size, sha256 = excluded.sha256, created_at = excluded.created_at
                """,
                (run_id, stage_id, version, name, title, media_type, path, size, sha256, now),
            )
            row = conn.execute(
                "SELECT * FROM artifacts WHERE run_id = ? AND stage_id = ? AND version = ? AND name = ?",
                (run_id, stage_id, version, name),
            ).fetchone()
            assert row is not None
            return _artifact_public(row)

    def get_artifact_record(self, artifact_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
            if row is None:
                return None
            item = _artifact_public(row)
            item["path"] = row["path"]
            return item

    def get_latest_artifact_record(self, run_id: str, stage_id: str, name: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM artifacts WHERE run_id = ? AND stage_id = ? AND name = ?
                ORDER BY version DESC LIMIT 1
                """,
                (run_id, stage_id, name),
            ).fetchone()
            if row is None:
                return None
            item = _artifact_public(row)
            item["path"] = row["path"]
            return item

    # ----------------------------------------------------------------- events
    def add_event(
        self,
        run_id: str,
        event_type: str,
        message: str,
        *,
        stage_id: str | None = None,
        agent: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO events (run_id, ts, type, stage_id, agent, message, data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, now, event_type, stage_id, agent, message, json.dumps(data or {}, ensure_ascii=False)),
            )
            row = conn.execute("SELECT * FROM events WHERE id = ?", (cursor.lastrowid,)).fetchone()
            assert row is not None
            return _event_public(row)

    def event_count(self, run_id: str) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM events WHERE run_id = ?", (run_id,)).fetchone()[0])

    def get_events_after(self, run_id: str, after_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE run_id = ? AND id > ? ORDER BY id LIMIT ?",
                (run_id, max(0, int(after_id)), max(1, min(int(limit), 1000))),
            ).fetchall()
            return [_event_public(row) for row in rows]

    def get_run_lifecycle(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, status, current_stage, updated_at, cancel_requested FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "id": row["id"],
                "status": row["status"],
                "current_stage": row["current_stage"],
                "updated_at": row["updated_at"],
                "cancel_requested": bool(row["cancel_requested"]),
            }


# Re-exported for callers that only need hashing helpers.
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

"""Artifacts, events, trace_id propagation, and stream snapshot persistence mixin."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .helpers import _artifact_public, _event_public, _lifecycle_public, utc_now


class EventsMixin:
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
    @staticmethod
    def _resolve_trace_id(trace_id: str | None) -> str | None:
        """显式参数优先，其次取当前请求上下文里的 trace id（延迟 import 避免环）。"""
        candidate = trace_id
        if candidate is None:
            try:
                from ..tracing import current_trace_id
            except Exception:  # noqa: BLE001 - tracing 缺失不应影响事件落库
                return None
            candidate = current_trace_id()
        text = str(candidate).strip() if candidate is not None else ""
        return text or None

    def add_event(
        self,
        run_id: str,
        event_type: str,
        message: str,
        *,
        stage_id: str | None = None,
        agent: str | None = None,
        data: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        payload: dict[str, Any] = dict(data or {})
        resolved_trace = self._resolve_trace_id(trace_id)
        # 复制后再写，绝不就地修改调用方传入的 dict；调用方自带 trace_id 时不覆盖。
        if resolved_trace and "trace_id" not in payload:
            payload["trace_id"] = resolved_trace
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO events (run_id, ts, type, stage_id, agent, message, data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, now, event_type, stage_id, agent, message, json.dumps(payload, ensure_ascii=False)),
            )
            row = conn.execute("SELECT * FROM events WHERE id = ?", (cursor.lastrowid,)).fetchone()
            assert row is not None
            return _event_public(row)

    def event_count(self, run_id: str) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM events WHERE run_id = ?", (run_id,)).fetchone()[0])

    def get_events_after(self, run_id: str, after_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = self._event_rows(conn, run_id, after_id, limit)
            return [_event_public(row) for row in rows]

    @staticmethod
    def _event_rows(conn: sqlite3.Connection, run_id: str, after_id: int, limit: int) -> list[sqlite3.Row]:
        """Shared SELECT for ``get_events_after`` and ``get_stream_snapshot``."""
        return conn.execute(
            "SELECT * FROM events WHERE run_id = ? AND id > ? ORDER BY id LIMIT ?",
            (run_id, max(0, int(after_id)), max(1, min(int(limit), 1000))),
        ).fetchall()

    @staticmethod
    def _lifecycle_row(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row | None:
        """Shared SELECT for ``get_run_lifecycle`` and ``get_stream_snapshot``."""
        return conn.execute(
            "SELECT id, status, current_stage, updated_at, cancel_requested FROM runs WHERE id = ?",
            (run_id,),
        ).fetchone()

    def get_run_lifecycle(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = self._lifecycle_row(conn, run_id)
            if row is None:
                return None
            return _lifecycle_public(row)

    def get_stream_snapshot(self, run_id: str, after_event_id: int, limit: int = 500) -> dict[str, Any]:
        """Events + run lifecycle from ONE connection (SSE hot path).

        The SSE loop previously opened three connections per poll (events, live
        deltas, lifecycle). This returns the first two in a single snapshot so the
        polling cost stays flat while a run streams.
        """
        with self._connect() as conn:
            rows = self._event_rows(conn, run_id, after_event_id, limit)
            life_row = self._lifecycle_row(conn, run_id)
            return {
                "events": [_event_public(row) for row in rows],
                "lifecycle": _lifecycle_public(life_row) if life_row is not None else None,
            }


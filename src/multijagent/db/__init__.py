"""SQLite persistence: runs, stages, artifact metadata and the audit journal."""

from __future__ import annotations

import sqlite3
import threading
import weakref
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from .events_mixin import EventsMixin
from .helpers import (
    _RUN_PUBLIC_COLS,
    _SUBAGENT_PUBLIC_COLS,
    _artifact_public,
    _event_public,
    _extract_conversation,
    _lifecycle_public,
    _loads,
    _pid_alive,
    _policy_rows_to_items,
    _subagent_message_public,
    _subagent_public,
    sha256_text,
    utc_now,
)
from .memory_mixin import MemoryMixin
from .runs_mixin import RunsMixin
from .schema import SchemaMixin
from .tasks_mixin import TasksMixin
from .usage_mixin import UsageMixin
from .users_eval_mixin import UsersEvalMixin


class Database(
    SchemaMixin,
    RunsMixin,
    TasksMixin,
    MemoryMixin,
    UsersEvalMixin,
    EventsMixin,
    UsageMixin,
):
    """Thread-safe SQLite store for Multi-JAgent runs, events, memory, tasks, and metrics."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, timeout=30.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA temp_store = MEMORY")
        self._conn.execute("PRAGMA cache_size = -16000")
        try:
            self._conn.execute("PRAGMA mmap_size = 268435456")
        except sqlite3.Error:
            pass
        self._finalizer = weakref.finalize(self, self._close_conn, self._conn)
        self._initialize()

    @staticmethod
    def _close_conn(conn: sqlite3.Connection | None) -> None:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        with self._write_lock:
            if getattr(self, "_finalizer", None) is not None:
                self._finalizer()

    @contextmanager
    def _read(self) -> Iterable[sqlite3.Connection]:
        with self._write_lock:
            yield self._conn

    @contextmanager
    def _connect(self) -> Iterable[sqlite3.Connection]:
        with self._write_lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise



__all__ = [
    "Database",
    "_RUN_PUBLIC_COLS",
    "_SUBAGENT_PUBLIC_COLS",
    "_artifact_public",
    "_event_public",
    "_extract_conversation",
    "_lifecycle_public",
    "_loads",
    "_pid_alive",
    "_policy_rows_to_items",
    "_subagent_message_public",
    "_subagent_public",
    "sha256_text",
    "utc_now",
]

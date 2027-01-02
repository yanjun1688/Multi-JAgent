"""SQLite persistence: runs, stages, artifact metadata and the audit journal."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
import uuid
import weakref
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import TaskBrief


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _policy_rows_to_items(rows: Any) -> list[dict[str, Any]]:
    """把 ``policy_decision`` 事件的 ``data_json`` 行聚合成 ``[{rule_id, decision, count}]``。

    纯 Python 侧解析，不依赖 SQLite JSON1 扩展。
    """
    counts: dict[tuple[str, str], int] = {}
    for row in rows or ():
        try:
            raw = row["data_json"]
        except (KeyError, IndexError, TypeError):
            continue
        data = _loads(raw, {})
        if not isinstance(data, dict):
            continue
        rule_id = str(data.get("rule_id") or "unknown")
        decision = str(data.get("decision") or "unknown")
        key = (rule_id, decision)
        counts[key] = counts.get(key, 0) + 1
    items = [
        {"rule_id": rule_id, "decision": decision, "count": count}
        for (rule_id, decision), count in counts.items()
    ]
    items.sort(key=lambda item: (-int(item["count"]), str(item["rule_id"]), str(item["decision"])))
    return items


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


_RUN_PUBLIC_COLS = (
    "id, title, task_json, provider, model, status, current_stage, error, "
    "final_response, messages_json, workspace_path, permission_mode, created_at, "
    "started_at, updated_at, finished_at, input_tokens, output_tokens, "
    "cancel_requested, owner_id, department, meta_json"
)
_SUBAGENT_PUBLIC_COLS = (
    "id, run_id, parent_id, agent_type, role, task, write_scope_json, depth, "
    "status, summary, reply, files_changed_json, artifacts_json, turns, "
    "input_tokens, output_tokens, error, created_at, started_at, finished_at"
)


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


def _lifecycle_public(row: sqlite3.Row) -> dict[str, Any]:
    """Row -> lifecycle payload shared by ``get_run_lifecycle`` / ``get_stream_snapshot``."""
    return {
        "id": row["id"],
        "status": row["status"],
        "current_stage": row["current_stage"],
        "updated_at": row["updated_at"],
        "cancel_requested": bool(row["cancel_requested"]),
    }


def _subagent_public(row: sqlite3.Row, *, include_messages: bool = False) -> dict[str, Any]:
    item = {
        "id": row["id"],
        "run_id": row["run_id"],
        "parent_id": row["parent_id"],
        "agent_type": row["agent_type"],
        "role": row["role"],
        "task": row["task"],
        "write_scope": _loads(row["write_scope_json"], []),
        "depth": int(row["depth"]),
        "status": row["status"],
        "summary": row["summary"],
        "reply": row["reply"],
        "files_changed": _loads(row["files_changed_json"], []),
        "artifacts": _loads(row["artifacts_json"], []),
        "turns": int(row["turns"]),
        "input_tokens": int(row["input_tokens"]),
        "output_tokens": int(row["output_tokens"]),
        "error": row["error"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if include_messages:
        item["messages"] = _loads(row["messages_json"], [])
    return item


def _subagent_message_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "subagent_id": row["subagent_id"],
        "ts": row["ts"],
        "direction": row["direction"],
        "sender": row["sender"],
        "recipient": row["recipient"],
        "content": row["content"],
    }


def _extract_conversation(row: sqlite3.Row, followup_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    brief = _loads(row["task_json"], {})
    initial_text = str(brief.get("description") or row["title"] or "").strip()
    turns: list[dict[str, Any]] = []
    if initial_text:
        turns.append(
            {
                "role": "user",
                "kind": "initial",
                "content": initial_text,
                "ts": row["created_at"],
            }
        )

    messages = _loads(row["messages_json"], [])
    seen_followups = 0
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "user":
                raw_val = msg.get("content")
                if isinstance(raw_val, list):
                    txt_parts = [
                        str(p.get("text") or "")
                        for p in raw_val
                        if isinstance(p, dict) and p.get("type") == "text"
                    ]
                    img_count = sum(1 for p in raw_val if isinstance(p, dict) and p.get("type") == "image_url")
                    raw = "\n".join(t for t in txt_parts if t)
                    if img_count:
                        raw = (raw + f"\n[附带 {img_count} 张图片]").strip()
                else:
                    raw = str(raw_val or "")
                prefix = "【用户后续追问 / 新指令】"
                if raw.startswith(prefix):
                    body = raw[len(prefix) :].lstrip("\n")
                    marker = "\n\n你可以继续调用 `send_subagent_message`"
                    if marker in body:
                        body = body.split(marker, 1)[0]
                    clean = body.strip()
                    if clean:
                        turns.append({"role": "user", "kind": "followup", "content": clean, "ts": None})
                        seen_followups += 1
            elif role == "assistant":
                for tc in msg.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else tc
                    if fn.get("name") != "finish_task":
                        continue
                    raw_args = fn.get("arguments")
                    args = _loads(raw_args, {}) if isinstance(raw_args, str) else (raw_args or {})
                    if isinstance(args, dict):
                        reply = str(args.get("final_response") or args.get("summary") or "").strip()
                        if reply:
                            turns.append({"role": "assistant", "kind": "reply", "content": reply, "ts": None})

    for ev in followup_events[seen_followups:]:
        data = ev.get("data") or {}
        msg_text = str(data.get("message") or data.get("preview") or "").strip()
        if msg_text:
            turns.append({"role": "user", "kind": "followup", "content": msg_text, "ts": ev.get("ts")})

    final_resp = str(row["final_response"] or "").strip()
    if final_resp:
        last_assistant = next((t for t in reversed(turns) if t["role"] == "assistant"), None)
        has_assistant = last_assistant is not None
        if not has_assistant or (row["status"] == "completed" and last_assistant["content"] != final_resp):
            turns.append(
                {
                    "role": "assistant",
                    "kind": "reply",
                    "content": final_resp,
                    "ts": row["finished_at"] or row["updated_at"],
                }
            )
    return turns


class Database:
    """Thread-safe SQLite repository backed by a persistent WAL connection."""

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
                    final_response TEXT NOT NULL DEFAULT '',
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    permission_mode TEXT NOT NULL DEFAULT 'workspace_write',
                    meta_json TEXT NOT NULL DEFAULT '{}'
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

                -- 每次 LLM 调用的 usage 账本（成本归因 / Prometheus 指标的唯一事实来源）。
                -- 故意不加 FOREIGN KEY：旧库与 DELETE 顺序都不该因账本行而失败。
                CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_id INTEGER,
                    agent_id TEXT,
                    is_subagent INTEGER NOT NULL DEFAULT 0,
                    kind TEXT NOT NULL DEFAULT 'turn',
                    step INTEGER NOT NULL DEFAULT 0,
                    turn INTEGER NOT NULL DEFAULT 0,
                    turn_index INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_miss_tokens INTEGER NOT NULL DEFAULT 0,
                    reasoning_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    cost_cny REAL NOT NULL DEFAULT 0,
                    cached_savings_usd REAL NOT NULL DEFAULT 0,
                    usage_source TEXT NOT NULL DEFAULT 'provider',
                    ts TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_llm_calls_run ON llm_calls(run_id, id);
                CREATE INDEX IF NOT EXISTS idx_llm_calls_model_ts ON llm_calls(model, ts);

                -- Append-only user/assistant transcript. ``runs.messages_json`` is the
                -- rolling LLM context and is rewritten by compaction; it must never be
                -- used as the visible conversation history.
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    ts TEXT,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_conversation_turns_run ON conversation_turns(run_id, id);

                CREATE TABLE IF NOT EXISTS subagents (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    parent_id TEXT,
                    agent_type TEXT NOT NULL,
                    role TEXT NOT NULL,
                    task TEXT NOT NULL,
                    write_scope_json TEXT NOT NULL DEFAULT '[]',
                    depth INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'queued',
                    summary TEXT NOT NULL DEFAULT '',
                    reply TEXT NOT NULL DEFAULT '',
                    files_changed_json TEXT NOT NULL DEFAULT '[]',
                    artifacts_json TEXT NOT NULL DEFAULT '[]',
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    turns INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS subagent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    subagent_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    content TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
                    FOREIGN KEY (subagent_id) REFERENCES subagents(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_subagents_run ON subagents(run_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_subagents_run_status ON subagents(run_id, status);
                CREATE INDEX IF NOT EXISTS idx_subagent_messages_run ON subagent_messages(run_id, subagent_id, id);

                -- MEM-01/02/03：SQLite 单一事实源 + 轻量索引。
                -- ``last_used_at`` / ``use_count`` 只由 touch_memory 维护，永远不改
                -- ``updated_at``，从而保证 build_memory_index 的排序前缀稳定（KV-cache）。
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_used_at TEXT,
                    use_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope ON memories(scope, updated_at DESC);

                -- PLAT-01 存储层：工具调用幂等键（同 key 不覆盖，命中只累加 hit_count）。
                CREATE TABLE IF NOT EXISTS tool_idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    args_hash TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    last_hit_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_tool_idempotency_run ON tool_idempotency(run_id);

                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    department TEXT NOT NULL DEFAULT '研发部',
                    password_hash TEXT NOT NULL,
                    api_key_hash TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    suite TEXT NOT NULL,
                    total_cases INTEGER NOT NULL,
                    passed_cases INTEGER NOT NULL,
                    pass_rate REAL NOT NULL,
                    avg_duration_ms INTEGER NOT NULL,
                    avg_cache_hit REAL NOT NULL,
                    total_cost_usd REAL NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_cases (
                    id TEXT PRIMARY KEY,
                    source_run_id TEXT UNIQUE,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    permission_mode TEXT NOT NULL DEFAULT 'workspace_write',
                    original_status TEXT NOT NULL,
                    original_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            # 防虚报第一层：结构化任务账本（Layer 1 / Task Ledger）。
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_tasks (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    acceptance_criteria TEXT NOT NULL DEFAULT '',
                    evidence TEXT NOT NULL DEFAULT '',
                    blocked_reason TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_run_tasks_run ON run_tasks(run_id, position, created_at)"
            )
            # Additive, idempotent migration for databases created before v2.0 / subagent mode.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
            if "cancel_requested" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
            if "worker_pid" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN worker_pid INTEGER")
            if "final_response" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN final_response TEXT NOT NULL DEFAULT ''")
            if "messages_json" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN messages_json TEXT NOT NULL DEFAULT '[]'")
            if "permission_mode" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN permission_mode TEXT NOT NULL DEFAULT 'workspace_write'")
            if "owner_id" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local'")
            if "department" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN department TEXT NOT NULL DEFAULT '研发部'")
            # 自我迭代：usage 账本聚合列（缓存命中 token / 成本 / 同步时间戳）。
            if "cached_tokens" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cached_tokens INTEGER NOT NULL DEFAULT 0")
            if "cost_usd" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN cost_usd REAL NOT NULL DEFAULT 0")
            if "usage_synced_at" not in columns:
                conn.execute("ALTER TABLE runs ADD COLUMN usage_synced_at TEXT")
            # MEM-01/03：旧库 memories 表平滑升级（缺列补列，重复执行幂等）。
            memory_columns = {row["name"] for row in conn.execute("PRAGMA table_info(memories)").fetchall()}
            if "last_used_at" not in memory_columns:
                conn.execute("ALTER TABLE memories ADD COLUMN last_used_at TEXT")
            if "use_count" not in memory_columns:
                conn.execute("ALTER TABLE memories ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0")
            # 用户模块（P3）幂等建表 / 旧 7 列 users 表平滑升级。
            from .users.models import ensure_user_schema

            ensure_user_schema(conn)

    # ------------------------------------------------------------------ runs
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

    # ----------------------------------------------------------- task ledger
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
        from .task_ledger import TASK_STATUSES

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
        from .task_ledger import TASK_STATUSES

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

    # --------------------------------------------------------------- memories
    def save_memory(self, *, scope: str, content: str, category: str = "general") -> dict[str, Any]:
        clean = (content or "").strip()
        if not clean:
            raise ValueError("记忆内容不能为空")
        clean_scope = (scope or "global").strip() or "global"
        clean_cat = (category or "general").strip()[:40] or "general"
        mem_id = f"mem-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (id, scope, category, content, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (mem_id, clean_scope, clean_cat, clean[:4000], now, now),
            )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
            assert row is not None
            return dict(row)

    @staticmethod
    def _memory_public(row: sqlite3.Row) -> dict[str, Any]:
        """Row -> memory dict；对旧库缺列（未迁移的 ``last_used_at`` / ``use_count``）做兜底。"""
        item = dict(row)
        item.setdefault("last_used_at", None)
        if not item.get("use_count"):
            item["use_count"] = int(item.get("use_count") or 0)
        return item

    @staticmethod
    def _like_pattern(term: str) -> str:
        """把检索词转成 LIKE 模式：转义 ``\\`` / ``%`` / ``_``，用户输入一律按字面匹配。"""
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        """按 id 取单条记忆（``read_memory(id)`` 工具的按需读全文入口）。"""
        with self._read() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return self._memory_public(row) if row is not None else None

    def touch_memory(self, memory_id: str) -> dict[str, Any] | None:
        """累加命中计数 / 最近使用时间；**绝不修改 ``updated_at``**。

        修改 ``updated_at`` 会打乱 ``build_memory_index`` 的排序并击穿 KV-cache 前缀，
        因此使用统计单独放在 ``last_used_at`` / ``use_count`` 两列。
        """
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE memories SET last_used_at = ?, use_count = COALESCE(use_count, 0) + 1 WHERE id = ?",
                (utc_now(), memory_id),
            )
            if not cur.rowcount:
                return None
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return self._memory_public(row) if row is not None else None

    def list_memories(
        self,
        *,
        scope: str | None = None,
        query: str = "",
        limit: int = 50,
        order: str = "updated",
    ) -> list[dict[str, Any]]:
        """列出记忆。

        * ``order="updated"``（默认，历史行为）：按 ``updated_at DESC``。
        * ``order="index"``：确定性排序 ``category ASC, updated_at DESC, id ASC``，供
          :func:`multijagent.memory.build_memory_index` 生成字节级稳定的提示词前缀。
        * ``query``：按空白切词后做 **多词 AND**（每个词都需命中 content 或 category），
          词内 ``%`` / ``_`` / ``\\`` 已转义；中文走 CJK 子串语义（不引入 FTS）。
        """
        terms = [term for term in str(query or "").split() if term]
        with self._read() as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if scope:
                clauses.append("(scope = 'global' OR scope = ?)")
                params.append(scope.strip())
            for term in terms:
                clauses.append(r"(content LIKE ? ESCAPE '\' OR category LIKE ? ESCAPE '\')")
                like = self._like_pattern(term)
                params.extend([like, like])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            order_by = "category ASC, updated_at DESC, id ASC" if order == "index" else "updated_at DESC"
            params.append(max(1, min(int(limit), 200)))
            rows = conn.execute(
                f"SELECT * FROM memories {where} ORDER BY {order_by} LIMIT ?",
                tuple(params),
            ).fetchall()
            return [self._memory_public(r) for r in rows]

    def delete_memory(self, memory_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            return bool(cur.rowcount)

    # ------------------------------------------------ PLAT-01 tool idempotency
    def get_idempotent_result(self, key: str) -> dict[str, Any] | None:
        """查幂等键；命中即累加 ``hit_count`` / 刷新 ``last_hit_at``，未命中返回 ``None``。"""
        clean_key = str(key or "").strip()
        if not clean_key:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tool_idempotency WHERE idempotency_key = ?", (clean_key,)
            ).fetchone()
            if row is None:
                return None
            hit_count = int(row["hit_count"] or 0) + 1
            now = utc_now()
            conn.execute(
                "UPDATE tool_idempotency SET hit_count = ?, last_hit_at = ? WHERE idempotency_key = ?",
                (hit_count, now, clean_key),
            )
        return {
            "key": row["idempotency_key"],
            "run_id": row["run_id"],
            "tool": row["tool"],
            "args_hash": row["args_hash"],
            "result": _loads(row["result_json"], {}),
            "created_at": row["created_at"],
            "hit_count": hit_count,
        }

    def save_idempotent_result(
        self,
        key: str,
        *,
        run_id: str,
        tool: str,
        args_hash: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """写入幂等结果；**同 key 已存在时不覆盖**，直接返回首次写入的记录。"""
        clean_key = str(key or "").strip()
        if not clean_key:
            raise ValueError("幂等键不能为空")
        payload = result if isinstance(result, dict) else {"result": result}
        result_json = json.dumps(payload, ensure_ascii=False, default=str)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tool_idempotency
                    (idempotency_key, run_id, tool, args_hash, result_json, created_at, hit_count, last_hit_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
                ON CONFLICT(idempotency_key) DO NOTHING
                """,
                (clean_key, run_id, tool, args_hash, result_json, utc_now()),
            )
            row = conn.execute(
                "SELECT * FROM tool_idempotency WHERE idempotency_key = ?", (clean_key,)
            ).fetchone()
        assert row is not None
        return {
            "key": row["idempotency_key"],
            "run_id": row["run_id"],
            "tool": row["tool"],
            "args_hash": row["args_hash"],
            "result": _loads(row["result_json"], {}),
            "created_at": row["created_at"],
            "hit_count": int(row["hit_count"] or 0),
        }

    # -------------------------------------------------------- users / RBAC
    @staticmethod
    def _hash_secret(secret: str, salt_hex: str | None = None) -> str:
        salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
        dk = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000)
        return f"{salt.hex()}:{dk.hex()}"

    @classmethod
    def _verify_secret(cls, secret: str, stored: str) -> bool:
        if ":" not in stored:
            return False
        salt_hex, _ = stored.split(":", 1)
        return hmac.compare_digest(cls._hash_secret(secret, salt_hex), stored)

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str = "member",
        department: str = "研发部",
    ) -> dict[str, Any]:
        clean_user = (username or "").strip()
        if not clean_user or len(clean_user) > 64:
            raise ValueError("用户名长度需在 1-64 之间")
        if len(password or "") < 6:
            raise ValueError("密码至少需要 6 个字符")
        if role not in {"admin", "member", "viewer"}:
            raise ValueError("角色仅支持 admin / member / viewer")
        uid = f"usr-{uuid.uuid4().hex[:8]}"
        api_key = f"mj_{uuid.uuid4().hex}"
        pw_hash = self._hash_secret(password)
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, username, role, department, password_hash, api_key_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (uid, clean_user, role, (department or "研发部").strip() or "研发部", pw_hash, key_hash, now),
            )
            row = conn.execute(
                "SELECT id, username, role, department, created_at FROM users WHERE id = ?",
                (uid,),
            ).fetchone()
            assert row is not None
            return {**dict(row), "api_key": api_key}

    def list_users(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, username, role, department, created_at FROM users ORDER BY created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def authenticate_user(self, username: str, password: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
            if row is None or not self._verify_secret(password, row["password_hash"]):
                return None
            return {
                "id": row["id"],
                "username": row["username"],
                "role": row["role"],
                "department": row["department"],
                "created_at": row["created_at"],
            }

    def find_user_by_api_key(self, api_key: str) -> dict[str, Any] | None:
        key_hash = hashlib.sha256((api_key or "").strip().encode("utf-8")).hexdigest()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, role, department, created_at FROM users WHERE api_key_hash = ?",
                (key_hash,),
            ).fetchone()
            return dict(row) if row is not None else None

    def set_run_owner(self, run_id: str, owner_id: str, department: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET owner_id = ?, department = ?, updated_at = ? WHERE id = ?",
                (owner_id or "local", department or "研发部", utc_now(), run_id),
            )

    # --------------------------------------------------- analytics & evals
    def get_usage_analytics(self) -> dict[str, Any]:
        with self._connect() as conn:
            run_rows = conn.execute(
                "SELECT id, status, model, department, input_tokens, output_tokens FROM runs"
            ).fetchall()
            llm_rows = conn.execute(
                """
                SELECT e.run_id, e.type AS event_type, e.data_json, r.model AS run_model, r.department AS run_dept
                FROM events e
                JOIN runs r ON r.id = e.run_id
                WHERE e.type IN ('llm_call', 'context_compacted')
                """
            ).fetchall()
            tool_rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'tool_call'"
            ).fetchall()

        total_runs = len(run_rows)
        completed_runs = sum(1 for r in run_rows if r["status"] == "completed")
        failed_runs = sum(1 for r in run_rows if r["status"] == "failed")
        total_tokens = sum(int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0) for r in run_rows)

        dept_map: dict[str, dict[str, Any]] = {}
        for r in run_rows:
            dept = str(r["department"] or "研发部")
            bucket = dept_map.setdefault(dept, {"department": dept, "runs": 0, "tokens": 0, "cost_usd": 0.0, "cost_cny": 0.0})
            bucket["runs"] += 1
            bucket["tokens"] += int(r["input_tokens"] or 0) + int(r["output_tokens"] or 0)

        model_map: dict[str, dict[str, Any]] = {}
        total_cost_usd = 0.0
        total_cost_cny = 0.0
        total_savings_usd = 0.0
        total_savings_cny = 0.0
        sum_prompt = 0
        sum_cached = 0

        for lr in llm_rows:
            d = _loads(lr["data_json"], {})
            if lr["event_type"] == "context_compacted":
                # Compaction summary calls are real, billed LLM calls whose usage is
                # recorded inside the context_compacted event instead of as an
                # llm_call step (they must not pollute the context-xray timeline).
                if d.get("phase") != "summary" or not isinstance(d.get("usage"), dict):
                    continue
                usage = d["usage"]
                pt = int(usage.get("prompt_tokens") or 0)
                ct = int(usage.get("cached_tokens") or 0)
                ot = int(usage.get("completion_tokens") or 0)
                cusd = float(usage.get("cost_usd") or 0.0)
                ccny = float(usage.get("cost_cny") or (cusd * 7.25))
                sav = float(usage.get("cached_savings_usd") or 0.0)
                sav_cny = float(usage.get("cached_savings_cny") or (sav * 7.25))
                mname = str(d.get("summary_model") or lr["run_model"] or "unknown")
            else:
                pt = int(d.get("prompt_tokens") or 0)
                ct = int(d.get("cached_tokens") or 0)
                ot = int(d.get("completion_tokens") or 0)
                cusd = float(d.get("cost_usd") or 0.0)
                ccny = float(d.get("cost_cny") or (cusd * 7.25))
                sav = float(d.get("cached_savings_usd") or 0.0)
                sav_cny = float(d.get("cached_savings_cny") or (sav * 7.25))
                mname = str(lr["run_model"] or "unknown")

            sum_prompt += pt
            sum_cached += ct
            total_cost_usd += cusd
            total_cost_cny += ccny
            total_savings_usd += sav
            total_savings_cny += sav_cny

            dept = str(lr["run_dept"] or "研发部")
            if dept in dept_map:
                dept_map[dept]["cost_usd"] += cusd
                dept_map[dept]["cost_cny"] += ccny

            mb = model_map.setdefault(
                mname,
                {"model": mname, "calls": 0, "tokens": 0, "prompt_tok": 0, "cached_tok": 0, "cost_usd": 0.0, "cost_cny": 0.0},
            )
            mb["calls"] += 1
            mb["tokens"] += pt + ot
            mb["prompt_tok"] += pt
            mb["cached_tok"] += ct
            mb["cost_usd"] += cusd
            mb["cost_cny"] += ccny

        tool_total = len(tool_rows)
        tool_failed = sum(1 for tr in tool_rows if _loads(tr["data_json"], {}).get("ok") is False)

        by_department = [
            {**v, "cost_usd": round(v["cost_usd"], 4), "cost_cny": round(v["cost_cny"], 4)}
            for v in sorted(dept_map.values(), key=lambda x: x["tokens"], reverse=True)
        ]
        by_model = [
            {
                "model": v["model"],
                "calls": v["calls"],
                "tokens": v["tokens"],
                "cost_usd": round(v["cost_usd"], 4),
                "cost_cny": round(v["cost_cny"], 4),
                "avg_cache_hit_pct": round((v["cached_tok"] / v["prompt_tok"]) * 100, 1) if v["prompt_tok"] > 0 else 0.0,
            }
            for v in sorted(model_map.values(), key=lambda x: x["tokens"], reverse=True)
        ]

        return {
            "total_runs": total_runs,
            "completed_runs": completed_runs,
            "failed_runs": failed_runs,
            "success_rate": round((completed_runs / total_runs) * 100, 1) if total_runs > 0 else 0.0,
            "total_tokens": total_tokens,
            "total_cost_usd": round(total_cost_usd, 4),
            "total_cost_cny": round(total_cost_cny, 4),
            "total_cached_savings_usd": round(total_savings_usd, 4),
            "total_cached_savings_cny": round(total_savings_cny, 4),
            "avg_cache_hit_pct": round((sum_cached / sum_prompt) * 100, 1) if sum_prompt > 0 else 0.0,
            "tool_total": tool_total,
            "tool_failed": tool_failed,
            "tool_failure_rate": round((tool_failed / tool_total) * 100, 1) if tool_total > 0 else 0.0,
            "by_department": by_department,
            "by_model": by_model,
        }

    def save_eval_run(self, report: dict[str, Any]) -> dict[str, Any]:
        eid = str(report.get("id") or f"eval-{uuid.uuid4().hex[:8]}")
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_runs (
                    id, suite, total_cases, passed_cases, pass_rate, avg_duration_ms,
                    avg_cache_hit, total_cost_usd, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    str(report.get("suite") or "default"),
                    int(report.get("total_cases") or 0),
                    int(report.get("passed_cases") or 0),
                    float(report.get("pass_rate") or 0.0),
                    int(report.get("avg_duration_ms") or 0),
                    float(report.get("avg_cache_hit") or 0.0),
                    float(report.get("total_cost_usd") or 0.0),
                    json.dumps(report.get("cases") or [], ensure_ascii=False),
                    now,
                ),
            )
            return {**report, "id": eid, "created_at": now}

    def list_eval_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "suite": r["suite"],
                    "total_cases": r["total_cases"],
                    "passed_cases": r["passed_cases"],
                    "pass_rate": r["pass_rate"],
                    "avg_duration_ms": r["avg_duration_ms"],
                    "avg_cache_hit": r["avg_cache_hit"],
                    "total_cost_usd": r["total_cost_usd"],
                    "cases": _loads(r["details_json"], []),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def list_eval_cases(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_cases ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "source_run_id": r["source_run_id"],
                    "name": r["name"],
                    "description": r["description"],
                    "permission_mode": r["permission_mode"],
                    "original_status": r["original_status"],
                    "original_error": r["original_error"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def collect_failed_runs_as_eval_cases(self, limit: int = 50) -> dict[str, Any]:
        now = utc_now()
        added = 0
        with self._connect() as conn:
            existing_rows = conn.execute("SELECT source_run_id FROM eval_cases WHERE source_run_id IS NOT NULL").fetchall()
            existing_ids = {str(r["source_run_id"]) for r in existing_rows}
            failed_rows = conn.execute(
                """
                SELECT id, title, task_json, permission_mode, status, error
                FROM runs
                WHERE status IN ('failed', 'interrupted', 'cancelled')
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            for r in failed_rows:
                run_id = str(r["id"])
                if run_id in existing_ids:
                    continue
                brief = _loads(r["task_json"], {})
                desc = str((brief.get("description") if isinstance(brief, dict) else "") or r["title"] or run_id).strip()
                name = str(r["title"] or run_id).strip()[:120]
                perm = str(r["permission_mode"] or "workspace_write")
                orig_status = str(r["status"] or "failed")
                orig_err = str(r["error"] or "")[:500]
                case_id = f"ec-{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO eval_cases (
                        id, source_run_id, name, description, permission_mode,
                        original_status, original_error, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (case_id, run_id, name, desc, perm, orig_status, orig_err, now),
                )
                existing_ids.add(run_id)
                added += 1
        all_cases = self.list_eval_cases(limit=200)
        return {"collected": added, "total_cases": len(all_cases), "cases": all_cases}

    def delete_eval_case(self, case_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM eval_cases WHERE id = ?", (case_id,))
            return cur.rowcount > 0

    def get_token_totals(self, run_id: str) -> dict[str, int]:
        with self._read() as conn:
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
    @staticmethod
    def _resolve_trace_id(trace_id: str | None) -> str | None:
        """显式参数优先，其次取当前请求上下文里的 trace id（延迟 import 避免环）。"""
        candidate = trace_id
        if candidate is None:
            try:
                from .tracing import current_trace_id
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

    # ------------------------------------------------------------- usage ledger
    def record_llm_call(
        self,
        *,
        run_id: str,
        event_id: int | None = None,
        agent_id: str | None = None,
        is_subagent: bool = False,
        kind: str = "turn",
        step: int = 0,
        turn: int = 0,
        turn_index: int = 0,
        provider: str = "",
        model: str = "",
        usage: dict[str, Any] | None = None,
        cost: dict[str, float] | None = None,
        duration_ms: int = 0,
        usage_source: str = "provider",
    ) -> int:
        """Append one billed LLM call to the usage ledger (``llm_calls``)."""
        u = usage if isinstance(usage, dict) else {}
        c = cost if isinstance(cost, dict) else {}
        prompt_tokens = int(u.get("prompt_tokens") or 0)
        completion_tokens = int(u.get("completion_tokens") or 0)
        total_tokens = int(u.get("total_tokens") or 0) or (prompt_tokens + completion_tokens)
        cached_tokens = int(u.get("cached_tokens") or 0)
        cache_miss_tokens = int(u.get("cache_miss_tokens") or 0)
        reasoning_tokens = int(u.get("reasoning_tokens") or 0)
        cache_write_tokens = int(u.get("cache_write_tokens") or 0)
        cost_usd = float(c.get("cost_usd") or 0.0)
        cost_cny = float(c.get("cost_cny") or 0.0)
        cached_savings_usd = float(c.get("cached_savings_usd") or 0.0)
        now = utc_now()  # same timestamp format as ``events.ts``
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO llm_calls (
                    run_id, event_id, agent_id, is_subagent, kind, step, turn, turn_index,
                    provider, model, prompt_tokens, completion_tokens, total_tokens,
                    cached_tokens, cache_miss_tokens, reasoning_tokens, cache_write_tokens,
                    duration_ms, cost_usd, cost_cny, cached_savings_usd, usage_source, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    event_id,
                    agent_id,
                    1 if is_subagent else 0,
                    kind or "turn",
                    int(step or 0),
                    int(turn or 0),
                    int(turn_index or 0),
                    provider or "",
                    model or "",
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    cached_tokens,
                    cache_miss_tokens,
                    reasoning_tokens,
                    cache_write_tokens,
                    max(0, int(duration_ms or 0)),
                    cost_usd,
                    cost_cny,
                    cached_savings_usd,
                    usage_source or "provider",
                    now,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_usage_totals(self, run_id: str) -> dict[str, float]:
        """Aggregated usage for a single run; never returns ``None`` values."""
        with self._read() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                    COALESCE(SUM(cache_miss_tokens), 0) AS cache_miss_tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                    COALESCE(SUM(cost_cny), 0.0) AS cost_cny,
                    COUNT(*) AS calls,
                    COALESCE(SUM(CASE WHEN usage_source = 'provider' THEN 1 ELSE 0 END), 0) AS provider_calls
                FROM llm_calls WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        if row is None:
            return {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cached_tokens": 0,
                "cache_miss_tokens": 0,
                "cost_usd": 0.0,
                "cost_cny": 0.0,
                "calls": 0,
                "provider_calls": 0,
            }
        return {
            "prompt_tokens": int(row["prompt_tokens"] or 0),
            "completion_tokens": int(row["completion_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "cache_miss_tokens": int(row["cache_miss_tokens"] or 0),
            "cost_usd": float(row["cost_usd"] or 0.0),
            "cost_cny": float(row["cost_cny"] or 0.0),
            "calls": int(row["calls"] or 0),
            "provider_calls": int(row["provider_calls"] or 0),
        }

    def get_policy_metrics(self) -> list[dict[str, Any]]:
        """按 ``(rule_id, decision)`` 聚合 ``policy_decision`` 事件。

        返回 ``[{"rule_id": str, "decision": str, "count": int}]``（count 降序、
        rule_id 升序）。**不依赖 SQLite JSON1 扩展**：``data_json`` 在 Python 侧解析。
        """
        with self._read() as conn:
            rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'policy_decision'"
            ).fetchall()
        return _policy_rows_to_items(rows)

    def get_usage_metrics(self) -> dict[str, Any]:
        """Cross-run aggregates consumed by :mod:`multijagent.metrics`."""
        with self._read() as conn:
            model_rows = conn.execute(
                """
                SELECT model,
                       COUNT(*) AS calls,
                       COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM llm_calls GROUP BY model ORDER BY total_tokens DESC, model ASC
                """
            ).fetchall()
            total_row = conn.execute(
                """
                SELECT COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(cache_miss_tokens), 0) AS cache_miss_tokens,
                       COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM llm_calls
                """
            ).fetchone()
            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM runs GROUP BY status"
            ).fetchall()
            event_rows = conn.execute(
                "SELECT type, COUNT(*) AS cnt FROM events GROUP BY type"
            ).fetchall()
            tool_rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'tool_call'"
            ).fetchall()
            policy_rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'policy_decision'"
            ).fetchall()

        by_model = [
            {
                "model": str(row["model"] or ""),
                "calls": int(row["calls"] or 0),
                "prompt_tokens": int(row["prompt_tokens"] or 0),
                "completion_tokens": int(row["completion_tokens"] or 0),
                "cached_tokens": int(row["cached_tokens"] or 0),
                "cost_usd": float(row["cost_usd"] or 0.0),
            }
            for row in model_rows
        ]
        run_status = {str(row["status"] or "unknown"): int(row["cnt"] or 0) for row in status_rows}
        event_types = {str(row["type"] or "unknown"): int(row["cnt"] or 0) for row in event_rows}
        tool_ok = 0
        tool_failed = 0
        for row in tool_rows:
            data = _loads(row["data_json"], {})
            if isinstance(data, dict) and data.get("ok") is False:
                tool_failed += 1
            else:
                tool_ok += 1
        return {
            "by_model": by_model,
            "totals": {
                "prompt_tokens": int(total_row["prompt_tokens"] or 0) if total_row else 0,
                "completion_tokens": int(total_row["completion_tokens"] or 0) if total_row else 0,
                "cached_tokens": int(total_row["cached_tokens"] or 0) if total_row else 0,
                "cache_miss_tokens": int(total_row["cache_miss_tokens"] or 0) if total_row else 0,
                "cost_usd": float(total_row["cost_usd"] or 0.0) if total_row else 0.0,
                "calls": int(total_row["calls"] or 0) if total_row else 0,
            },
            "run_status": run_status,
            "active_runs": int(run_status.get("running", 0)),
            "queued_runs": int(run_status.get("queued", 0)),
            "event_types": event_types,
            "tool_calls": {"ok": tool_ok, "failed": tool_failed},
            "policy": _policy_rows_to_items(policy_rows),
        }


# ---------------------------------------------------------------- subagents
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


# Re-exported for callers that only need hashing helpers.
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

"""SQLite persistence: runs, stages, artifact metadata and the audit journal."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from typing import Any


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


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

"""File checkpoints, unified red/green diffs, one-click rollback, and HITL approval gates."""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .storage import Workspace

_MAX_BACKUP_BYTES = 500_000
_MAX_DIFF_CHARS = 40_000

_DESTRUCTIVE_CMD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-[^\s]*r[^\s]*f|\brm\s+-[^\s]*f[^\s]*r", re.I), "递归强制删除文件 (rm -rf)"),
    (re.compile(r"\b(del|erase)\b[^\n]*(/s|/f)", re.I), "批量或强制删除文件 (del /s|/f)"),
    (re.compile(r"\b(rmdir|rd)\b[^\n]*/s", re.I), "递归删除目录 (rmdir /s)"),
    (re.compile(r"remove-item\b[^\n]*-recurse", re.I), "PowerShell 递归删除 (Remove-Item -Recurse)"),
    (re.compile(r"\bgit\s+reset\s+--hard\b", re.I), "强制重置 Git 工作区 (git reset --hard)"),
    (re.compile(r"\bgit\s+push\b[^\n]*(--force|-f)\b", re.I), "强制推送 Git 历史 (git push --force)"),
    (re.compile(r"\bdrop\s+(table|database|schema)\b", re.I), "删除数据库表或库 (DROP TABLE/DATABASE)"),
    (re.compile(r"\b(format|shutdown|mkfs)\b", re.I), "高危系统级命令 (format/shutdown/mkfs)"),
)


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _compute_diff(display_path: str, before_text: str | None, after_text: str | None) -> tuple[str, int, int]:
    before_lines = (before_text or "").splitlines(keepends=True)
    after_lines = (after_text or "").splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"a/{display_path}",
            tofile=f"b/{display_path}",
            n=3,
        )
    )
    added = 0
    removed = 0
    for line in diff_lines:
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    diff_str = "".join(diff_lines)
    if len(diff_str) > _MAX_DIFF_CHARS:
        diff_str = diff_str[:_MAX_DIFF_CHARS] + "\n... (diff truncated) ...\n"
    return diff_str, added, removed


class CheckpointManager:
    """Persists per-mutation file snapshots and supports reverse-order rollback."""

    def __init__(self, checkpoint_dir: str | Path) -> None:
        self.dir = Path(checkpoint_dir).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        existing = [int(p.stem.split("-")[1]) for p in self.dir.glob("cp-*.json") if "-" in p.stem and p.stem.split("-")[1].isdigit()]
        self._seq = max(existing, default=0)

    def record(
        self,
        *,
        abs_path: Path,
        display_path: str,
        existed_before: bool,
        before_text: str | None,
        after_text: str | None,
        agent_id: str,
        agent_label: str,
        tool: str,
    ) -> dict[str, Any]:
        diff_str, added, removed = _compute_diff(display_path, before_text, after_text)
        safe_before = before_text
        if safe_before is not None and len(safe_before.encode("utf-8", errors="replace")) > _MAX_BACKUP_BYTES:
            safe_before = safe_before[:250_000]
        with self._lock:
            self._seq += 1
            cp_id = f"cp-{self._seq:04d}"
            record = {
                "id": cp_id,
                "seq": self._seq,
                "ts": _utc_now(),
                "agent_id": agent_id,
                "agent_label": agent_label,
                "tool": tool,
                "path": display_path,
                "abs_path": str(abs_path.resolve()),
                "existed_before": bool(existed_before),
                "before_text": safe_before,
                "unified_diff": diff_str,
                "added_lines": added,
                "removed_lines": removed,
                "rolled_back": False,
            }
            target = self.dir / f"{cp_id}.json"
            tmp = self.dir / f".{cp_id}.tmp"
            tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)
        return self._public(record)

    @staticmethod
    def _public(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "seq": record["seq"],
            "ts": record["ts"],
            "agent_id": record["agent_id"],
            "agent_label": record["agent_label"],
            "tool": record["tool"],
            "path": record["path"],
            "existed_before": record["existed_before"],
            "unified_diff": record.get("unified_diff", ""),
            "added_lines": int(record.get("added_lines") or 0),
            "removed_lines": int(record.get("removed_lines") or 0),
            "rolled_back": bool(record.get("rolled_back", False)),
        }

    def list_checkpoints(self) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            for p in sorted(self.dir.glob("cp-*.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    items.append(self._public(data))
                except (OSError, ValueError):
                    continue
            return items

    def rollback_to(self, cp_id: str) -> dict[str, Any]:
        with self._lock:
            files = sorted(self.dir.glob("cp-*.json"))
            records: list[tuple[Path, dict[str, Any]]] = []
            target_idx = -1
            for p in files:
                try:
                    rec = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if rec.get("id") == cp_id:
                    target_idx = len(records)
                records.append((p, rec))
            if target_idx < 0:
                raise KeyError(f"找不到检查点: {cp_id}")

            restored: list[str] = []
            deleted: list[str] = []
            rolled_back_count = 0
            for p, rec in reversed(records[target_idx:]):
                if rec.get("rolled_back"):
                    continue
                abs_path = Path(rec["abs_path"])
                disp = str(rec.get("path") or abs_path.name)
                if rec.get("existed_before"):
                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                    abs_path.write_text(rec.get("before_text") or "", encoding="utf-8")
                    if disp not in restored:
                        restored.append(disp)
                else:
                    if abs_path.is_file():
                        abs_path.unlink()
                    if disp not in deleted:
                        deleted.append(disp)
                rec["rolled_back"] = True
                tmp = self.dir / f".{rec['id']}.tmp"
                tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
                tmp.replace(p)
                rolled_back_count += 1
            return {
                "ok": True,
                "target_cp_id": cp_id,
                "rolled_back_count": rolled_back_count,
                "restored_files": restored,
                "deleted_files": deleted,
            }


def detect_high_risk(tool_name: str, args: dict[str, Any], workspace: Workspace) -> tuple[str, str, str] | None:
    """Return ``(category, reason, preview)`` when a tool call needs HITL approval."""
    if tool_name == "delete_file":
        path_val = str(args.get("path") or "")
        return ("delete_file", "删除文件操作", path_val)

    if tool_name == "run_command":
        cmd = str(args.get("command") or "")
        for pattern, label in _DESTRUCTIVE_CMD_PATTERNS:
            if pattern.search(cmd):
                return ("destructive_command", f"高危 Shell 命令：{label}", cmd[:300])

    if tool_name in {"write_file", "edit_file"} and workspace.allow_outside:
        raw_path = str(args.get("path") or "").strip()
        if raw_path:
            try:
                resolved, _ = workspace._resolve(raw_path)
                if not resolved.is_relative_to(workspace.root):
                    return ("outside_workspace_write", "修改工作区外部文件", str(resolved))
            except Exception:  # noqa: BLE001
                pass
    return None


class ApprovalManager:
    """Thread-safe Human-in-the-Loop approval gate for high-risk tool actions."""

    def __init__(
        self,
        *,
        enabled: bool,
        emit: Callable[[str, str, str | None, dict[str, Any] | None], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        self.enabled = enabled
        self._emit = emit
        self._is_cancelled = is_cancelled
        self._lock = threading.RLock()
        self._session_allowed: set[str] = set()
        self._pending: dict[str, dict[str, Any]] = {}
        self._events: dict[str, threading.Event] = {}
        self._decisions: dict[str, str] = {}

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._pending.values()]

    def resolve(self, approval_id: str, decision: str) -> dict[str, Any]:
        if decision not in {"allow_once", "allow_session", "deny"}:
            raise ValueError(f"不支持的审批决策: {decision}")
        with self._lock:
            item = self._pending.get(approval_id)
            if item is None:
                raise KeyError(f"审批请求不存在或已处理: {approval_id}")
            if decision == "allow_session":
                self._session_allowed.add(item["category"])
            self._decisions[approval_id] = decision
            ev = self._events.get(approval_id)
            resolved_copy = dict(item, decision=decision)
            self._pending.pop(approval_id, None)
            if ev is not None:
                ev.set()
        label = {"allow_once": "允许一次", "allow_session": "本会话同类放行", "deny": "已拒绝"}[decision]
        self._emit(
            "approval_resolved",
            f"审批结果：{label}（{resolved_copy['tool']} · {resolved_copy['reason']}）",
            resolved_copy["agent_id"],
            {"approval_id": approval_id, "decision": decision, "tool": resolved_copy["tool"]},
        )
        return resolved_copy

    def cancel_all(self) -> None:
        with self._lock:
            for aid, ev in self._events.items():
                self._decisions.setdefault(aid, "deny")
                ev.set()
            self._pending.clear()

    def request_approval(
        self,
        *,
        agent_id: str,
        agent_label: str,
        tool: str,
        category: str,
        reason: str,
        preview: str,
        timeout_seconds: float = 300.0,
    ) -> bool:
        if not self.enabled:
            return True
        with self._lock:
            if category in self._session_allowed:
                return True
            aid = f"apr-{uuid.uuid4().hex[:8]}"
            ev = threading.Event()
            item = {
                "approval_id": aid,
                "agent_id": agent_id,
                "agent_label": agent_label,
                "tool": tool,
                "category": category,
                "reason": reason,
                "preview": preview[:300],
                "created_at": _utc_now(),
            }
            self._pending[aid] = item
            self._events[aid] = ev

        self._emit(
            "approval_required",
            f"{agent_label} 请求高危操作审批：{reason}（{preview[:80]}）",
            agent_id,
            item,
        )

        deadline = time.monotonic() + timeout_seconds
        while not ev.is_set():
            if self._is_cancelled():
                with self._lock:
                    self._pending.pop(aid, None)
                    self._events.pop(aid, None)
                return False
            if time.monotonic() >= deadline:
                with self._lock:
                    self._pending.pop(aid, None)
                    self._events.pop(aid, None)
                    self._decisions[aid] = "deny"
                self._emit(
                    "approval_resolved",
                    f"审批超时自动拒绝：{reason}",
                    agent_id,
                    {"approval_id": aid, "decision": "deny", "tool": tool},
                )
                return False
            ev.wait(timeout=0.25)

        with self._lock:
            decision = self._decisions.pop(aid, "deny")
            self._events.pop(aid, None)
        return decision in {"allow_once", "allow_session"}

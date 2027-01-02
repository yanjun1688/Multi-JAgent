"""Structured task ledger helpers (Layer 1/2 of the anti-overclaiming mechanism).

Pure functions over a ``Database``-like object plus filesystem helpers, so both the
Agent runtime (compaction re-injection, completion gates) and unit tests can use them
without booting a full run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

TASK_STATUSES: tuple[str, ...] = ("pending", "in_progress", "done", "blocked")
OPEN_STATUSES: tuple[str, ...] = ("pending", "in_progress")
TASK_REMINDER_MARKER = "[TASK_LEDGER_REMINDER]"

_GATE_OPEN = "Open Tasks Gate"
_GATE_UNVERIFIED = "Unverified Code Change Gate"
_GATE_DEAD_CODE = "Dead-Code Gate"


def _all_tasks(db: Any, run_id: str) -> list[dict[str, Any]]:
    lister = getattr(db, "list_tasks", None)
    if not callable(lister):
        return []
    try:
        items = lister(run_id)
    except Exception:  # noqa: BLE001 - the ledger must never break a run
        return []
    return [item for item in (items or []) if isinstance(item, dict)]


def _is_unresolved(task: dict[str, Any]) -> bool:
    status = str(task.get("status") or "").strip().lower()
    if status in OPEN_STATUSES:
        return True
    # ``blocked`` only counts as resolved when it says *why* it is blocked.
    return status == "blocked" and not str(task.get("blocked_reason") or "").strip()


def unresolved_tasks(db: Any, run_id: str) -> list[dict[str, Any]]:
    """Tasks that still block ``finish_task``: open ones, plus blocked-without-reason."""
    return [task for task in _all_tasks(db, run_id) if _is_unresolved(task)]


def format_task_line(task: dict[str, Any]) -> str:
    task_id = str(task.get("id") or "?")
    status = str(task.get("status") or "pending")
    title = str(task.get("title") or "").strip() or "(未命名任务)"
    criteria = str(task.get("acceptance_criteria") or "").strip()
    suffix = f"；验收标准：{criteria}" if criteria else ""
    return f"{task_id}「{title}」[{status}]{suffix}"


def open_tasks_blockers(db: Any, run_id: str) -> list[str]:
    """Layer-2 gate 1: pending / in_progress / reasonless-blocked tasks block completion."""
    pending = unresolved_tasks(db, run_id)
    if not pending:
        return []
    details = "; ".join(format_task_line(task) for task in pending[:10])
    extra = f"（另有 {len(pending) - 10} 个）" if len(pending) > 10 else ""
    return [
        f"{_GATE_OPEN}：仍有 {len(pending)} 个未完成任务 → {details}{extra}。"
        " 请先用 update_task 把它们标记为 done（附 evidence）或 blocked（附 blocked_reason）。"
    ]


def unverified_change_blocker(dirty_files: Iterable[str], *, has_tests_dir: bool, can_run_tests: bool) -> list[str]:
    """Layer-2 gate 2: source edits must be verified by a passing ``run_tests``."""
    files = sorted({str(item) for item in dirty_files if str(item).strip()})
    if not files or not has_tests_dir or not can_run_tests:
        return []
    return [
        f"{_GATE_UNVERIFIED}：本轮修改了源码 {', '.join(files[:10])}"
        f"{' 等' if len(files) > 10 else ''}，但还没有一次成功的 run_tests。"
        " 请先运行 run_tests 并确保 ok=true，再调用 finish_task。"
    ]


def format_open_tasks_reminder(db: Any, run_id: str, *, max_tasks: int = 20) -> str:
    """Prompt block re-injected after context compaction so pending work is never forgotten."""
    pending = unresolved_tasks(db, run_id)
    if not pending:
        return ""
    lines = [
        f"{TASK_REMINDER_MARKER} 上下文刚被压缩。以下是结构化任务账本（run_tasks）中尚未完成的任务，"
        "请勿把它们当成已完成；完成一个就用 update_task 更新状态并附 evidence：",
    ]
    for task in pending[:max_tasks]:
        lines.append(f"- {format_task_line(task)}")
    if len(pending) > max_tasks:
        lines.append(f"- …另有 {len(pending) - max_tasks} 个未完成任务，可用 list_tasks 查看")
    return "\n".join(lines)


def apply_task_reminder(db: Any, run_id: str, messages: list[dict[str, Any]]) -> bool:
    """Replace any stale reminder in ``messages`` with a fresh one right after the system prompt."""
    note = format_open_tasks_reminder(db, run_id)
    messages[:] = [
        message for message in messages if TASK_REMINDER_MARKER not in str(message.get("content") or "")
    ]
    if not note:
        return False
    insert_at = 1 if messages and messages[0].get("role") == "system" else 0
    messages.insert(insert_at, {"role": "system", "content": note})
    return True


def orphan_new_modules(workspace_root: str | Path, new_modules: Iterable[str | Path]) -> list[str]:
    """Layer-2 gate 3: freshly created ``src/**/*.py`` modules that nothing else references."""
    root = Path(workspace_root).resolve()
    src_dir = root / "src"
    if not src_dir.is_dir():
        return []
    orphans: list[str] = []
    for raw in new_modules:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved.suffix != ".py" or resolved.name == "__init__.py" or not resolved.is_file():
            continue
        if not resolved.is_relative_to(src_dir):
            continue
        stem = resolved.stem
        if len(stem) < 3:
            continue
        pattern = re.compile(rf"\b{re.escape(stem)}\b")
        referenced = False
        for other in src_dir.rglob("*.py"):
            try:
                if other.resolve() == resolved:
                    continue
                text = other.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if pattern.search(text):
                referenced = True
                break
        if not referenced:
            orphans.append(resolved.relative_to(root).as_posix())
    return sorted(orphans)


def dead_code_blocker(workspace_root: str | Path, new_modules: Iterable[str | Path]) -> list[str]:
    orphans = orphan_new_modules(workspace_root, new_modules)
    if not orphans:
        return []
    return [
        f"{_GATE_DEAD_CODE}：本轮新建的模块在 src/ 内没有任何引用（疑似死代码）：{', '.join(orphans)}。"
        " 请接线（被其它源码 import/调用）或删除后再调用 finish_task。"
    ]

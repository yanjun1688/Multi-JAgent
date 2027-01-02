"""Event-driven Actor/Mailbox and XML task-notification formatting for SubAgentRuntime."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape, quoteattr


@dataclass(slots=True)
class TaskNotification:
    """Structured asynchronous completion/exit notification delivered to an agent's mailbox."""

    notification_id: str
    kind: str
    source_id: str
    role: str
    status: str
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_xml(self) -> str:
        attrs = (
            f"id={quoteattr(str(self.notification_id))} "
            f"kind={quoteattr(str(self.kind))} "
            f"source={quoteattr(str(self.source_id))} "
            f"status={quoteattr(str(self.status))}"
        )
        lines = [
            f"<task-notification {attrs}>",
            f"  <role>{escape(str(self.role))}</role>",
            f"  <summary>{escape(str(self.summary))}</summary>",
        ]
        files_changed = self.payload.get("files_changed")
        if isinstance(files_changed, list) and files_changed:
            lines.append(f"  <files_changed>{escape(', '.join(str(x) for x in files_changed))}</files_changed>")
        artifacts = self.payload.get("artifacts")
        if isinstance(artifacts, list) and artifacts:
            lines.append(f"  <artifacts>{escape(', '.join(str(x) for x in artifacts))}</artifacts>")
        if "exit_code" in self.payload and self.payload["exit_code"] is not None:
            lines.append(f"  <exit_code>{escape(str(self.payload['exit_code']))}</exit_code>")
        error = self.payload.get("error")
        if error:
            lines.append(f"  <error>{escape(str(error)[:1000])}</error>")
        reply = self.payload.get("reply")
        if reply:
            lines.append(f"  <reply>{escape(str(reply)[:4000])}</reply>")
        lines.append("</task-notification>")
        return "\n".join(lines)


def format_notifications_message(notifications: list[TaskNotification]) -> str:
    """Format one or more TaskNotifications into a user-role context injection message."""
    header = "【后台任务事件通知（系统自动推送，无需轮询）】\n"
    body = "\n\n".join(note.to_xml() for note in notifications)
    return f"{header}{body}"


class AgentMailbox:
    """Thread-safe FIFO event mailbox with condition-variable sleep/wake (zero polling)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._queue: deque[TaskNotification] = deque()

    def post(self, notification: TaskNotification) -> None:
        with self._cond:
            self._queue.append(notification)
            self._cond.notify_all()

    def wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def has_unread(self) -> bool:
        with self._lock:
            return bool(self._queue)

    def drain(self, limit: int | None = None) -> list[TaskNotification]:
        with self._lock:
            if not self._queue:
                return []
            if limit is None or limit >= len(self._queue):
                items = list(self._queue)
                self._queue.clear()
                return items
            items = [self._queue.popleft() for _ in range(max(0, limit))]
            return items

    def consume_source(self, source_id: str) -> int:
        with self._lock:
            if not self._queue:
                return 0
            kept: deque[TaskNotification] = deque()
            removed = 0
            for item in self._queue:
                if item.source_id == source_id:
                    removed += 1
                else:
                    kept.append(item)
            self._queue = kept
            return removed

    def wait_any(
        self,
        timeout: float | None = None,
        predicate: Callable[[], bool] | None = None,
    ) -> list[TaskNotification]:
        deadline = time.monotonic() + float(timeout) if timeout is not None else None
        with self._cond:
            while not self._queue:
                if predicate is not None and predicate():
                    return []
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return []
                    self._cond.wait(timeout=remaining)
                else:
                    self._cond.wait()
            items = list(self._queue)
            self._queue.clear()
            return items

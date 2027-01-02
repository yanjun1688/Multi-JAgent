"""DSH-official append-only Context Event Log and surface replay engine."""

from __future__ import annotations

import copy
import json
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class ContextEvent:
    """Single immutable record in an agent's append-only context event log."""

    seq: int
    event_id: str
    ts: str
    type: str
    data: dict[str, Any]
    surface_op: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "seq": self.seq,
            "event_id": self.event_id,
            "ts": self.ts,
            "type": self.type,
            "data": self.data,
        }
        if self.surface_op is not None:
            payload["surfaceOp"] = self.surface_op
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ContextEvent:
        return cls(
            seq=int(raw.get("seq") or 0),
            event_id=str(raw.get("event_id") or ""),
            ts=str(raw.get("ts") or ""),
            type=str(raw.get("type") or ""),
            data=dict(raw.get("data") or {}),
            surface_op=(dict(raw["surfaceOp"]) if isinstance(raw.get("surfaceOp"), dict) else None),
        )


class ContextEventLog:
    """Append-only JSONL event log acting as the single source of truth for model context."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._events: list[ContextEvent] = []
        self._seq = 0
        self._load_existing()

    def _load_existing(self) -> None:
        if not self.path.exists():
            return
        with self._lock:
            self._events.clear()
            self._seq = 0
            for line in self.path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    raw = json.loads(stripped)
                except ValueError:
                    continue
                if isinstance(raw, dict):
                    evt = ContextEvent.from_dict(raw)
                    self._events.append(evt)
                    if evt.seq > self._seq:
                        self._seq = evt.seq

    def append(
        self,
        event_type: str,
        data: dict[str, Any] | None = None,
        *,
        surface_op: dict[str, Any] | None = None,
    ) -> ContextEvent:
        with self._lock:
            self._seq += 1
            seq = self._seq
            evt = ContextEvent(
                seq=seq,
                event_id=f"cevt-{seq:04d}-{uuid.uuid4().hex[:6]}",
                ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                type=str(event_type),
                data=copy.deepcopy(data or {}),
                surface_op=copy.deepcopy(surface_op) if surface_op is not None else None,
            )
            line = json.dumps(evt.to_dict(), ensure_ascii=False)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
            self._events.append(evt)
            return evt

    def append_message(self, message: dict[str, Any]) -> ContextEvent:
        return self.append("message", {"message": copy.deepcopy(message)})

    def sync_messages(self, messages: list[dict[str, Any]]) -> int:
        """Append any newly added tail messages not yet recorded in the log."""
        with self._lock:
            current = self.replay_surface()
            if not current:
                for msg in messages:
                    self.append_message(msg)
                return len(messages)
            if len(messages) >= len(current) and messages[: len(current)] == current:
                added = 0
                for msg in messages[len(current) :]:
                    self.append_message(msg)
                    added += 1
                return added
            return 0

    def replay_surface(self) -> list[dict[str, Any]]:
        """Deterministically materialize the current model-visible messages from the append-only log."""
        with self._lock:
            surface: list[dict[str, Any]] = []
            for evt in self._events:
                if evt.type == "message" and isinstance(evt.data.get("message"), dict):
                    surface.append(copy.deepcopy(evt.data["message"]))
                if isinstance(evt.surface_op, dict):
                    op = evt.surface_op.get("op")
                    if op == "replace":
                        repl = [copy.deepcopy(m) for m in (evt.surface_op.get("messages") or []) if isinstance(m, dict)]
                        if "span" in evt.surface_op and isinstance(evt.surface_op["span"], (list, tuple)):
                            start, end = int(evt.surface_op["span"][0]), int(evt.surface_op["span"][1])
                            surface[start:end] = repl
                        else:
                            surface = repl
                    elif op == "replace_at":
                        idx = int(evt.surface_op.get("index", -1))
                        msg = evt.surface_op.get("message")
                        if 0 <= idx < len(surface) and isinstance(msg, dict):
                            surface[idx] = copy.deepcopy(msg)
            return surface

    def all_events(self) -> list[ContextEvent]:
        with self._lock:
            return list(self._events)

    def list_events(self, event_types: set[str] | None = None) -> list[ContextEvent]:
        with self._lock:
            if not event_types:
                return list(self._events)
            return [e for e in self._events if e.type in event_types]

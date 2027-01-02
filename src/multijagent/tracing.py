"""Request-scoped trace propagation (OBS-04).

A trace id follows one logical unit of work (HTTP request → background run →
subagent tool calls → events persisted in SQLite). It is carried in a
``contextvars.ContextVar`` so that any code path — including ``db.add_event`` —
can stamp it without threading an explicit argument through every call site.

Design constraints:
  * No third-party dependencies and no global mutable state outside the
    ``ContextVar`` (thread/async safe).
  * Header value is sanitised before use so a hostile client cannot inject
    arbitrary text into logs, events or response headers.
  * Background threads must explicitly re-enter :func:`trace_context` (a plain
    ``ThreadPoolExecutor`` does not inherit contextvars by default).
"""

from __future__ import annotations

import contextvars
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

TRACE_HEADER = "X-Trace-ID"
MAX_TRACE_ID_LENGTH = 64

_ALLOWED_RE = re.compile(r"[^A-Za-z0-9._:-]+")

_trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("multijagent_trace_id", default=None)


def new_trace_id() -> str:
    """Return a fresh opaque trace id (16 hex chars, collision-safe per process)."""
    return uuid.uuid4().hex[:16]


def normalize_trace_id(raw: object) -> str | None:
    """Sanitise a client supplied trace id; return ``None`` when unusable."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    cleaned = _ALLOWED_RE.sub("-", text)[:MAX_TRACE_ID_LENGTH].strip("-")
    if not cleaned:
        return None
    return cleaned


def current_trace_id() -> str | None:
    """Return the active trace id for the current context, if any."""
    return _trace_id_var.get()


def set_trace_id(trace_id: str | None) -> contextvars.Token[str | None]:
    """Bind ``trace_id`` to the current context and return the reset token."""
    return _trace_id_var.set(normalize_trace_id(trace_id))


def reset_trace_id(token: contextvars.Token[str | None]) -> None:
    """Undo a previous :func:`set_trace_id`."""
    _trace_id_var.reset(token)


def ensure_trace_id(raw: object = None) -> str:
    """Reuse the active trace id, else adopt ``raw``, else generate a new one."""
    active = current_trace_id()
    if active:
        return active
    adopted = normalize_trace_id(raw)
    if adopted:
        return adopted
    return new_trace_id()


@contextmanager
def trace_context(trace_id: str | None = None) -> Iterator[str]:
    """Run a block with a bound trace id (reusing the active one when omitted)."""
    resolved = ensure_trace_id(trace_id)
    token = _trace_id_var.set(resolved)
    try:
        yield resolved
    finally:
        _trace_id_var.reset(token)

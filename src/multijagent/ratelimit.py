"""In-memory sliding-window rate limiting for auth endpoints (brute-force protection).

The limiter counts *failed* attempts per key inside a rolling time window, so normal
successful logins never consume quota. It is process-local and zero-dependency, which
matches the single-process deployment of this project; a shared store (Redis) would be
needed if the API is ever scaled to multiple workers.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque


class SlidingWindowLimiter:
    """Thread-safe failure counter with a rolling window per key."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = max(0, int(limit))
        self.window_seconds = float(window_seconds)
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.limit > 0 and self.window_seconds > 0

    def _prune(self, key: str, now: float) -> deque[float]:
        bucket = self._events.setdefault(key, deque())
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def retry_after(self, key: str, *, now: float | None = None) -> float:
        """Seconds until the oldest counted failure leaves the window (0 when not limited)."""
        if not self.enabled:
            return 0.0
        moment = time.monotonic() if now is None else float(now)
        with self._lock:
            bucket = self._prune(key, moment)
            if len(bucket) < self.limit:
                return 0.0
            return max(0.0, self.window_seconds - (moment - bucket[0]))

    def record_failure(self, key: str, *, now: float | None = None) -> None:
        if not self.enabled:
            return
        moment = time.monotonic() if now is None else float(now)
        with self._lock:
            bucket = self._prune(key, moment)
            bucket.append(moment)

    def record_success(self, key: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._events.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()

    def blocked(self, key: str, *, now: float | None = None) -> tuple[bool, int]:
        """Return ``(blocked, retry_after_seconds)``; retry-after is rounded up to at least 1."""
        wait = self.retry_after(key, now=now)
        if wait <= 0:
            return (False, 0)
        return (True, max(1, math.ceil(wait)))

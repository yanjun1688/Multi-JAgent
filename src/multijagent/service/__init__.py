"""Application service used by the CLI and the dashboard API."""

from __future__ import annotations

import threading
from collections import deque
from typing import Any

from ..config import Settings
from ..db import Database
from ..storage import ArtifactStore
from ..subagents import SubAgentOrchestrator
from ..tools import DeploymentManager, TestRunner
from .execution_mixin import ExecutionServiceMixin
from .run_lifecycle_mixin import RunLifecycleMixin
from .stream_hub import (
    STARTER_GOALS,
    ConflictError,
    EventSink,
    LiveStreamHub,
    NotFoundError,
    ServiceError,
    _new_run_id,
)
from .workspace_mixin import WorkspaceServiceMixin


class RunService(RunLifecycleMixin, WorkspaceServiceMixin, ExecutionServiceMixin):
    """Coordinates persistence, workspace isolation and background agent execution."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.db_path)
        self.artifacts = ArtifactStore(self.db, settings.runs_dir)
        self.test_runner = TestRunner(self.artifacts, settings.runs_dir)
        self.deployment_manager = DeploymentManager(settings, self.artifacts)
        self._threads: dict[str, threading.Thread] = {}
        self._orchestrators: dict[str, SubAgentOrchestrator] = {}
        self._live_hub = LiveStreamHub()
        self._lock = threading.RLock()
        self._run_slots = threading.Semaphore(max(1, int(getattr(settings, "max_concurrent_runs", 4))))
        # Backwards-compatible alias: older code/tests referenced _run_semaphore.
        self._run_semaphore = self._run_slots
        self._pending_runs: deque[tuple[str, dict[str, Any]]] = deque()
        # 活跃 SSE 订阅数（/api/metrics 的 multijagent_sse_connections）。
        self._sse_connections = 0



__all__ = [
    "STARTER_GOALS",
    "ConflictError",
    "EventSink",
    "LiveStreamHub",
    "NotFoundError",
    "RunService",
    "ServiceError",
    "_new_run_id",
]

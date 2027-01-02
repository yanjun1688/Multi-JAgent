"""Iteration round: run ownership must be claimed atomically with run creation."""

from __future__ import annotations

from pathlib import Path

from multijagent.config import Settings
from multijagent.models import TaskBrief
from multijagent.web.app import create_app


def _service(tmp_path: Path):
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    app = create_app(settings)
    return app.state.service


def test_new_run_claims_worker_pid_and_survives_recovery(tmp_path: Path) -> None:
    service = _service(tmp_path)
    run = service.create_run(TaskBrief(title="Ownership", description="claim pid on insert"))
    rid = str(run["id"])

    assert service.db.worker_alive(rid) is True

    # Another worker starting up must not treat this fresh run as stale.
    service.db.recover_interrupted()

    assert service.db.get_run(rid)["status"] == "queued"


def test_recovery_still_marks_runs_with_dead_owner(tmp_path: Path) -> None:
    service = _service(tmp_path)
    run = service.create_run(TaskBrief(title="Stale owner", description="dead pid recovery"))
    rid = str(run["id"])

    service.db.set_worker_pid(rid, 999_999_999)
    service.db.recover_interrupted()

    assert service.db.get_run(rid)["status"] == "interrupted"

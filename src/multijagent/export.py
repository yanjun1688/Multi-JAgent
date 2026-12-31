"""Portable delivery bundle: run summary + all artifact versions + workspace."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from .db import Database

EXCLUDED_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "venv", "data", "node_modules", ".git"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".log", ".tmp"}
EXPORT_LIMIT_BYTES = 200 * 1024 * 1024


def _sensitive_filename(name: str) -> bool:
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")


def _should_skip_file(path: Path, root: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    if any(part in EXCLUDED_DIRS for part in relative.parts[:-1]):
        return True
    if path.is_symlink() or not path.is_file():
        return True
    if _sensitive_filename(path.name) or path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return path.name.endswith(".multij-agent.tmp")


def build_run_export(db: Database, runs_dir: str | Path, run_id: str) -> tuple[bytes, str]:
    """Return ``(zip_bytes, filename)`` for a run, excluding secrets and local state."""
    run = db.get_run(run_id)
    if run is None:
        raise KeyError(f"运行不存在: {run_id}")
    root = Path(runs_dir).resolve()
    run_dir = (root / run_id).resolve()
    if not run_dir.is_relative_to(root) or not run_dir.is_dir():
        raise FileNotFoundError(f"运行目录不存在: {run_id}")

    summary: dict[str, Any] = {key: value for key, value in run.items() if key != "workspace_path"}
    summary["export_version"] = "1.0"
    summary["workspace_root"] = "workspace"
    for artifact in summary.get("artifacts", []):
        artifact["archive_path"] = (
            f"artifacts/{artifact['stage_id']}/v{artifact['version']}/{artifact['name']}"
        )

    readme = (
        "Multi-JAgent SubAgent delivery bundle\n"
        "=====================================\n\n"
        f"Run: {run_id}\n"
        f"Title: {run.get('title', '')}\n"
        f"Status: {run.get('status', '')}\n\n"
        "Contents:\n"
        "  run-summary.json  - run, subagents, messages, artifact metadata and audit events\n"
        "  artifacts/        - every versioned evidence artifact (docs, reports, deployment record)\n"
        "  workspace/        - the delivered source project (secrets, caches and local DBs excluded)\n\n"
        "No API keys, .env files, SQLite databases, logs or runtime state are included.\n"
        "Evidence is a point-in-time snapshot; verify deployment records before reuse.\n"
    )

    buffer = io.BytesIO()
    total_bytes = 0
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr("README.txt", readme)
        archive.writestr(
            "run-summary.json",
            json.dumps(summary, ensure_ascii=False, indent=2),
        )
        artifacts_dir = run_dir / "artifacts"
        if artifacts_dir.is_dir():
            for path in sorted(artifacts_dir.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                total_bytes += path.stat().st_size
                if total_bytes > EXPORT_LIMIT_BYTES:
                    raise ValueError("导出内容超过 200 MB 上限")
                archive.write(path, (Path("artifacts") / path.relative_to(artifacts_dir)).as_posix())

        workspace = run_dir / "workspace"
        if workspace.is_dir():
            for path in sorted(workspace.rglob("*")):
                if _should_skip_file(path, workspace):
                    continue
                total_bytes += path.stat().st_size
                if total_bytes > EXPORT_LIMIT_BYTES:
                    raise ValueError("导出内容超过 200 MB 上限")
                archive.write(path, (Path("workspace") / path.relative_to(workspace)).as_posix())

    return buffer.getvalue(), f"{run_id}-delivery.zip"

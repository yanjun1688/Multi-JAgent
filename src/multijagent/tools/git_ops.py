"""Git inspection and isolated Worktree management for parallel SubAgents."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

_GIT_STATUS_CACHE: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_GIT_STATUS_LOCK = threading.Lock()
_GIT_STATUS_TTL_SEC = 2.5


def _has_git_dir(path: Path) -> bool:
    cur = path.resolve()
    return any((candidate / ".git").exists() for candidate in (cur, *cur.parents))


def _run_git(cwd: Path, args: list[str], *, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def is_git_repo(root: str | Path) -> bool:
    p = Path(root)
    if not p.is_dir() or not _has_git_dir(p):
        return False
    res = _run_git(p, ["rev-parse", "--is-inside-work-tree"])
    return res.returncode == 0 and res.stdout.strip().lower() == "true"


def git_status_and_diff(root: str | Path, *, max_diff_chars: int = 40_000) -> dict[str, Any]:
    repo = Path(root).resolve()
    if not repo.is_dir() or not _has_git_dir(repo):
        return {"is_git_repo": False, "branch": "", "head": "", "clean": True, "changed_files": [], "diff": "", "stat": ""}

    cache_key = (str(repo), int(max_diff_chars))
    now = time.monotonic()
    with _GIT_STATUS_LOCK:
        cached = _GIT_STATUS_CACHE.get(cache_key)
        if cached is not None and (now - cached[0]) < _GIT_STATUS_TTL_SEC:
            return dict(cached[1])

    if not is_git_repo(repo):
        return {"is_git_repo": False, "branch": "", "head": "", "clean": True, "changed_files": [], "diff": "", "stat": ""}

    branch = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    head = _run_git(repo, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    status_res = _run_git(repo, ["status", "--porcelain"])
    changed: list[dict[str, str]] = []
    for line in status_res.stdout.splitlines():
        if len(line) >= 4:
            changed.append({"status": line[:2].strip() or "?", "path": line[3:].strip()})
    # Compare the working tree against HEAD so both staged and unstaged edits
    # are visible. ``git apply --3way`` (used by WorktreeManager.merge_back)
    # stages its result, and plain ``git diff`` alone would then report an
    # empty diff even though ``git status`` says the repo is dirty.
    if head:
        stat = _run_git(repo, ["diff", "--stat", "HEAD"]).stdout.strip()
        diff_raw = _run_git(repo, ["diff", "HEAD"]).stdout
    else:
        stat = _run_git(repo, ["diff", "--cached", "--stat"]).stdout.strip()
        diff_raw = _run_git(repo, ["diff", "--cached"]).stdout
    truncated = len(diff_raw) > max_diff_chars
    result = {
        "is_git_repo": True,
        "branch": branch,
        "head": head,
        "clean": len(changed) == 0,
        "changed_files": changed,
        "stat": stat,
        "diff": diff_raw[:max_diff_chars],
        "diff_truncated": truncated,
    }
    with _GIT_STATUS_LOCK:
        if len(_GIT_STATUS_CACHE) >= 32:
            _GIT_STATUS_CACHE.clear()
        _GIT_STATUS_CACHE[cache_key] = (now, result)
    return dict(result)


class WorktreeManager:
    """Creates, merges, and cleans up isolated git worktrees for SubAgents."""

    def __init__(self, repo_root: str | Path, worktrees_dir: str | Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.worktrees_dir = Path(worktrees_dir).resolve()
        self.worktrees_dir.mkdir(parents=True, exist_ok=True)

    def create(self, subagent_id: str) -> Path:
        wt_path = (self.worktrees_dir / subagent_id).resolve()
        if wt_path.exists():
            self.remove(wt_path)
        res = _run_git(self.repo_root, ["worktree", "add", "--detach", str(wt_path), "HEAD"], timeout=30.0)
        if res.returncode != 0:
            raise RuntimeError(f"创建 Git Worktree 失败: {(res.stderr or res.stdout).strip()}")
        return wt_path

    def merge_back(self, subagent_id: str, worktree_path: Path) -> dict[str, Any]:
        _run_git(worktree_path, ["add", "-N", "."])
        status_res = _run_git(worktree_path, ["status", "--porcelain"])
        changed = [line[3:].strip() for line in status_res.stdout.splitlines() if len(line) >= 4]
        diff_res = _run_git(worktree_path, ["diff", "HEAD"])
        patch = diff_res.stdout
        if not patch.strip():
            return {"ok": True, "applied": False, "changed_files": changed, "subagent_id": subagent_id}

        apply_proc = subprocess.run(
            ["git", "apply", "--3way", "-"],
            cwd=str(self.repo_root),
            input=patch,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30.0,
            check=False,
        )
        if apply_proc.returncode != 0:
            apply_proc = subprocess.run(
                ["git", "apply", "-"],
                cwd=str(self.repo_root),
                input=patch,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30.0,
                check=False,
            )
        if apply_proc.returncode != 0:
            return {
                "ok": False,
                "applied": False,
                "changed_files": changed,
                "subagent_id": subagent_id,
                "conflict_error": (apply_proc.stderr or apply_proc.stdout).strip()[:800],
            }
        return {"ok": True, "applied": True, "changed_files": changed, "subagent_id": subagent_id}

    def remove(self, worktree_path: Path) -> None:
        _run_git(self.repo_root, ["worktree", "remove", "--force", str(worktree_path)])
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        _run_git(self.repo_root, ["worktree", "prune"])

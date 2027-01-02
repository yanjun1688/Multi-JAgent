"""Lightweight compiled .gitignore matcher for workspace traversal."""

from __future__ import annotations

import fnmatch
from pathlib import Path

_MAX_FILE_BYTES = 1_500_000
_IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".git", "data", ".venv", "venv", "node_modules"}
_BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".svg",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".7z",
        ".rar",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pyc",
        ".pyo",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".bin",
    }
)


class _GitIgnoreRules:
    """Lightweight compiled .gitignore matcher for fast native os.scandir traversal."""

    __slots__ = ("dir_names", "base_globs", "rel_globs")

    def __init__(self, dir_names: set[str], base_globs: list[str], rel_globs: list[str]) -> None:
        self.dir_names = dir_names
        self.base_globs = base_globs
        self.rel_globs = rel_globs

    def matches_dir(self, name: str, rel_posix: str) -> bool:
        if name in self.dir_names:
            return True
        if any(fnmatch.fnmatch(name, pat) for pat in self.base_globs):
            return True
        if self.rel_globs:
            return any(fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(rel_posix + "/", pat) for pat in self.rel_globs)
        return False

    def matches_file(self, name: str, rel_posix: str) -> bool:
        if any(fnmatch.fnmatch(name, pat) for pat in self.base_globs):
            return True
        if self.rel_globs:
            return any(fnmatch.fnmatch(rel_posix, pat) for pat in self.rel_globs)
        return False


def _load_gitignore_rules(base_dir: Path) -> _GitIgnoreRules | None:
    """Find nearest .git/.gitignore up the tree and compile ignore rules in <0.5ms."""
    cur = base_dir
    gitignore_path: Path | None = None
    for _ in range(8):
        cand = cur / ".gitignore"
        if cand.is_file():
            gitignore_path = cand
            break
        if (cur / ".git").exists() or cur.parent == cur:
            break
        cur = cur.parent
    if gitignore_path is None:
        return None
    try:
        raw = gitignore_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    dir_names: set[str] = set()
    base_globs: list[str] = []
    rel_globs: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("!"):
            continue
        is_dir_only = s.endswith("/")
        clean = s.strip("/")
        if not clean:
            continue
        if "/" in clean:
            rel_globs.append(clean)
        elif is_dir_only and not any(ch in clean for ch in "*?["):
            dir_names.add(clean)
        else:
            if is_dir_only:
                dir_names.add(clean)
            base_globs.append(clean)
    if not (dir_names or base_globs or rel_globs):
        return None
    return _GitIgnoreRules(dir_names, base_globs, rel_globs)

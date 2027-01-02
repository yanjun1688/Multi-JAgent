"""Read, grep, glob, and directory traversal methods for Workspace."""

from __future__ import annotations

import fnmatch
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any

from .artifacts import StorageError
from .gitignore import _BINARY_EXTENSIONS, _IGNORED_DIRS, _load_gitignore_rules


class WorkspaceSearchMixin:
    def read_text_lines(
        self,
        relative_path: str,
        *,
        start_line: int | None = None,
        end_line: int | None = None,
        max_chars: int = 30_000,
    ) -> dict[str, Any]:
        path, relative = self._resolve(relative_path)
        if not path.is_file():
            raise StorageError(f"文件不存在: {relative}")
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        if start_line is None and end_line is None:
            truncated = len(text) > max_chars
            return {
                "path": relative,
                "content": text[:max_chars],
                "size": len(raw),
                "total_lines": text.count("\n") + (1 if text else 0),
                "truncated": truncated,
            }
        all_lines = text.splitlines()
        total_lines = len(all_lines)
        start = max(1, int(start_line or 1))
        end = min(total_lines, int(end_line or total_lines))
        if start > end and total_lines > 0:
            raise StorageError(f"start_line ({start}) 不能大于 end_line ({end})")
        selected = all_lines[start - 1 : end] if total_lines > 0 else []
        numbered = "\n".join(f"{idx}: {line}" for idx, line in enumerate(selected, start=start))
        truncated = len(numbered) > max_chars
        return {
            "path": relative,
            "content": numbered[:max_chars],
            "start_line": start,
            "end_line": end,
            "total_lines": total_lines,
            "size": len(raw),
            "truncated": truncated,
        }

    def grep_search(
        self,
        pattern: str,
        *,
        path_prefix: str = "",
        glob: str = "",
        case_sensitive: bool = False,
        max_matches: int = 50,
    ) -> dict[str, Any]:
        if not isinstance(pattern, str) or not pattern:
            raise StorageError("搜索模式 pattern 不能为空")
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            regex = re.compile(pattern, flags)
        except re.error as exc:
            raise StorageError(f"正则表达式无效: {exc}") from exc

        dir_mode = False
        norm_prefix = path_prefix.strip().replace("\\", "/").lstrip("./")
        if path_prefix and path_prefix.strip():
            try:
                base_dir, _ = self._resolve_dir(path_prefix)
                dir_mode = True
                candidates = self.list_files(limit=1000, path=path_prefix)
            except StorageError:
                base_dir = self.root
                candidates = self.list_files(limit=1000)
        else:
            base_dir = self.root
            candidates = self.list_files(limit=1000)

        limit = max(1, min(int(max_matches), 200))
        filtered_paths: list[tuple[str, Path]] = []
        for item in candidates:
            rel = item["path"]
            if not dir_mode and norm_prefix and not rel.startswith(norm_prefix):
                continue
            if glob and not fnmatch.fnmatch(rel, glob) and not PurePosixPath(rel).match(glob):
                continue
            ext = os.path.splitext(rel)[1].lower()
            if ext in _BINARY_EXTENSIONS:
                continue
            file_path = Path(rel) if Path(rel).is_absolute() else (self.root / rel)
            if dir_mode and not Path(rel).is_absolute():
                alt = base_dir / rel
                if alt.is_file():
                    file_path = alt
            filtered_paths.append((rel, file_path))

        b_regex: re.Pattern[bytes] | None = None
        if pattern.isascii():
            try:
                b_regex = re.compile(pattern.encode("ascii"), flags)
            except re.error:
                b_regex = None

        def _scan_one(entry: tuple[str, Path]) -> list[dict[str, Any]]:
            rel, file_path = entry
            try:
                raw = file_path.read_bytes()
            except OSError:
                return []
            if not raw or b"\x00" in raw[:4096]:
                return []
            file_hits: list[dict[str, Any]] = []
            if b_regex is not None:
                if b_regex.search(raw) is None:
                    return []
                line_no = 1
                prev_pos = 0
                last_line_start = -1
                for m in b_regex.finditer(raw):
                    start = m.start()
                    line_no += raw.count(b"\n", prev_pos, start)
                    prev_pos = start
                    ls = raw.rfind(b"\n", 0, start) + 1
                    if ls == last_line_start:
                        continue
                    last_line_start = ls
                    le = raw.find(b"\n", start)
                    if le == -1:
                        le = len(raw)
                    line_bytes = raw[ls:le].rstrip(b"\r")
                    file_hits.append(
                        {
                            "path": rel,
                            "line": line_no,
                            "text": line_bytes.decode("utf-8", errors="replace")[:300],
                        }
                    )
                    if len(file_hits) >= limit:
                        break
                return file_hits

            text = raw.decode("utf-8", errors="replace")
            if regex.search(text) is None:
                return []
            line_no = 1
            prev_pos = 0
            last_line_start = -1
            for m in regex.finditer(text):
                start = m.start()
                line_no += text.count("\n", prev_pos, start)
                prev_pos = start
                ls = text.rfind("\n", 0, start) + 1
                if ls == last_line_start:
                    continue
                last_line_start = ls
                le = text.find("\n", start)
                if le == -1:
                    le = len(text)
                file_hits.append({"path": rel, "line": line_no, "text": text[ls:le].rstrip("\r")[:300]})
                if len(file_hits) >= limit:
                    break
            return file_hits

        matches: list[dict[str, Any]] = []
        truncated = False
        if len(filtered_paths) >= 24:
            workers = min(8, os.cpu_count() or 4)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for file_hits in pool.map(_scan_one, filtered_paths):
                    if not file_hits:
                        continue
                    remaining = limit - len(matches)
                    if len(file_hits) >= remaining:
                        matches.extend(file_hits[:remaining])
                        truncated = True
                        break
                    matches.extend(file_hits)
        else:
            for entry in filtered_paths:
                file_hits = _scan_one(entry)
                if not file_hits:
                    continue
                remaining = limit - len(matches)
                if len(file_hits) >= remaining:
                    matches.extend(file_hits[:remaining])
                    truncated = True
                    break
                matches.extend(file_hits)
        return {"pattern": pattern, "count": len(matches), "truncated": truncated, "matches": matches}

    def glob_files(self, pattern: str, *, path: str = "", limit: int = 200) -> list[dict[str, Any]]:
        if not isinstance(pattern, str) or not pattern.strip():
            raise StorageError("glob 模式不能为空")
        clean = pattern.strip().replace("\\", "/").lstrip("./")
        max_items = max(1, min(int(limit), 500))
        base_dir, _ = self._resolve_dir(path)
        matched: list[dict[str, Any]] = []
        for item in self.list_files(limit=2000, path=path):
            rel = item["path"]
            sub_rel = rel
            if base_dir != self.root:
                p_obj = Path(rel) if Path(rel).is_absolute() else (self.root / rel)
                if p_obj.is_relative_to(base_dir):
                    sub_rel = p_obj.relative_to(base_dir).as_posix()
            if (
                fnmatch.fnmatch(rel, clean)
                or PurePosixPath(rel).match(clean)
                or fnmatch.fnmatch(sub_rel, clean)
                or PurePosixPath(sub_rel).match(clean)
            ):
                matched.append(item)
                if len(matched) >= max_items:
                    break
        return matched

    def read_text(self, relative_path: str, *, max_chars: int = 30_000) -> dict[str, Any]:
        path, relative = self._resolve(relative_path)
        if not path.is_file():
            raise StorageError(f"文件不存在: {relative}")
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        truncated = len(text) > max_chars
        return {
            "path": relative,
            "content": text[:max_chars],
            "size": len(raw),
            "truncated": truncated,
        }

    def list_entries(self, *, path: str = "", limit: int = 40) -> list[dict[str, Any]]:
        """Return strictly depth=1 directory/file entries (`pwd + ls -F` semantics)."""
        base_dir, _ = self._resolve_dir(path)
        dirs: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        try:
            with os.scandir(base_dir) as it:
                for entry in it:
                    name = entry.name
                    if name.endswith(".multij-agent.tmp"):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        if is_dir:
                            if name in _IGNORED_DIRS:
                                continue
                            entry_path = Path(entry.path)
                            rel = (
                                entry_path.relative_to(self.root).as_posix()
                                if entry_path.is_relative_to(self.root)
                                else entry_path.as_posix()
                            )
                            dirs.append({"path": f"{rel.rstrip('/')}/", "type": "dir", "size": 0})
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    entry_path = Path(entry.path)
                    rel = (
                        entry_path.relative_to(self.root).as_posix()
                        if entry_path.is_relative_to(self.root)
                        else entry_path.as_posix()
                    )
                    files.append({"path": rel, "type": "file", "size": stat.st_size})
        except OSError:
            return []
        dirs.sort(key=lambda d: d["path"].lower())
        files.sort(key=lambda f: f["path"].lower())
        return (dirs + files)[: max(1, limit)]

    def list_files(
        self,
        limit: int = 250,
        *,
        path: str = "",
        max_depth: int | None = None,
        timeout_ms: int = 800,
        max_dirs_scanned: int = 2000,
    ) -> list[dict[str, Any]]:
        base_dir, _ = self._resolve_dir(path)
        ignore_rules = _load_gitignore_rules(base_dir)
        items: list[dict[str, Any]] = []
        dirs_scanned = 0
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        stack: list[tuple[Path, str, int]] = [(base_dir, "", 0)]
        root_resolved = self.root

        while stack:
            cur_dir, rel_prefix, depth = stack.pop()
            dirs_scanned += 1
            if dirs_scanned > max_dirs_scanned or time.monotonic() >= deadline:
                break
            try:
                with os.scandir(cur_dir) as it:
                    sub_dirs: list[tuple[Path, str, int]] = []
                    cur_files: list[tuple[str, str, int]] = []
                    for entry in it:
                        name = entry.name
                        if name.endswith(".multij-agent.tmp"):
                            continue
                        rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if name in _IGNORED_DIRS:
                                    continue
                                if ignore_rules is not None and ignore_rules.matches_dir(name, rel_posix):
                                    continue
                                if max_depth is None or depth + 1 < max_depth:
                                    sub_dirs.append((Path(entry.path), rel_posix, depth + 1))
                            elif entry.is_file(follow_symlinks=False):
                                if ignore_rules is not None and ignore_rules.matches_file(name, rel_posix):
                                    continue
                                st = entry.stat(follow_symlinks=False)
                                entry_path = Path(entry.path)
                                display_path = (
                                    entry_path.relative_to(root_resolved).as_posix()
                                    if entry_path.is_relative_to(root_resolved)
                                    else entry_path.as_posix()
                                )
                                cur_files.append((name.lower(), display_path, st.st_size))
                        except OSError:
                            continue
            except OSError:
                continue

            if cur_files:
                cur_files.sort(key=lambda t: t[0])
                for _, display_path, sz in cur_files:
                    items.append({"path": display_path, "size": sz})
                    if len(items) >= limit:
                        return items
            if sub_dirs:
                sub_dirs.sort(key=lambda t: t[1].lower(), reverse=True)
                stack.extend(sub_dirs)

        return items

    def exists(self, relative_path: str) -> bool:
        try:
            path, _ = self._resolve(relative_path)
        except StorageError:
            return False
        return path.is_file()

    def read_strict(self, relative_path: str) -> str:
        path, _ = self._resolve(relative_path)
        return path.read_text(encoding="utf-8", errors="replace")

    def size(self, relative_path: str) -> int:
        try:
            path, _ = self._resolve(relative_path)
        except StorageError:
            return 0
        return path.stat().st_size if path.is_file() else 0

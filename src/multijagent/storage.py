"""Artifact storage and the workspace boundary used by file tools."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any

from .db import Database

ARTIFACT_TITLES: dict[str, str] = {
    "requirements.md": "需求规格说明书",
    "requirements.json": "需求结构化契约",
    "product.md": "产品方案",
    "backlog.json": "产品待办与故事地图",
    "contracts.md": "功能与接口契约",
    "design-system.json": "设计令牌",
    "ui-spec.md": "UI 设计规范",
    "wireframe.html": "低保真线框图",
    "test-plan.md": "测试计划",
    "test-output.txt": "测试原始输出",
    "test-results.json": "自动化测试结果",
    "test-report.md": "测试报告",
    "deployment.json": "本地部署记录",
}

MEDIA_TYPES: dict[str, str] = {
    ".md": "text/markdown",
    ".json": "application/json",
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".txt": "text/plain",
    ".yml": "text/yaml",
    ".yaml": "text/yaml",
    ".svg": "image/svg+xml",
}

_ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")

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
_OMITTED_HINTS = (
    "此处从历史中省略",
    "content omitted from history",
    "content_omitted",
    "Content was already written to disk and is omitted from history",
)


class StorageError(ValueError):
    """Raised when a tool asks to write outside its policy or the sandbox."""


def _reject_omitted_placeholder(content: str, kind: str) -> None:
    """Refuse to persist context-compaction placeholders as if they were real content."""
    compact = content.strip()
    if len(compact) <= 1200 and any(hint in compact for hint in _OMITTED_HINTS):
        raise StorageError(
            f"拒绝写入：{kind}内容看起来是上下文压缩占位符，而不是真实内容。"
            "请先用 read_file 读取现有文件或重新生成完整内容，再执行写入。"
        )


class ArtifactStore:
    def __init__(self, db: Database, runs_dir: str | Path) -> None:
        self.db = db
        self.runs_dir = Path(runs_dir).resolve()

    @staticmethod
    def validate_name(name: str) -> str:
        if not isinstance(name, str) or not _ARTIFACT_NAME.match(name):
            raise StorageError("产物文件名只能包含字母、数字、点、下划线和连字符，且不能包含目录")
        if ".." in name:
            raise StorageError("产物文件名不能包含 '..'")
        return name

    def write_text(
        self,
        *,
        run_id: str,
        stage_id: str,
        version: int,
        name: str,
        content: str,
        title: str | None = None,
        media_type: str | None = None,
    ) -> dict[str, Any]:
        stage_id = self.validate_name(stage_id)
        name = self.validate_name(name)
        if not isinstance(content, str):
            raise StorageError("产物内容必须是字符串")
        _reject_omitted_placeholder(content, "产物")
        data = content.encode("utf-8")
        if len(data) > _MAX_FILE_BYTES:
            raise StorageError(f"产物超过 {_MAX_FILE_BYTES // 1000} KB 上限")
        target_dir = (self.runs_dir / run_id / "artifacts" / stage_id / f"v{version}").resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        path = (target_dir / name).resolve()
        if not path.is_relative_to(target_dir):
            raise StorageError("非法产物路径")
        path.write_bytes(data)
        suffix = Path(name).suffix.lower()
        resolved_media = media_type or MEDIA_TYPES.get(suffix, "text/plain")
        resolved_title = title or ARTIFACT_TITLES.get(name, name)
        digest = hashlib.sha256(data).hexdigest()
        return self.db.add_artifact(
            run_id=run_id,
            stage_id=stage_id,
            version=version,
            name=name,
            title=resolved_title,
            media_type=resolved_media,
            path=str(path),
            size=len(data),
            sha256=digest,
        )

    def read_record(self, record: dict[str, Any]) -> str:
        path = Path(record["path"])
        if not path.is_file():
            raise FileNotFoundError(f"产物文件不存在: {record['name']}")
        return path.read_text(encoding="utf-8", errors="replace")

    def read_latest(self, run_id: str, stage_id: str, name: str) -> str | None:
        record = self.db.get_latest_artifact_record(run_id, stage_id, name)
        if record is None:
            return None
        try:
            return self.read_record(record)
        except FileNotFoundError:
            return None

    def read_by_id(self, artifact_id: int) -> dict[str, Any] | None:
        record = self.db.get_artifact_record(artifact_id)
        if record is None:
            return None
        try:
            record["content"] = self.read_record(record)
        except FileNotFoundError:
            record["content"] = ""
        return record


class Workspace:
    """Sandboxed file access rooted at ``runs/<id>/workspace``."""

    def __init__(self, root: str | Path, *, allow_outside: bool = False) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.allow_outside = allow_outside
        self._lock = threading.RLock()

    def _resolve(self, relative_path: str) -> tuple[Path, str]:
        if not isinstance(relative_path, str) or not relative_path.strip() or "\x00" in relative_path:
            raise StorageError("路径不能为空或包含非法字符")
        raw = relative_path.strip().replace("\\", "/")
        try:
            is_abs = raw.startswith("/") or (len(raw) > 1 and raw[1] == ":") or Path(raw).is_absolute()
            if is_abs:
                candidate = Path(relative_path.strip()).resolve()
                if not self.allow_outside and not candidate.is_relative_to(self.root):
                    raise StorageError(f"只允许访问工作区内路径（当前工作区: {self.root}）")
            else:
                candidate = (self.root / raw).resolve()
                if not self.allow_outside and (candidate == self.root or not candidate.is_relative_to(self.root)):
                    raise StorageError(f"路径越出工作区边界（当前工作区: {self.root}）")
        except StorageError:
            raise
        except (OSError, ValueError) as exc:
            raise StorageError(f"非法路径: {exc}") from exc
        if candidate == self.root:
            raise StorageError("路径不能指向工作区根目录本身")
        if candidate.is_relative_to(self.root):
            return candidate, candidate.relative_to(self.root).as_posix()
        return candidate, candidate.as_posix()

    def _resolve_dir(self, directory: str | None = None) -> tuple[Path, str]:
        if directory is None or not str(directory).strip() or str(directory).strip() in {".", "./"}:
            return self.root, "."
        raw_str = str(directory).strip()
        if "\x00" in raw_str:
            raise StorageError("目录路径包含非法字符")
        raw = raw_str.replace("\\", "/")
        try:
            is_abs = raw.startswith("/") or (len(raw) > 1 and raw[1] == ":") or Path(raw).is_absolute()
            candidate = Path(raw_str).resolve() if is_abs else (self.root / raw).resolve()
            if not self.allow_outside and not candidate.is_relative_to(self.root):
                raise StorageError(f"目录越出工作区边界（当前工作区: {self.root}）")
        except StorageError:
            raise
        except (OSError, ValueError) as exc:
            raise StorageError(f"非法目录路径: {exc}") from exc
        if not candidate.is_dir():
            raise StorageError(f"目录不存在或不是目录: {raw_str}")
        if candidate == self.root:
            return candidate, "."
        if candidate.is_relative_to(self.root):
            return candidate, candidate.relative_to(self.root).as_posix()
        return candidate, candidate.as_posix()

    def info(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "allow_outside": self.allow_outside,
            "is_git_repo": (self.root / ".git").exists(),
        }

    def mkdir_scoped(self, relative_path: str, write_scope: tuple[str, ...]) -> dict[str, Any]:
        path, relative = self._resolve(relative_path)
        self._check_write_scope(relative, write_scope)
        with self._lock:
            if path.exists() and not path.is_dir():
                raise StorageError(f"目标已存在且不是目录: {relative}")
            path.mkdir(parents=True, exist_ok=True)
        return {"path": relative, "created": True}

    @staticmethod
    def _check_write_scope(relative: str, write_scope: tuple[str, ...]) -> None:
        if not write_scope:
            raise StorageError("当前代理为只读权限，无权修改工作区文件")
        if "*" in write_scope:
            return
        for raw_prefix in write_scope:
            prefix = raw_prefix.strip().replace("\\", "/")
            while prefix.startswith("./"):
                prefix = prefix[2:]
            if not prefix:
                continue
            if prefix == "*" or relative == prefix:
                return
            if prefix.endswith("/") and relative.startswith(prefix):
                return
            if not prefix.endswith("/") and relative.startswith(prefix + "/"):
                return
        raise StorageError(f"当前代理无权修改 {relative}，允许范围: {', '.join(write_scope)}")

    def write_text_scoped(self, relative_path: str, content: str, write_scope: tuple[str, ...]) -> dict[str, Any]:
        if not isinstance(content, str):
            raise StorageError("文件内容必须是字符串")
        _reject_omitted_placeholder(content, "文件")
        path, relative = self._resolve(relative_path)
        self._check_write_scope(relative, write_scope)
        return self._write_resolved(path, relative, content)

    def _write_resolved(self, path: Path, relative: str, content: str) -> dict[str, Any]:
        if relative.endswith("/"):
            raise StorageError("路径必须指向文件")
        data = content.encode("utf-8")
        if len(data) > _MAX_FILE_BYTES:
            raise StorageError(f"单个文件超过 {_MAX_FILE_BYTES // 1000} KB 上限")
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_dir():
                raise StorageError(f"目标是目录，不能写入: {relative}")
            temp = path.with_name(path.name + ".multij-agent.tmp")
            temp.write_bytes(data)
            temp.replace(path)
        return {
            "path": relative,
            "size": len(data),
            "lines": content.count("\n") + (1 if content else 0),
        }

    def edit_text_scoped(
        self,
        relative_path: str,
        old_text: str,
        new_text: str,
        write_scope: tuple[str, ...],
        *,
        replace_all: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(old_text, str) or not old_text:
            raise StorageError("old_text 不能为空")
        if not isinstance(new_text, str):
            raise StorageError("new_text 必须是字符串")
        _reject_omitted_placeholder(new_text, "文件")
        path, relative = self._resolve(relative_path)
        self._check_write_scope(relative, write_scope)
        with self._lock:
            if not path.is_file():
                raise StorageError(f"文件不存在: {relative}")
            original = path.read_text(encoding="utf-8", errors="replace")
            count = original.count(old_text)
            if count == 0:
                # Fallback: trailing-whitespace-normalized line match when uniquely matched once.
                orig_lines = original.splitlines(keepends=True)
                old_lines = old_text.splitlines()
                if old_lines:
                    stripped_old = [line.rstrip() for line in old_lines]
                    matches: list[tuple[int, int]] = []
                    n = len(stripped_old)
                    for idx in range(0, len(orig_lines) - n + 1):
                        window = [orig_lines[idx + j].rstrip("\r\n").rstrip() for j in range(n)]
                        if window == stripped_old:
                            matches.append((idx, idx + n))
                    if len(matches) == 1 and not replace_all:
                        start_i, end_i = matches[0]
                        had_trailing_nl = orig_lines[end_i - 1].endswith(("\n", "\r"))
                        replacement = new_text + ("\n" if had_trailing_nl and not new_text.endswith("\n") else "")
                        updated = "".join(orig_lines[:start_i]) + replacement + "".join(orig_lines[end_i:])
                        record = self._write_resolved(path, relative, updated)
                        return {**record, "replacements": 1}
                total_lines = len(orig_lines)
                raise StorageError(
                    f"在 {relative}（共 {total_lines} 行）中未找到匹配的 old_text，请先用 read_file 确认精确内容"
                )
            if count > 1 and not replace_all:
                raise StorageError(
                    f"在 {relative} 中找到 {count} 处匹配；请提供更多上下文使其唯一，或设置 replace_all=true"
                )
            updated = original.replace(old_text, new_text) if replace_all else original.replace(old_text, new_text, 1)
            replacements = count if replace_all else 1
            record = self._write_resolved(path, relative, updated)
        return {**record, "replacements": replacements}

    def multi_edit_text_scoped(
        self,
        relative_path: str,
        edits: list[dict[str, Any]],
        write_scope: tuple[str, ...],
    ) -> dict[str, Any]:
        """Atomically apply multiple sequential replacements to a single file."""
        if not isinstance(edits, list) or not edits:
            raise StorageError("edits 不能为空列表")
        path, relative = self._resolve(relative_path)
        self._check_write_scope(relative, write_scope)
        with self._lock:
            if not path.is_file():
                raise StorageError(f"文件不存在: {relative}")
            current = path.read_text(encoding="utf-8", errors="replace")
            total_replacements = 0
            for idx, item in enumerate(edits, start=1):
                if not isinstance(item, dict):
                    raise StorageError(f"edits[{idx}] 必须是对象")
                old_text = item.get("old_text")
                new_text = item.get("new_text")
                replace_all = bool(item.get("replace_all", False))
                if not isinstance(old_text, str) or not old_text:
                    raise StorageError(f"edits[{idx}].old_text 不能为空")
                if not isinstance(new_text, str):
                    raise StorageError(f"edits[{idx}].new_text 必须是字符串")
                _reject_omitted_placeholder(new_text, "文件")
                count = current.count(old_text)
                if count == 0:
                    orig_lines = current.splitlines(keepends=True)
                    old_lines = old_text.splitlines()
                    matched_fallback = False
                    if old_lines and not replace_all:
                        stripped_old = [line.rstrip() for line in old_lines]
                        matches: list[tuple[int, int]] = []
                        n = len(stripped_old)
                        for line_idx in range(0, len(orig_lines) - n + 1):
                            window = [orig_lines[line_idx + j].rstrip("\r\n").rstrip() for j in range(n)]
                            if window == stripped_old:
                                matches.append((line_idx, line_idx + n))
                        if len(matches) == 1:
                            start_i, end_i = matches[0]
                            had_nl = orig_lines[end_i - 1].endswith(("\n", "\r"))
                            rep = new_text + ("\n" if had_nl and not new_text.endswith("\n") else "")
                            current = "".join(orig_lines[:start_i]) + rep + "".join(orig_lines[end_i:])
                            total_replacements += 1
                            matched_fallback = True
                    if not matched_fallback:
                        raise StorageError(f"edits[{idx}] 在 {relative} 中未找到匹配的 old_text")
                elif count > 1 and not replace_all:
                    raise StorageError(f"edits[{idx}] 在 {relative} 中匹配到 {count} 处，请提供更多上下文或设 replace_all=true")
                else:
                    current = current.replace(old_text, new_text) if replace_all else current.replace(old_text, new_text, 1)
                    total_replacements += count if replace_all else 1
            record = self._write_resolved(path, relative, current)
        return {**record, "edits_applied": len(edits), "replacements": total_replacements}

    def delete_file_scoped(self, relative_path: str, write_scope: tuple[str, ...]) -> dict[str, Any]:
        path, relative = self._resolve(relative_path)
        self._check_write_scope(relative, write_scope)
        with self._lock:
            if not path.is_file():
                raise StorageError(f"文件不存在: {relative}")
            path.unlink()
        return {"path": relative, "deleted": True}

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
        # Stack items: (dir_path, rel_prefix_posix, depth)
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

"""Sandboxed Workspace boundary, scoped writes, and atomic edits."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .artifacts import StorageError, _reject_omitted_placeholder
from .gitignore import _MAX_FILE_BYTES
from .workspace_search import WorkspaceSearchMixin


class Workspace(WorkspaceSearchMixin):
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

"""Artifact storage and the workspace boundary used by file tools."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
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

# Only these subtrees/files may be written by each engineering role. Read tools
# are intentionally broader: every role may inspect the shared workspace.
WRITE_POLICIES: dict[str, tuple[str, ...]] = {
    "frontend": ("app/static/",),
    "backend": ("app/", "requirements.txt"),
    "qa": ("tests/",),
    "devops": (
        "Dockerfile",
        "docker-compose.yml",
        ".dockerignore",
        ".github/",
        "deploy/",
        "README.md",
        "scripts/",
    ),
}

_BACKEND_DENIED_PREFIXES = ("app/static/",)
_MAX_FILE_BYTES = 1_500_000
_IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".git", "data"}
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

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, relative_path: str) -> tuple[Path, str]:
        if not isinstance(relative_path, str) or not relative_path.strip():
            raise StorageError("路径不能为空")
        raw = relative_path.strip().replace("\\", "/")
        if raw.startswith("/") or (len(raw) > 1 and raw[1] == ":") or Path(raw).is_absolute():
            raise StorageError("只允许使用工作区内的相对路径")
        candidate = (self.root / raw).resolve()
        if candidate == self.root or not candidate.is_relative_to(self.root):
            raise StorageError("路径越出工作区边界")
        return candidate, candidate.relative_to(self.root).as_posix()

    @staticmethod
    def _check_policy(stage_id: str, relative: str) -> None:
        prefixes = WRITE_POLICIES.get(stage_id)
        if not prefixes:
            raise StorageError(f"阶段 {stage_id} 没有直接写工作区文件的权限")
        allowed = any(relative == prefix or relative.startswith(prefix) for prefix in prefixes)
        if allowed and stage_id == "backend" and relative.startswith(_BACKEND_DENIED_PREFIXES):
            allowed = False
        if not allowed:
            raise StorageError(f"阶段 {stage_id} 无权写入 {relative}，允许范围: {', '.join(prefixes)}")

    def write_text(self, stage_id: str, relative_path: str, content: str) -> dict[str, Any]:
        if not isinstance(content, str):
            raise StorageError("文件内容必须是字符串")
        _reject_omitted_placeholder(content, "文件")
        path, relative = self._resolve(relative_path)
        self._check_policy(stage_id, relative)
        if relative.endswith("/"):
            raise StorageError("路径必须指向文件")
        data = content.encode("utf-8")
        if len(data) > _MAX_FILE_BYTES:
            raise StorageError(f"单个文件超过 {_MAX_FILE_BYTES // 1000} KB 上限")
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

    def list_files(self, limit: int = 250) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            relative_parts = path.relative_to(self.root).parts
            if any(part in _IGNORED_DIRS for part in relative_parts[:-1]):
                continue
            if path.name.endswith(".multij-agent.tmp"):
                continue
            items.append(
                {
                    "path": path.relative_to(self.root).as_posix(),
                    "size": path.stat().st_size,
                }
            )
            if len(items) >= limit:
                break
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

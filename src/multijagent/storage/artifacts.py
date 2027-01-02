"""Artifact storage and shared storage validation helpers."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from ..db import Database
from .gitignore import _MAX_FILE_BYTES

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

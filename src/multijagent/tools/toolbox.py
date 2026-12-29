"""Role-scoped tool schemas and execution for delivery agents.

Agents never receive a general-purpose shell. Every side effect goes through a
small, testable tool with an explicit schema and a stage permission boundary.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from ..config import Settings
from ..db import Database
from ..models import AgentResult, FinishStageArgs
from ..pipeline import STAGE_IDS, STAGE_INDEX, STAGES_BY_ID, stage_spec
from ..storage import ArtifactStore, StorageError, Workspace
from .deployment import DeploymentManager
from .testing import TestRunner

_EmitFn = Callable[[str, str, dict[str, Any]], None]


def _tool(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
                "additionalProperties": False,
            },
        },
    }


TOOL_SPECS: dict[str, dict[str, Any]] = {
    "read_artifact": _tool(
        "read_artifact",
        "读取本阶段或更早阶段已经写入的文档产物。省略 stage_id 时会从当前阶段向前查找同名产物。",
        {
            "name": {"type": "string", "description": "产物文件名，例如 requirements.json"},
            "stage_id": {"type": "string", "enum": list(STAGE_IDS), "description": "可选：指定产物所属阶段"},
        },
        ["name"],
    ),
    "write_artifact": _tool(
        "write_artifact",
        "写入一个可审计的文档/数据产物（如 .md、.json、.html）。它会立即落盘并在界面产物列表中可见，写入即覆盖本阶段本次尝试中的同名产物。",
        {
            "name": {"type": "string", "description": "产物文件名；只能包含字母、数字、点、下划线和连字符"},
            "content": {"type": "string", "description": "完整的 UTF-8 文本内容"},
            "title": {"type": "string", "description": "可选：在界面中显示的中文标题"},
        },
        ["name", "content"],
    ),
    "read_file": _tool(
        "read_file",
        "读取工作区中的文本文件（最多返回约 30000 字符，并提示是否截断）。路径必须是工作区内的相对路径。",
        {"path": {"type": "string", "description": "相对工作区根目录的路径，例如 app/main.py"}},
        ["path"],
    ),
    "write_file": _tool(
        "write_file",
        "在工作区中写入或覆盖一个完整文件。只能写入当前角色被授权的目录；不要写部分补丁，必须给出完整文件内容。",
        {
            "path": {"type": "string", "description": "相对工作区根目录的路径"},
            "content": {"type": "string", "description": "完整的 UTF-8 文件内容"},
        },
        ["path", "content"],
    ),
    "list_files": _tool("list_files", "列出工作区当前已有的文件及其字节数。", {}, []),
    "run_tests": _tool(
        "run_tests",
        "在真实子进程中执行工作区 tests/ 下的 pytest 测试套件，自动生成 test-results.json、test-report.md 与 test-output.txt。没有参数；只能由 QA 阶段调用。",
        {},
        [],
    ),
    "deploy_local": _tool(
        "deploy_local",
        "按平台交付契约启动本地 uvicorn 实例（app.main:app），轮询 /api/health，执行首页与 OpenAPI 冒烟检查，并写入 deployment.json。成功后进程会保持运行。只能由 DevOps 阶段调用。",
        {"port": {"type": "integer", "minimum": 1, "maximum": 65535, "description": "可选：首选端口；被占用时平台会选择邻近的空闲端口"}},
        [],
    ),
    "finish_stage": _tool(
        "finish_stage",
        "结束当前阶段并提交结构化交接。只有在交付物已经通过工具写入后才调用。若发现应由上游修复的缺陷，用 status=blocked 并在 defects 中指明责任阶段；不要编造成功。",
        {
            "status": {"type": "string", "enum": ["completed", "blocked"]},
            "summary": {"type": "string", "description": "本阶段完成了什么、关键决策与证据（不超过 2000 字符）"},
            "handoff": {"type": "string", "description": "给下游阶段的关键提醒与下一步建议（不超过 3000 字符）"},
            "defects": {
                "type": "array",
                "description": "需要退回上游修复的缺陷；QA 路由失败时尤其重要",
                "items": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "enum": list(STAGE_IDS), "description": "负责修复的阶段 id"},
                        "description": {"type": "string", "description": "问题描述与期望行为"},
                        "evidence": {"type": "string", "description": "测试名、报错、文件位置等证据"},
                    },
                    "required": ["target", "description"],
                    "additionalProperties": False,
                },
            },
        },
        ["status", "summary"],
    ),
}

_SUMMARY_KEYS = ("ok", "status", "url", "port", "pid", "total", "passed", "failed", "errors", "skipped", "path", "name", "error")


def _compact_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key, value in args.items():
        if key in {"content"} and isinstance(value, str):
            compact[key] = f"<{len(value)} chars>"
        elif isinstance(value, str):
            compact[key] = value if len(value) <= 160 else value[:157] + "..."
        elif isinstance(value, list):
            compact[key] = f"<{len(value)} items>"
        else:
            compact[key] = value
    return compact


def _require_str(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise ValueError(f"参数 {key} 必须是字符串")
    return value


def _content_arg(args: dict[str, Any]) -> str:
    if "content" not in args and args.get("content_omitted"):
        raise ValueError(
            "参数 content 已因上下文压缩从历史中省略，不能直接复用该参数；"
            "请先用 read_file 读取当前文件，或提供完整的真实内容再写入。"
        )
    return _require_str(args, "content")


def _optional_str(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"参数 {key} 必须是字符串")
    return value


class ToolBox:
    """One toolbox instance per stage attempt; all calls are audited as events."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        artifacts: ArtifactStore,
        workspace: Workspace,
        test_runner: TestRunner,
        deployment_manager: DeploymentManager,
        run_id: str,
        stage_id: str,
        version: int,
        emit: _EmitFn | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.artifacts = artifacts
        self.workspace = workspace
        self.test_runner = test_runner
        self.deployment_manager = deployment_manager
        self.run_id = run_id
        self.stage_id = stage_id
        self.version = version
        self.agent_slug = f"{stage_id}-agent"
        self._emit = emit
        self.spec = stage_spec(stage_id)

    # --------------------------------------------------------------- schemas
    def schemas(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(TOOL_SPECS[name]) for name in self.spec.tools]

    def allowed(self, name: str) -> bool:
        return name in self.spec.tools

    def add_usage(self, usage: dict[str, Any] | None) -> None:
        """Accumulate provider token usage on the run when the provider reports it."""
        if not usage:
            return
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        self.db.add_tokens(self.run_id, prompt_tokens, completion_tokens)

    def note(self, event_type: str, message: str, data: dict[str, Any] | None = None) -> None:
        """Emit a non-tool agent event (for example context compaction)."""
        if self._emit is not None:
            self._emit(event_type, message, data or {})

    def token_budget_exceeded(self) -> bool:
        limit = int(self.settings.max_total_tokens or 0)
        if limit <= 0:
            return False
        return self.db.get_token_totals(self.run_id)["total_tokens"] >= limit

    # ---------------------------------------------------------------- calling
    def call(self, name: str, args: Any) -> tuple[dict[str, Any], AgentResult | None]:
        if not self.allowed(name):
            content = {"ok": False, "error": f"当前阶段无权调用工具 {name}；允许的工具: {', '.join(self.spec.tools)}"}
            self._event(name, {}, content, ok=False)
            return content, None
        if name not in TOOL_SPECS:
            content = {"ok": False, "error": f"未知工具: {name}"}
            self._event(name, {}, content, ok=False)
            return content, None
        if not isinstance(args, dict):
            content = {"ok": False, "error": "工具参数必须是 JSON 对象"}
            self._event(name, {}, content, ok=False)
            return content, None
        finish: AgentResult | None = None
        try:
            content, finish = self._dispatch(name, args)
            ok = bool(content.get("ok", True)) if isinstance(content, dict) else True
            self._event(name, args, content, ok=ok)
            return content, finish
        except (StorageError, ValueError, TypeError, ValidationError, KeyError) as exc:
            message = str(exc) if not isinstance(exc, ValidationError) else f"参数校验失败: {exc.errors()}"
            content = {"ok": False, "error": message[:1200]}
            self._event(name, args, content, ok=False)
            return content, None
        except Exception as exc:  # keep the agent loop alive and surface the failure to the model
            content = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:1200]}
            self._event(name, args, content, ok=False)
            return content, None

    def audit_rejected(self, name: str, error: str) -> dict[str, Any]:
        """Record a tool call that could not be parsed before dispatch."""
        content = {"ok": False, "error": error}
        self._event(name, {}, content, ok=False)
        return content

    def _emit_event(self, name: str, args: Any, content: Any, *, ok: bool) -> None:
        if self._emit is None:
            return
        data = {"tool": name, "ok": ok, "args": _compact_args(name, args if isinstance(args, dict) else {})}
        if isinstance(content, dict):
            summary = {key: content[key] for key in _SUMMARY_KEYS if key in content}
            if summary:
                data["result"] = summary
        self._emit("tool_call", f"{self.spec.agent_name} 调用 {name}", data)

    # Backwards-friendly private alias used by call().
    def _event(self, name: str, args: Any, content: Any, *, ok: bool) -> None:
        self._emit_event(name, args, content, ok=ok)

    def _dispatch(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], AgentResult | None]:
        if name == "read_artifact":
            return self._read_artifact(args), None
        if name == "write_artifact":
            return self._write_artifact(args), None
        if name == "read_file":
            return self._read_file(args), None
        if name == "write_file":
            return self._write_file(args), None
        if name == "list_files":
            files = self.workspace.list_files(limit=300)
            return {"ok": True, "count": len(files), "files": files}, None
        if name == "run_tests":
            if self.spec.id != "qa":
                return {"ok": False, "error": "run_tests 只能由 QA 阶段调用"}, None
            result = self.test_runner.run(
                run_id=self.run_id,
                stage_id=self.stage_id,
                version=self.version,
                workspace=self.workspace.root,
            )
            return result, None
        if name == "deploy_local":
            return self._deploy_local(args), None
        if name == "finish_stage":
            return self._finish_stage(args)
        raise ValueError(f"未知工具: {name}")

    # ----------------------------------------------------------- tool handlers
    def _read_artifact(self, args: dict[str, Any]) -> dict[str, Any]:
        name = _require_str(args, "name").strip()
        if not name:
            raise ValueError("产物名称不能为空")
        stage_id = _optional_str(args, "stage_id")
        candidates: list[str]
        if stage_id:
            if stage_id not in STAGES_BY_ID:
                raise ValueError(f"未知阶段: {stage_id}")
            candidates = [stage_id]
        else:
            current = STAGE_INDEX[self.stage_id]
            candidates = [STAGES_BY_ID[item].id for item in reversed(STAGE_IDS[: current + 1])]
        for candidate in candidates:
            text = self.artifacts.read_latest(self.run_id, candidate, name)
            if text is not None:
                limit = 40_000
                return {
                    "ok": True,
                    "name": name,
                    "stage_id": candidate,
                    "content": text[:limit],
                    "size": len(text.encode("utf-8")),
                    "truncated": len(text) > limit,
                }
        raise ValueError(f"找不到产物 {name}；可用产物请查阅上游交接上下文或先调用 list_files 查看工作区文件")

    def _write_artifact(self, args: dict[str, Any]) -> dict[str, Any]:
        name = _require_str(args, "name").strip()
        content = _content_arg(args)
        title = _optional_str(args, "title")
        record = self.artifacts.write_text(
            run_id=self.run_id,
            stage_id=self.stage_id,
            version=self.version,
            name=name,
            content=content,
            title=title,
        )
        return {
            "ok": True,
            "artifact": record,
            "message": f"已写入产物 {name}（{record['size']} 字节）",
        }

    def _read_file(self, args: dict[str, Any]) -> dict[str, Any]:
        path = _require_str(args, "path")
        result = self.workspace.read_text(path, max_chars=30_000)
        return {"ok": True, **result}

    def _write_file(self, args: dict[str, Any]) -> dict[str, Any]:
        path = _require_str(args, "path")
        content = _content_arg(args)
        record = self.workspace.write_text(self.stage_id, path, content)
        return {"ok": True, **record, "message": f"已写入 {record['path']}（{record['lines']} 行）"}

    def _deploy_local(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.spec.id != "devops":
            return {"ok": False, "error": "deploy_local 只能由 DevOps 阶段调用"}
        port = args.get("port")
        if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
            raise ValueError("port 必须是整数")
        workspace_root = self.workspace.root
        record = self.deployment_manager.deploy(
            run_id=self.run_id,
            workspace=workspace_root,
            stage_id=self.stage_id,
            version=self.version,
            requested_port=port,
        )
        content: dict[str, Any] = {
            "ok": record["status"] == "healthy",
            "status": record["status"],
            "url": record["url"],
            "port": record["port"],
            "pid": record["pid"],
            "checks": record.get("checks", []),
            "artifact": "deployment.json",
        }
        if record.get("error"):
            content["error"] = record["error"]
        if record.get("log_tail") and record["status"] != "healthy":
            content["log_tail"] = record["log_tail"][-1400:]
        return content

    def _finish_stage(self, args: dict[str, Any]) -> tuple[dict[str, Any], AgentResult]:
        parsed = FinishStageArgs.model_validate(args)
        current_index = STAGE_INDEX[self.stage_id]
        for defect in parsed.defects:
            if defect.target not in STAGE_INDEX:
                raise ValueError(f"defect.target 不是合法阶段: {defect.target}")
            if STAGE_INDEX[defect.target] > current_index:
                raise ValueError(
                    f"defect.target 不能指向下游阶段（{defect.target}）；当前阶段是 {self.stage_id}"
                )
        result = AgentResult(
            status=parsed.status,
            summary=parsed.summary.strip() or f"{self.spec.name}阶段结束",
            handoff=parsed.handoff.strip(),
            defects=parsed.defects,
        )
        content = {
            "ok": True,
            "status": result.status,
            "summary": result.summary,
            "defect_count": len(result.defects),
            "message": "阶段交接已记录",
        }
        return content, result

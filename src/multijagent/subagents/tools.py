"""Tool schemas and scoped executor for Main Agent and SubAgents."""

from __future__ import annotations

import copy
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..checkpoints import ApprovalManager, CheckpointManager, detect_high_risk
from ..config import Settings
from ..mcp_client import MCPClientManager
from ..models import (
    DefineSubAgentArgs,
    FinishTaskArgs,
    ReplyToParentArgs,
    SendSubAgentMessageArgs,
    SpawnSubAgentArgs,
)
from ..sandbox import build_sanitized_env, wrap_sandbox_command
from ..skills import discover_skills, load_skill_content
from ..storage import ArtifactStore, StorageError, Workspace
from ..tools.deployment import DeploymentManager
from ..tools.git_ops import git_status_and_diff
from ..tools.testing import TestRunner
from ..tools.web_tools import fetch_url, web_search
from .harness import AgentHarness
from .profiles import SUBAGENT_ORCHESTRATION_TOOLS

EmitFn = Callable[[str, str, dict[str, Any]], None]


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


_SHELL_DESC = (
    "在指定目录（默认工作区根目录）执行命令。当前系统为 Windows (cmd.exe)，请使用 Windows 兼容命令"
    "（如 dir、python、pytest），避免使用 Unix 专有命令（如 ls、head、grep、2>/dev/null、;）。"
    if os.name == "nt"
    else "在指定目录（默认工作区根目录）执行 POSIX shell 命令。"
)

SUBAGENT_TOOL_SPECS: dict[str, dict[str, Any]] = {
    "read_file": _tool(
        "read_file",
        "读取工作区中的文本文件。支持可选 start_line/end_line 按行号范围读取（返回带行号内容）。",
        {
            "path": {"type": "string", "description": "相对工作区根目录的路径（工作区内绝对路径也可；full_access 下支持本地任意路径）"},
            "start_line": {"type": "integer", "minimum": 1, "description": "可选：起始行号（从 1 开始）"},
            "end_line": {"type": "integer", "minimum": 1, "description": "可选：结束行号（含）"},
        },
        ["path"],
    ),
    "write_file": _tool(
        "write_file",
        "在工作区创建或覆盖完整文件（需在当前代理 write_scope 授权范围内）。",
        {
            "path": {"type": "string", "description": "相对工作区根目录的路径（工作区内绝对路径也可；full_access 下支持本地任意路径）"},
            "content": {"type": "string", "description": "完整的 UTF-8 文件内容"},
        },
        ["path", "content"],
    ),
    "edit_file": _tool(
        "edit_file",
        "对工作区已有文件执行精确查找替换（需在当前代理 write_scope 授权范围内）。old_text 必须精确匹配原文。",
        {
            "path": {"type": "string", "description": "相对工作区根目录的路径（工作区内绝对路径也可；full_access 下支持本地任意路径）"},
            "old_text": {"type": "string", "description": "要替换的原始文本片段（需唯一，或配合 replace_all=true）"},
            "new_text": {"type": "string", "description": "替换后的新文本"},
            "replace_all": {"type": "boolean", "description": "是否替换所有匹配项，默认 false"},
        },
        ["path", "old_text", "new_text"],
    ),
    "delete_file": _tool(
        "delete_file",
        "删除工作区中的指定文件（需在当前代理 write_scope 授权范围内）。",
        {"path": {"type": "string", "description": "相对工作区根目录的路径（工作区内绝对路径也可；full_access 下支持本地任意路径）"}},
        ["path"],
    ),
    "list_files": _tool(
        "list_files",
        "列出工作区（或指定子目录）中的文件及其字节数。默认仅展开 2 层目录，深层目录请传 path 或调大 max_depth。",
        {
            "path": {"type": "string", "description": "可选：相对工作区的目录路径（full_access 下可传绝对路径）"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "最多返回条数，默认 300"},
            "max_depth": {"type": "integer", "minimum": 1, "maximum": 10, "description": "可选：最大递归深度，默认 2（传 1 仅列当前目录顶层）"},
        },
        [],
    ),
    "grep_search": _tool(
        "grep_search",
        "在工作区文本文件中按正则表达式搜索匹配行，返回文件路径、行号与行内容。",
        {
            "pattern": {"type": "string", "description": "正则表达式或关键词"},
            "path_prefix": {"type": "string", "description": "可选：限制搜索的目录路径或前缀（full_access 下可传绝对路径）"},
            "glob": {"type": "string", "description": "可选：文件名 glob 过滤，如 *.py"},
            "case_sensitive": {"type": "boolean", "description": "是否区分大小写，默认 false"},
            "max_matches": {"type": "integer", "minimum": 1, "maximum": 200, "description": "最多返回条数，默认 50"},
        },
        ["pattern"],
    ),
    "glob_files": _tool(
        "glob_files",
        "按 glob 模式匹配工作区中的文件路径（如 **/*.py 或 tests/*.py）。",
        {
            "pattern": {"type": "string", "description": "glob 匹配模式"},
            "path": {"type": "string", "description": "可选：限定搜索的目录路径（full_access 下可传绝对路径）"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "最多返回数量"},
        },
        ["pattern"],
    ),
    "read_artifact": _tool(
        "read_artifact",
        "读取当前运行已写入的文档产物（例如 architecture.md、review-report.md）。",
        {
            "name": {"type": "string", "description": "产物文件名"},
            "stage_id": {"type": "string", "description": "可选：指定写入该产物的代理 ID"},
        },
        ["name"],
    ),
    "list_skills": _tool(
        "list_skills",
        "列出可用的本机与工作区 Skills 摘要（仅名称、来源、简介与参考文件列表，不加载正文）。",
        {
            "query": {"type": "string", "description": "可选：按名称或描述关键词过滤"},
        },
        [],
    ),
    "load_skill": _tool(
        "load_skill",
        "按需加载指定 Skill 的完整 SKILL.md 使用指南（或加载该 Skill 目录下的特定 references/scripts 文件）。",
        {
            "name": {"type": "string", "description": "Skill 名称，例如 ego-browser"},
            "reference": {"type": "string", "description": "可选：Skill 目录下的相对参考文件路径，如 references/mcp.md"},
            "max_chars": {"type": "integer", "minimum": 500, "maximum": 50000, "description": "最多返回字符数，默认 24000"},
        },
        ["name"],
    ),
    "write_artifact": _tool(
        "write_artifact",
        "写入可审计的文档或报告产物（如 .md、.json、.html），在控制台与导出包中持久化可见。",
        {
            "name": {"type": "string", "description": "产物文件名（不含目录）"},
            "content": {"type": "string", "description": "完整的 UTF-8 内容"},
            "title": {"type": "string", "description": "可选：产物标题"},
        },
        ["name", "content"],
    ),
    "run_tests": _tool(
        "run_tests",
        "在工作区 tests/ 下运行 pytest 测试套件，自动生成 test-results.json 与 test-report.md。支持指定单个测试文件或用例（target）。",
        {"target": {"type": "string", "description": "可选：指定测试文件或用例，如 tests/test_user.py 或 tests/test_user.py::test_login"}},
        [],
    ),
    "deploy_local": _tool(
        "deploy_local",
        "启动工作区内的 app.main:app 本地 uvicorn 服务并执行健康检查。",
        {"port": {"type": "integer", "minimum": 1, "maximum": 65535, "description": "可选：首选端口"}},
        [],
    ),
    "run_command": _tool(
        "run_command",
        _SHELL_DESC,
        {
            "command": {"type": "string", "description": "要执行的命令"},
            "cwd": {"type": "string", "description": "可选：命令执行目录（默认工作区根目录；full_access 下支持本地绝对路径）"},
            "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 300, "description": "前台执行超时秒数，默认 30，最大 300"},
            "background": {"type": "boolean", "description": "是否后台异步运行长耗时命令（如安装依赖/启动服务），立即返回 task_id"},
        },
        ["command"],
    ),
    "command_status": _tool(
        "command_status",
        "查询后台异步命令的执行状态、退出码与最新输出日志。",
        {"task_id": {"type": "string", "description": "run_command(background=true) 返回的 task_id"}},
        ["task_id"],
    ),
    "stop_command": _tool(
        "stop_command",
        "终止正在后台运行的命令进程。",
        {"task_id": {"type": "string", "description": "要终止的后台命令 task_id"}},
        ["task_id"],
    ),
    "web_search": _tool(
        "web_search",
        "联网搜索公开网页与技术文档，返回标题、URL 与摘要。",
        {
            "query": {"type": "string", "description": "搜索关键词"},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 12, "description": "最多返回条数，默认 6"},
        },
        ["query"],
    ),
    "fetch_url": _tool(
        "fetch_url",
        "抓取指定公网 URL 的正文文本（自动剥离 HTML 标签并防内网 SSRF）。",
        {
            "url": {"type": "string", "description": "http:// 或 https:// 公网 URL"},
            "max_chars": {"type": "integer", "minimum": 500, "maximum": 30000, "description": "最多返回字符数，默认 16000"},
        },
        ["url"],
    ),
    "save_memory": _tool(
        "save_memory",
        "保存一条跨会话持久化记忆（架构偏好、项目约定、避坑经验），后续会话自动加载。",
        {
            "content": {"type": "string", "description": "简洁明确的记忆内容"},
            "scope": {"type": "string", "enum": ["workspace", "global"], "description": "workspace（当前工作区）或 global（全局），默认 workspace"},
            "category": {"type": "string", "description": "分类标签，如 preference / convention / pitfall"},
        },
        ["content"],
    ),
    "search_memory": _tool(
        "search_memory",
        "检索当前工作区与全局持久化记忆。",
        {
            "query": {"type": "string", "description": "可选：关键词过滤"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "最多返回条数"},
        },
        [],
    ),
    "delete_memory": _tool(
        "delete_memory",
        "删除指定的持久化记忆。",
        {"memory_id": {"type": "string", "description": "记忆 ID"}},
        ["memory_id"],
    ),
    "git_status": _tool(
        "git_status",
        "查看当前工作区的 Git 分支、HEAD 提交与未提交变更文件列表。",
        {},
        [],
    ),
    "git_diff": _tool(
        "git_diff",
        "查看当前工作区的 Git 未暂存代码差异（Unified Diff）。",
        {"max_chars": {"type": "integer", "minimum": 500, "maximum": 50000, "description": "最多返回字符数"}},
        [],
    ),
    "define_subagent": _tool(
        "define_subagent",
        "动态定义一个新的专精子代理类型，之后可通过 spawn_subagent 实例化调用。",
        {
            "name": {"type": "string", "description": "唯一类型名（小写字母开头，可含数字、下划线、连字符）"},
            "description": {"type": "string", "description": "该子代理的职责描述"},
            "system_prompt": {"type": "string", "description": "该子代理的系统提示词"},
            "tools": {"type": "array", "items": {"type": "string"}, "description": "可选：允许的工具名列表"},
            "write_scope": {"type": "array", "items": {"type": "string"}, "description": "可选：默认允许写入的目录/文件前缀"},
            "max_turns": {"type": "integer", "minimum": 2, "maximum": 40, "description": "可选：默认最大轮次"},
            "allow_nested_subagents": {"type": "boolean", "description": "是否允许继续创建下级子代理"},
        },
        ["name", "description", "system_prompt"],
    ),
    "spawn_subagent": _tool(
        "spawn_subagent",
        "创建一个子代理并向其下达任务。同一轮次可调用多次实现并行执行；也可设置 background=true 后用 wait_subagents 等待。",
        {
            "agent_type": {"type": "string", "description": "子代理类型（如 explorer/architect/coder/reviewer/devops/general 或自定义类型）"},
            "role": {"type": "string", "description": "本次子代理的具体角色名称，如 '后端 API 工程师'"},
            "task": {"type": "string", "description": "详细、自包含的任务目标、验收标准与约束"},
            "context_files": {"type": "array", "items": {"type": "string"}, "description": "可选：建议子代理优先读取的工作区文件或产物名"},
            "write_scope": {"type": "array", "items": {"type": "string"}, "description": "可选：覆盖默认写权限边界（如 ['app/'] 或 [] 表示只读）"},
            "background": {"type": "boolean", "description": "是否后台异步运行；默认 false（若同轮多个 spawn_subagent 会自动并行）"},
            "use_worktree": {"type": "boolean", "description": "是否在独立 Git Worktree 隔离副本中运行并在完成后自动合并回主工作区（仅 Git 仓库生效）"},
            "max_turns": {"type": "integer", "minimum": 2, "maximum": 40, "description": "可选：覆盖最大轮次"},
            "model": {"type": "string", "description": "可选：指定模型名称"},
        },
        ["agent_type", "role", "task"],
    ),
    "send_subagent_message": _tool(
        "send_subagent_message",
        "向已有子代理继续发送后续消息或返工要求，复用该子代理的上下文并获得最新回复。",
        {
            "subagent_id": {"type": "string", "description": "目标子代理 ID"},
            "message": {"type": "string", "description": "补充指令、追问或修复要求"},
            "background": {"type": "boolean", "description": "是否后台异步执行，默认 false"},
        },
        ["subagent_id", "message"],
    ),
    "wait_subagents": _tool(
        "wait_subagents",
        "等待一个或多个后台运行的子代理完成并返回它们的回复结果。",
        {
            "subagent_ids": {"type": "array", "items": {"type": "string"}, "description": "要等待的子代理 ID 列表；省略则等待全部未完成的后台子代理"},
            "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 600, "description": "可选：等待超时秒数"},
        },
        [],
    ),
    "list_subagents": _tool(
        "list_subagents",
        "列出当前运行中已创建的子代理及其状态、角色、变更文件与摘要。",
        {},
        [],
    ),
    "get_subagent_result": _tool(
        "get_subagent_result",
        "读取指定子代理的完整状态与回复内容。",
        {"subagent_id": {"type": "string", "description": "子代理 ID"}},
        ["subagent_id"],
    ),
    "cancel_subagent": _tool(
        "cancel_subagent",
        "取消指定子代理的运行。",
        {"subagent_id": {"type": "string", "description": "子代理 ID"}},
        ["subagent_id"],
    ),
    "finish_task": _tool(
        "finish_task",
        "主 Agent 完成全部目标后调用，向用户提交结构化的最终答复与交付物清单。",
        {
            "summary": {"type": "string", "description": "一句话总结任务完成情况"},
            "final_response": {"type": "string", "description": "给用户的完整最终回复（Markdown），汇总各子代理成果、文件变更与验证结果"},
            "deliverables": {"type": "array", "items": {"type": "string"}, "description": "交付的文件路径或产物名称列表"},
        },
        ["summary", "final_response"],
    ),
    "reply_to_parent": _tool(
        "reply_to_parent",
        "子代理完成任务或遇到阻塞时调用，向主 Agent（或父代理）返回结构化回复。",
        {
            "status": {"type": "string", "enum": ["completed", "blocked", "failed"]},
            "summary": {"type": "string", "description": "简明结论摘要"},
            "reply": {"type": "string", "description": "给父代理的详细回复：完成细节、关键决策、发现的问题与验证证据"},
            "files_changed": {"type": "array", "items": {"type": "string"}, "description": "实际修改/新增的工作区文件路径列表"},
            "artifacts": {"type": "array", "items": {"type": "string"}, "description": "写入的产物名称列表"},
        },
        ["status", "summary", "reply"],
    ),
}

_SUMMARY_KEYS = (
    "ok",
    "status",
    "subagent_id",
    "path",
    "cwd",
    "name",
    "count",
    "replacements",
    "exit_code",
    "total",
    "passed",
    "failed",
    "error",
)


def _compact_args(args: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key, value in args.items():
        if key in {"content", "old_text", "new_text", "final_response", "reply"} and isinstance(value, str):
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
            "参数 content 已因上下文压缩从历史中省略，不能直接复用该参数；请先用 read_file 读取当前文件，或提供完整内容。"
        )
    return _require_str(args, "content")


def _optional_str(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"参数 {key} 必须是字符串")
    return value


class AgentToolExecutor:
    """Scoped tool runtime for either the Main Agent or a SubAgent."""

    def __init__(
        self,
        *,
        settings: Settings,
        run_id: str,
        agent_id: str,
        agent_label: str,
        allowed_tools: tuple[str, ...],
        write_scope: tuple[str, ...],
        artifacts: ArtifactStore,
        workspace: Workspace,
        test_runner: TestRunner,
        deployment_manager: DeploymentManager,
        runtime: Any,
        depth: int,
        permission_mode: str = "workspace_write",
        emit: EmitFn | None = None,
        checkpoints: CheckpointManager | None = None,
        approvals: ApprovalManager | None = None,
        live_sink: Callable[[dict[str, Any]], None] | None = None,
        mcp_manager: MCPClientManager | None = None,
    ) -> None:
        self.settings = settings
        self.run_id = run_id
        self.agent_id = agent_id
        self.agent_label = agent_label
        self.permission_mode = permission_mode if permission_mode in {"read_only", "workspace_write", "full_access"} else "workspace_write"
        self.write_scope = () if self.permission_mode == "read_only" else write_scope
        self.artifacts = artifacts
        self.workspace = workspace
        self.test_runner = test_runner
        self.deployment_manager = deployment_manager
        self.runtime = runtime
        self.depth = depth
        self._emit = emit
        self.checkpoints = checkpoints
        self.approvals = approvals
        self.live_sink = live_sink
        self.mcp_manager = mcp_manager
        self.files_changed: list[str] = []
        self.artifacts_written: list[str] = []
        self._test_version = 0

        read_only_blocked = {"write_file", "edit_file", "delete_file", "run_command", "command_status", "stop_command", "deploy_local"}
        filtered: list[str] = []
        for name in allowed_tools:
            if self.permission_mode == "read_only" and name in read_only_blocked:
                continue
            if name == "run_command" and not settings.allow_shell and self.permission_mode != "full_access":
                continue
            if name in SUBAGENT_ORCHESTRATION_TOOLS and depth >= settings.max_subagent_depth:
                continue
            if name in SUBAGENT_TOOL_SPECS and name not in filtered:
                filtered.append(name)
        self.allowed_tools: tuple[str, ...] = tuple(filtered)

    def schemas(self) -> list[dict[str, Any]]:
        base = [copy.deepcopy(SUBAGENT_TOOL_SPECS[name]) for name in self.allowed_tools]
        if self.mcp_manager is not None:
            base.extend(self.mcp_manager.tool_specs())
        return base

    def allowed(self, name: str) -> bool:
        if name in self.allowed_tools:
            return True
        return bool(self.mcp_manager is not None and self.mcp_manager.has_tool(name))

    def audit_rejected(self, name: str, error: str) -> dict[str, Any]:
        content = {"ok": False, "error": error}
        self._emit_tool(name, {}, content, ok=False)
        return content

    def call(self, name: str, args: Any) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if not self.allowed(name):
            content = {"ok": False, "error": f"当前代理无权调用工具 {name}；允许的工具: {', '.join(self.allowed_tools)}"}
            self._emit_tool(name, {}, content, ok=False)
            return content, None
        if not isinstance(args, dict):
            content = {"ok": False, "error": "工具参数必须是 JSON 对象"}
            self._emit_tool(name, {}, content, ok=False)
            return content, None
        decision = AgentHarness.evaluate_tool_call(
            name,
            args,
            workspace_root=self.workspace.root,
            permission_mode=self.permission_mode,
        )
        if decision.action == "block":
            content = {
                "ok": False,
                "harness_blocked": True,
                "rule_id": decision.rule_id,
                "error": f"[Agent Harness 安全拦截 {decision.rule_id}] {decision.reason}",
            }
            self._emit_tool(name, args, content, ok=False)
            return content, None
        if self.approvals is not None:
            risk = detect_high_risk(name, args, self.workspace)
            if risk is not None:
                category, reason, preview = risk
                approved = self.approvals.request_approval(
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool=name,
                    category=category,
                    reason=reason,
                    preview=preview,
                )
                if not approved:
                    content = {"ok": False, "error": f"高危操作未获人工审批或已拒绝：{reason}"}
                    self._emit_tool(name, args, content, ok=False)
                    return content, None
        try:
            content, terminal = self._dispatch(name, args)
            if isinstance(content, dict):
                content = AgentHarness.sanitize_untrusted_output(name, content)
            ok = bool(content.get("ok", True)) if isinstance(content, dict) else True
            self._emit_tool(name, args, content, ok=ok)
            return content, terminal
        except (StorageError, ValueError, TypeError, ValidationError, KeyError) as exc:
            message = str(exc) if not isinstance(exc, ValidationError) else f"参数校验失败: {exc.errors()}"
            content = {"ok": False, "error": message[:1200]}
            self._emit_tool(name, args, content, ok=False)
            return content, None
        except Exception as exc:  # noqa: BLE001
            content = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:1200]}
            self._emit_tool(name, args, content, ok=False)
            return content, None

    def _emit_tool(self, name: str, args: dict[str, Any], content: dict[str, Any], *, ok: bool) -> None:
        if self._emit is None:
            return
        data: dict[str, Any] = {"tool": name, "ok": ok, "args": _compact_args(args)}
        summary = {k: content[k] for k in _SUMMARY_KEYS if k in content}
        if summary:
            data["result"] = summary
        self._emit("tool_call", f"{self.agent_label} 调用 {name}", data)

    def _record_file_change(self, path: str) -> None:
        if path not in self.files_changed:
            self.files_changed.append(path)

    def _record_artifact(self, name: str) -> None:
        if name not in self.artifacts_written:
            self.artifacts_written.append(name)

    def _read_before_snapshot(self, path: str) -> tuple[bool, str | None, Any]:
        try:
            target_abs, _ = self.workspace._resolve(path)
        except StorageError:
            return False, None, None
        if target_abs.is_file():
            try:
                return True, target_abs.read_text(encoding="utf-8", errors="replace"), target_abs
            except OSError:
                return True, "", target_abs
        return False, None, target_abs

    def _dispatch(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if name == "read_file":
            path = _require_str(args, "path")
            start_line = args.get("start_line")
            end_line = args.get("end_line")
            res = self.workspace.read_text_lines(path, start_line=start_line, end_line=end_line, max_chars=30_000)
            return {"ok": True, **res}, None

        if name == "write_file":
            path = _require_str(args, "path")
            content = _content_arg(args)
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.write_text_scoped(path, content, self.write_scope)
            self._record_file_change(res["path"])
            if self.checkpoints is not None and target_abs is not None:
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=content,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="write_file",
                )
            return {"ok": True, **res, "message": f"已写入 {res['path']}（{res['lines']} 行）"}, None

        if name == "edit_file":
            path = _require_str(args, "path")
            old_text = _require_str(args, "old_text")
            new_text = _require_str(args, "new_text")
            replace_all = bool(args.get("replace_all", False))
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.edit_text_scoped(path, old_text, new_text, self.write_scope, replace_all=replace_all)
            self._record_file_change(res["path"])
            if self.checkpoints is not None and target_abs is not None:
                after_text = target_abs.read_text(encoding="utf-8", errors="replace") if target_abs.is_file() else ""
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=after_text,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="edit_file",
                )
            return {"ok": True, **res, "message": f"已更新 {res['path']}（替换 {res['replacements']} 处）"}, None

        if name == "delete_file":
            path = _require_str(args, "path")
            before_exists, before_text, target_abs = self._read_before_snapshot(path)
            res = self.workspace.delete_file_scoped(path, self.write_scope)
            self._record_file_change(res["path"])
            if self.checkpoints is not None and target_abs is not None:
                self.checkpoints.record(
                    abs_path=target_abs,
                    display_path=res["path"],
                    existed_before=before_exists,
                    before_text=before_text,
                    after_text=None,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                    tool="delete_file",
                )
            return {"ok": True, **res}, None

        if name == "list_files":
            dir_path = str(args.get("path") or "")
            limit = min(500, max(1, int(args.get("limit") or 300)))
            raw_depth = args.get("max_depth")
            max_depth = min(10, max(1, int(raw_depth))) if raw_depth is not None else 2
            files = self.workspace.list_files(limit=limit, path=dir_path, max_depth=max_depth)
            return {
                "ok": True,
                "count": len(files),
                "max_depth": max_depth,
                "truncated": len(files) >= limit,
                "files": files,
            }, None

        if name == "grep_search":
            pattern = _require_str(args, "pattern")
            res = self.workspace.grep_search(
                pattern,
                path_prefix=str(args.get("path_prefix") or ""),
                glob=str(args.get("glob") or ""),
                case_sensitive=bool(args.get("case_sensitive", False)),
                max_matches=int(args.get("max_matches") or 50),
            )
            return {"ok": True, **res}, None

        if name == "glob_files":
            pattern = _require_str(args, "path_pattern" if False else "pattern")
            dir_path = str(args.get("path") or "")
            files = self.workspace.glob_files(pattern, path=dir_path, limit=int(args.get("limit") or 200))
            return {"ok": True, "count": len(files), "files": files}, None

        if name == "read_artifact":
            art_name = _require_str(args, "name").strip()
            stage_id = _optional_str(args, "stage_id")
            text = self.runtime.read_artifact_text(art_name, preferred_stage_id=stage_id or self.agent_id)
            if text is None:
                raise ValueError(f"找不到产物 {art_name}")
            limit = 40_000
            return {
                "ok": True,
                "name": art_name,
                "content": text[:limit],
                "size": len(text.encode("utf-8")),
                "truncated": len(text) > limit,
            }, None

        if name == "list_skills":
            skills = getattr(self.runtime, "skills", None)
            if skills is None:
                skills = discover_skills(self.workspace.root)
            query = str(args.get("query") or "").strip().lower()
            items = [
                s.to_summary()
                for s in skills
                if not query or query in s.name.lower() or query in s.description.lower()
            ]
            return {"ok": True, "count": len(items), "skills": items}, None

        if name == "load_skill":
            skills = getattr(self.runtime, "skills", None)
            if skills is None:
                skills = discover_skills(self.workspace.root)
            skill_name = _require_str(args, "name")
            reference = str(args.get("reference") or "")
            max_chars = int(args.get("max_chars") or 24_000)
            return load_skill_content(skills, skill_name, reference=reference, max_chars=max_chars), None

        if name == "write_artifact":
            art_name = _require_str(args, "name").strip()
            content = _content_arg(args)
            title = _optional_str(args, "title")
            record = self.artifacts.write_text(
                run_id=self.run_id,
                stage_id=self.agent_id,
                version=1,
                name=art_name,
                content=content,
                title=title,
            )
            self._record_artifact(art_name)
            return {"ok": True, "artifact": record, "message": f"已写入产物 {art_name}"}, None

        if name == "run_tests":
            tests_dir = self.workspace.root / "tests"
            if not tests_dir.is_dir():
                return {
                    "ok": False,
                    "error": "工作区尚无 tests/ 目录；请先在 tests/ 下编写测试文件后再调用 run_tests。",
                }, None
            self._test_version += 1
            res = self.test_runner.run(
                run_id=self.run_id,
                stage_id=self.agent_id,
                version=self._test_version,
                workspace=self.workspace.root,
                target=str(args.get("target") or "").strip(),
            )
            return res, None

        if name == "deploy_local":
            port = args.get("port")
            if port is not None and (isinstance(port, bool) or not isinstance(port, int)):
                raise ValueError("port 必须是整数")
            record = self.deployment_manager.deploy(
                run_id=self.run_id,
                workspace=self.workspace.root,
                stage_id=self.agent_id,
                version=1,
                requested_port=port,
            )
            return {
                "ok": record["status"] == "healthy",
                "status": record["status"],
                "url": record["url"],
                "port": record["port"],
                "pid": record["pid"],
                "checks": record.get("checks", []),
                "error": record.get("error"),
            }, None

        if name == "run_command":
            if self.permission_mode == "read_only":
                return {"ok": False, "error": "当前为仅可查看模式，禁止执行 Shell 命令"}, None
            if self.permission_mode != "full_access" and not self.settings.allow_shell:
                return {"ok": False, "error": "Shell 命令执行未启用（需设置 MULTIJ_ALLOW_SHELL=1 或切换为完全权限）"}, None
            command = _require_str(args, "command").strip()
            if not command:
                raise ValueError("command 不能为空")
            cwd_arg = _optional_str(args, "cwd")
            cwd_path, cwd_rel = self.workspace._resolve_dir(cwd_arg)
            env = build_sanitized_env()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")
            src_dir = self.workspace.root / "src"
            if src_dir.is_dir():
                env["PYTHONPATH"] = str(src_dir) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

            if bool(args.get("background", False)):
                started = self.runtime.start_bg_command(
                    command=command,
                    cwd=cwd_path,
                    env=env,
                    agent_id=self.agent_id,
                    agent_label=self.agent_label,
                )
                return started, None

            timeout = min(300, max(1, int(args.get("timeout_seconds") or 30)))
            wrapped_cmd, use_shell = wrap_sandbox_command(
                command,
                cwd_path,
                sandbox_mode=getattr(self.settings, "sandbox_mode", "process"),
                docker_image=getattr(self.settings, "docker_image", "python:3.11-slim"),
            )
            proc = subprocess.Popen(
                wrapped_cmd,
                cwd=cwd_path,
                shell=use_shell,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            out_chunks: list[str] = []
            err_chunks: list[str] = []

            def _pump(pipe: Any, sink: list[str], stream_name: str) -> None:
                try:
                    for line in iter(pipe.readline, ""):
                        sink.append(line)
                        if self.live_sink is not None:
                            self.live_sink(
                                {
                                    "type": "shell_delta",
                                    "agent_id": self.agent_id,
                                    "agent_label": self.agent_label,
                                    "command": command[:120],
                                    "stream": stream_name,
                                    "text": line[:1000],
                                }
                            )
                finally:
                    try:
                        pipe.close()
                    except OSError:
                        pass

            t_out = threading.Thread(target=_pump, args=(proc.stdout, out_chunks, "stdout"), daemon=True)
            t_err = threading.Thread(target=_pump, args=(proc.stderr, err_chunks, "stderr"), daemon=True)
            t_out.start()
            t_err.start()
            timed_out = False
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)

            stdout_tail = "".join(out_chunks)[-16_000:]
            stderr_tail = "".join(err_chunks)[-16_000:]
            if timed_out:
                return {
                    "ok": False,
                    "exit_code": -1,
                    "cwd": str(cwd_path) if cwd_rel == "." else cwd_rel,
                    "stdout": stdout_tail,
                    "stderr": stderr_tail,
                    "error": f"命令执行超过 {timeout} 秒已超时终止（长耗时任务请使用 background=true）",
                }, None

            rc = int(proc.returncode or 0)
            result: dict[str, Any] = {
                "ok": rc == 0,
                "exit_code": rc,
                "cwd": str(cwd_path) if cwd_rel == "." else cwd_rel,
                "stdout": stdout_tail,
                "stderr": stderr_tail,
            }
            if rc != 0:
                err_msg = (stderr_tail or stdout_tail).strip()
                result["error"] = err_msg[-300:] if err_msg else f"命令退出码 {rc}"
            return result, None

        if name == "command_status":
            task_id = _require_str(args, "task_id")
            return self.runtime.get_bg_command(task_id), None

        if name == "stop_command":
            task_id = _require_str(args, "task_id")
            return self.runtime.stop_bg_command(task_id), None

        if name == "web_search":
            query = _require_str(args, "query")
            max_results = int(args.get("max_results") or 6)
            return web_search(query, max_results=max_results), None

        if name == "fetch_url":
            url = _require_str(args, "url")
            max_chars = int(args.get("max_chars") or 16_000)
            allowed = getattr(self.settings, "allowed_domains", ())
            return fetch_url(url, max_chars=max_chars, allowed_domains=allowed), None

        if name == "save_memory":
            content = _require_str(args, "content")
            scope_arg = str(args.get("scope") or "workspace").strip().lower()
            scope = "global" if scope_arg == "global" else str(self.workspace.root)
            cat = str(args.get("category") or "general")
            rec = self.runtime.db.save_memory(scope=scope, content=content, category=cat)
            return {"ok": True, "memory": rec}, None

        if name == "search_memory":
            query = str(args.get("query") or "")
            limit = int(args.get("limit") or 30)
            items = self.runtime.db.list_memories(scope=str(self.workspace.root), query=query, limit=limit)
            return {"ok": True, "count": len(items), "memories": items}, None

        if name == "delete_memory":
            mem_id = _require_str(args, "memory_id")
            deleted = self.runtime.db.delete_memory(mem_id)
            return {"ok": deleted, "memory_id": mem_id}, None

        if name == "git_status":
            info = git_status_and_diff(self.workspace.root, max_diff_chars=2000)
            info.pop("diff", None)
            return {"ok": True, **info}, None

        if name == "git_diff":
            max_chars = int(args.get("max_chars") or 30_000)
            info = git_status_and_diff(self.workspace.root, max_diff_chars=max_chars)
            return {"ok": True, **info}, None

        if self.mcp_manager is not None and self.mcp_manager.has_tool(name):
            return self.mcp_manager.call_tool(name, args), None

        if name == "define_subagent":
            parsed = DefineSubAgentArgs.model_validate(args)
            profile = self.runtime.define_subagent(parsed)
            return {"ok": True, "profile": profile.to_public_dict()}, None

        if name == "spawn_subagent":
            parsed = SpawnSubAgentArgs.model_validate(args)
            reply = self.runtime.spawn(
                parsed,
                parent_id=self.agent_id,
                parent_label=self.agent_label,
                depth=self.depth + 1,
            )
            return reply, None

        if name == "send_subagent_message":
            parsed = SendSubAgentMessageArgs.model_validate(args)
            reply = self.runtime.send_message(parsed, sender_id=self.agent_id, sender_label=self.agent_label)
            return reply, None

        if name == "wait_subagents":
            subagent_ids = args.get("subagent_ids")
            timeout = args.get("timeout_seconds")
            return self.runtime.wait(subagent_ids=subagent_ids, timeout_seconds=timeout), None

        if name == "list_subagents":
            items = self.runtime.list_subagents()
            return {"ok": True, "count": len(items), "subagents": items}, None

        if name == "get_subagent_result":
            subagent_id = _require_str(args, "subagent_id")
            item = self.runtime.get_subagent(subagent_id)
            if item is None:
                raise ValueError(f"找不到子代理: {subagent_id}")
            return {"ok": True, "subagent": item}, None

        if name == "cancel_subagent":
            subagent_id = _require_str(args, "subagent_id")
            return self.runtime.cancel_subagent(subagent_id), None

        if name == "finish_task":
            parsed = FinishTaskArgs.model_validate(args)
            terminal = {
                "kind": "finish_task",
                "summary": parsed.summary.strip(),
                "final_response": parsed.final_response.strip(),
                "deliverables": list(parsed.deliverables),
            }
            return {"ok": True, "message": "任务已完成并提交最终回复"}, terminal

        if name == "reply_to_parent":
            parsed = ReplyToParentArgs.model_validate(args)
            merged_files = list(dict.fromkeys([*self.files_changed, *parsed.files_changed]))
            merged_artifacts = list(dict.fromkeys([*self.artifacts_written, *parsed.artifacts]))
            terminal = {
                "kind": "reply_to_parent",
                "status": parsed.status,
                "summary": parsed.summary.strip(),
                "reply": parsed.reply.strip(),
                "files_changed": merged_files,
                "artifacts": merged_artifacts,
            }
            return {"ok": True, "message": "已向父代理提交回复"}, terminal

        raise ValueError(f"未知工具: {name}")

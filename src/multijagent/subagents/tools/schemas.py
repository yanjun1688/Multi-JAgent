"""Tool JSON schemas for Main Agent and SubAgents."""

from __future__ import annotations

import os
from typing import Any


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
    "multi_edit_file": _tool(
        "multi_edit_file",
        "对同一个文件原子性地批量执行多处查找替换（任一失败全不落盘，大幅节省编码轮次）。",
        {
            "path": {"type": "string", "description": "目标文件路径"},
            "edits": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                        "replace_all": {"type": "boolean"},
                    },
                    "required": ["old_text", "new_text"],
                },
                "description": "按顺序应用的替换列表",
            },
        },
        ["path", "edits"],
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
    "read_spilled_output": _tool(
        "read_spilled_output",
        "按 offset/limit 分段读取被 SpillStore 溢出落盘的超大工具输出全文。",
        {
            "spill_id": {"type": "string", "description": "工具截断提示中给出的 spill_id"},
            "offset": {"type": "integer", "minimum": 0, "description": "起始字符偏移，默认 0"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 32000, "description": "读取字符数，默认 8000，最大 32000"},
        },
        ["spill_id"],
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
        "检索当前工作区与全局持久化记忆：空白分词 AND 匹配（中英文均可，每个词都需命中正文或分类）。"
        "只返回列表与摘要；需要某条正文全文时，请用返回结果里的 id 调用 read_memory(id)。",
        {
            "query": {"type": "string", "description": "可选：关键词（空白分词 AND 匹配，中英文均可）"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "最多返回条数"},
        },
        [],
    ),
    "read_memory": _tool(
        "read_memory",
        "按 id 读取单条持久记忆全文；读取会累计使用次数（use_count/last_used_at）并记录 memory_used 事件；"
        "先用 build 的记忆索引或 search_memory 找到 id。",
        {
            "id": {"type": "string", "description": "记忆 ID（来自系统提示词里的记忆索引或 search_memory 结果）"},
            "max_chars": {"type": "integer", "minimum": 1, "maximum": 4000, "description": "可选：正文最多返回字符数，默认 2000，上限 4000"},
        },
        ["id"],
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
        "创建一个子代理并向其下达任务。同一轮次可调用多次实现并行执行；设置 background=true 时，子代理完成后会自动通过 <task-notification> 事件推送结果（可直接结束本轮工具调用让出执行权等待唤醒，或用 wait_subagents 显式同步）。",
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
        "向已有子代理继续发送后续消息、返工要求，或原地恢复 failed / interrupted / 达到最大步数的子代理（复用其持久化上下文与已改文件，无需冷启动）。",
        {
            "subagent_id": {"type": "string", "description": "目标子代理 ID"},
            "message": {"type": "string", "description": "补充指令、追问或修复要求"},
            "background": {"type": "boolean", "description": "是否后台异步执行，默认 false"},
            "extra_turns": {"type": "integer", "minimum": 1, "maximum": 40, "description": "可选：恢复或续跑时授予的额外最大步数"},
        },
        ["subagent_id", "message"],
    ),
    "wait_subagents": _tool(
        "wait_subagents",
        "显式同步屏障：等待一个或多个后台运行的子代理完成并返回它们的回复结果（若不调用，系统也会在子代理完成时自动推送 <task-notification>）。",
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
    "create_tasks": _tool(
        "create_tasks",
        "把多步交付拆成结构化待办写入任务账本（run_tasks）。开工先把待办建好；finish_task 前每个任务必须是 done（附 evidence）或带 blocked_reason 的 blocked。",
        {
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "任务标题"},
                        "acceptance_criteria": {"type": "string", "description": "可验证的验收标准"},
                    },
                    "required": ["title"],
                },
                "description": "要创建的任务列表",
            }
        },
        ["tasks"],
    ),
    "update_task": _tool(
        "update_task",
        "更新任务账本里某个任务的状态与证据：done 需附 evidence（测试输出/文件路径），blocked 必颻 blocked_reason。",
        {
            "task_id": {"type": "string", "description": "任务 ID（task-xxxxxxxx）"},
            "status": {"type": "string", "enum": ["pending", "in_progress", "done", "blocked"], "description": "新状态"},
            "evidence": {"type": "string", "description": "完成证据：真实测试输出、变更文件、命令结果"},
            "blocked_reason": {"type": "string", "description": "阻塞原因（status=blocked 时必填）"},
        },
        ["task_id"],
    ),
    "list_tasks": _tool(
        "list_tasks",
        "列出本 run 的结构化任务账本（状态、验收标准、证据）。",
        {},
        [],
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
    "submit_plan": _tool(
        "submit_plan",
        "Plan 模式下只读调研完成后调用，向用户提交结构化执行计划并暂停等待批准。",
        {
            "title": {"type": "string", "description": "计划标题"},
            "summary": {"type": "string", "description": "方案概述与目标边界"},
            "steps": {"type": "array", "items": {"type": "string"}, "description": "有序执行步骤列表"},
            "files_to_touch": {"type": "array", "items": {"type": "string"}, "description": "预计修改或新增的文件路径"},
            "risks": {"type": "array", "items": {"type": "string"}, "description": "潜在风险与验证方式"},
        },
        ["title", "summary", "steps"],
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
    "rule_id",
    "approval_comment",
)



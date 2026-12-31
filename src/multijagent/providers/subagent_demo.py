"""Deterministic offline SubAgent demo provider for arbitrary user goals."""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from .base import LLMProvider, LLMResponse, ToolCall


def _extract_goal_title(messages: list[dict[str, Any]]) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            text = str(msg.get("content") or "")
            m = re.search(r"【用户任务标题】([^\n]+)", text)
            if m:
                return m.group(1).strip()
            m2 = re.search(r'"title"\s*:\s*"([^"]+)"', text)
            if m2:
                return m2.group(1).strip()
    return "自定义任务"


def _find_subagent_id(messages: list[dict[str, Any]], agent_type: str) -> str | None:
    for msg in reversed(messages):
        if msg.get("role") == "tool" and msg.get("name") == "spawn_subagent":
            try:
                payload = json.loads(str(msg.get("content") or "{}"))
            except ValueError:
                continue
            if payload.get("agent_type") == agent_type and payload.get("subagent_id"):
                return str(payload["subagent_id"])
    return None


class SubAgentDemoProvider(LLMProvider):
    """Simulates a realistic Main Agent + parallel SubAgents + follow-up loop offline."""

    name = "demo"
    model = "scripted-subagent-v1"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._local = threading.local()
        self._turns: dict[str, int] = {}
        self._types: dict[str, str] = {}
        self._roles: dict[str, str] = {}

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        self._local.agent_id = agent_id
        with self._lock:
            self._types[agent_id] = agent_type
            self._roles[agent_id] = role
            self._turns.setdefault(agent_id, 0)

    def _next_turn(self) -> tuple[str, str, int]:
        agent_id = getattr(self._local, "agent_id", "main-agent")
        with self._lock:
            turn = self._turns.get(agent_id, 0)
            self._turns[agent_id] = turn + 1
            agent_type = self._types.get(agent_id, "main")
        return agent_id, agent_type, turn

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        agent_id, agent_type, turn = self._next_turn()
        prompt_tokens = 240 + turn * 40
        cached_tokens = 0 if turn == 0 else int(prompt_tokens * min(0.95, 0.72 + turn * 0.08))
        usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": 120,
            "total_tokens": prompt_tokens + 120,
            "cached_tokens": cached_tokens,
            "cache_miss_tokens": max(0, prompt_tokens - cached_tokens),
        }
        if agent_type == "main":
            return self._main_turn(messages, turn, usage)
        if agent_type == "architect":
            return self._architect_turn(agent_id, messages, turn, usage)
        if agent_type == "coder":
            return self._coder_turn(agent_id, messages, turn, usage)
        if agent_type == "reviewer":
            return self._reviewer_turn(agent_id, messages, turn, usage)
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"call_{agent_id}_{turn}",
                    name="reply_to_parent",
                    arguments={
                        "status": "completed",
                        "summary": f"{agent_type} 子代理已完成任务",
                        "reply": "已完成分配的子任务并确认结果可用。",
                        "files_changed": [],
                        "artifacts": [],
                    },
                )
            ],
            usage=usage,
            finish_reason="tool_calls",
        )

    def _main_turn(self, messages: list[dict[str, Any]], turn: int, usage: dict[str, int]) -> LLMResponse:
        title = _extract_goal_title(messages)
        followup_msg = ""
        for msg in reversed(messages):
            if msg.get("role") == "user" and "用户后续追问" in str(msg.get("content") or ""):
                followup_msg = str(msg.get("content") or "")
                break
        if followup_msg:
            if turn == 0:
                coder_id = _find_subagent_id(messages, "coder") or "sa-02-coder"
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="call_main_followup_2",
                            name="send_subagent_message",
                            arguments={
                                "subagent_id": coder_id,
                                "message": f"请响应用户的后续追问：{followup_msg[:300]}",
                            },
                        )
                    ],
                    usage=usage,
                    finish_reason="tool_calls",
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="call_main_finish_followup",
                        name="finish_task",
                        arguments={
                            "summary": f"已响应追问并更新「{title}」",
                            "final_response": f"## 后续追问处理完成：{title}\n\n已将你的追加要求转交开发子代理更新并确认落盘。",
                            "deliverables": ["app/solution.py"],
                        },
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        if turn == 0:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="call_main_arch",
                        name="spawn_subagent",
                        arguments={
                            "agent_type": "architect",
                            "role": "方案架构师",
                            "task": f"围绕任务「{title}」设计模块结构、核心接口契约与验收标准，并写入 architecture.md 产物。",
                        },
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        if turn == 1:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="call_main_coder",
                        name="spawn_subagent",
                        arguments={
                            "agent_type": "coder",
                            "role": "核心实现工程师",
                            "task": f"根据 architecture.md 为「{title}」编写 app/solution.py 与 README.md。",
                            "context_files": ["architecture.md"],
                            "write_scope": ["app/", "README.md"],
                        },
                    ),
                    ToolCall(
                        id="call_main_reviewer",
                        name="spawn_subagent",
                        arguments={
                            "agent_type": "reviewer",
                            "role": "质量评审工程师",
                            "task": f"为「{title}」编写 tests/test_solution.py 与 review-report.md，并提出改进建议。",
                            "context_files": ["architecture.md"],
                            "write_scope": ["tests/"],
                        },
                    ),
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        if turn == 2:
            coder_id = _find_subagent_id(messages, "coder") or "sa-02-coder"
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="call_main_followup",
                        name="send_subagent_message",
                        arguments={
                            "subagent_id": coder_id,
                            "message": "请采纳评审工程师建议，在 app/solution.py 中补充输入校验与状态摘要方法。",
                        },
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        final_md = (
            f"## 任务完成汇总：{title}\n\n"
            "主 Agent 已协调 3 个专业子代理完成全流程协作：\n"
            "1. **方案架构师（architect）**：产出了 `architecture.md`，明确了模块边界与验证标准。\n"
            "2. **核心实现工程师（coder）**：实现了 `app/solution.py` 与 `README.md`，并在收到主 Agent 追问后使用 `edit_file` 补充了输入校验。\n"
            "3. **质量评审工程师（reviewer）**：与开发工程师并行工作，产出了 `tests/test_solution.py` 与 `review-report.md`。\n\n"
            "### 交付产物\n"
            "- `architecture.md`\n"
            "- `review-report.md`\n"
            "- `app/solution.py`\n"
            "- `tests/test_solution.py`\n"
            "- `README.md`\n"
        )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="call_main_finish",
                    name="finish_task",
                    arguments={
                        "summary": f"已完成「{title}」：架构设计、并行开发与评审、返工完善均已收敛。",
                        "final_response": final_md,
                        "deliverables": [
                            "architecture.md",
                            "review-report.md",
                            "app/solution.py",
                            "tests/test_solution.py",
                            "README.md",
                        ],
                    },
                )
            ],
            usage=usage,
            finish_reason="tool_calls",
        )

    def _architect_turn(
        self, agent_id: str, messages: list[dict[str, Any]], turn: int, usage: dict[str, int]
    ) -> LLMResponse:
        if turn == 0:
            doc = (
                "# 架构设计方案\n\n"
                "## 1. 模块划分\n"
                "- `app/solution.py`: 核心业务服务与输入校验。\n"
                "- `tests/test_solution.py`: 自动化单元测试。\n\n"
                "## 2. 验收标准\n"
                "- 支持任务注册、状态查询与空输入防御。\n"
            )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id=f"call_{agent_id}_art",
                        name="write_artifact",
                        arguments={"name": "architecture.md", "title": "架构设计方案", "content": doc},
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"call_{agent_id}_reply",
                    name="reply_to_parent",
                    arguments={
                        "status": "completed",
                        "summary": "已完成架构设计并写入 architecture.md",
                        "reply": "已输出模块划分与验收标准到 `architecture.md`，建议并行派发 coder 与 reviewer。",
                        "artifacts": ["architecture.md"],
                    },
                )
            ],
            usage=usage,
            finish_reason="tool_calls",
        )

    def _coder_turn(
        self, agent_id: str, messages: list[dict[str, Any]], turn: int, usage: dict[str, int]
    ) -> LLMResponse:
        is_followup = any(
            msg.get("role") == "user" and "后续指令" in str(msg.get("content") or "")
            for msg in messages
        )
        if not is_followup and turn == 0:
            code = (
                '"""Core solution module generated by Coder SubAgent."""\n\n'
                "from __future__ import annotations\n\n\n"
                "class TaskManager:\n"
                "    def __init__(self) -> None:\n"
                "        self._items: list[dict[str, str]] = []\n\n"
                "    def add_task(self, title: str, priority: str = 'normal') -> dict[str, str]:\n"
                "        item = {'title': title, 'priority': priority}\n"
                "        self._items.append(item)\n"
                "        return item\n\n"
                "    def list_tasks(self) -> list[dict[str, str]]:\n"
                "        return list(self._items)\n"
            )
            readme = "# Solution Workspace\n\n由 Multi-JAgent SubAgent 协作交付。\n"
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id=f"call_{agent_id}_py",
                        name="write_file",
                        arguments={"path": "app/solution.py", "content": code},
                    ),
                    ToolCall(
                        id=f"call_{agent_id}_md",
                        name="write_file",
                        arguments={"path": "README.md", "content": readme},
                    ),
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        if not is_followup:
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id=f"call_{agent_id}_reply1",
                        name="reply_to_parent",
                        arguments={
                            "status": "completed",
                            "summary": "已实现 app/solution.py 与 README.md",
                            "reply": "已完成 `TaskManager` 基础实现并写入 `app/solution.py` 和 `README.md`。",
                            "files_changed": ["app/solution.py", "README.md"],
                        },
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        if turn == 0:
            latest_user = ""
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    latest_user = str(msg.get("content") or "")
                    break
            if "响应用户的后续追问" in latest_user:
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id=f"call_{agent_id}_edit_followup",
                            name="edit_file",
                            arguments={
                                "path": "app/solution.py",
                                "old_text": "    def list_tasks(self) -> list[dict[str, str]]:\n        return list(self._items)",
                                "new_text": (
                                    "    def list_tasks(self) -> list[dict[str, str]]:\n"
                                    "        return list(self._items)\n\n"
                                    "    def list_by_priority(self, priority: str) -> list[dict[str, str]]:\n"
                                    "        return [item for item in self._items if item.get('priority') == priority]"
                                ),
                            },
                        )
                    ],
                    usage=usage,
                    finish_reason="tool_calls",
                )
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id=f"call_{agent_id}_edit",
                        name="edit_file",
                        arguments={
                            "path": "app/solution.py",
                            "old_text": "    def add_task(self, title: str, priority: str = 'normal') -> dict[str, str]:\n        item = {'title': title, 'priority': priority}",
                            "new_text": (
                                "    def add_task(self, title: str, priority: str = 'normal') -> dict[str, str]:\n"
                                "        clean = title.strip()\n"
                                "        if not clean:\n"
                                "            raise ValueError('title cannot be empty')\n"
                                "        item = {'title': clean, 'priority': priority}"
                            ),
                        },
                    )
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"call_{agent_id}_reply2",
                    name="reply_to_parent",
                    arguments={
                        "status": "completed",
                        "summary": "已通过 edit_file 补充输入校验",
                        "reply": "已按评审建议更新 `app/solution.py`，对空标题抛出 `ValueError`。",
                        "files_changed": ["app/solution.py"],
                    },
                )
            ],
            usage=usage,
            finish_reason="tool_calls",
        )

    def _reviewer_turn(
        self, agent_id: str, messages: list[dict[str, Any]], turn: int, usage: dict[str, int]
    ) -> LLMResponse:
        if turn == 0:
            test_code = (
                "from app.solution import TaskManager\n\n\n"
                "def test_task_manager_basic() -> None:\n"
                "    mgr = TaskManager()\n"
                "    mgr.add_task('demo', priority='high')\n"
                "    assert len(mgr.list_tasks()) == 1\n"
            )
            report = "# 评审报告\n\n- 已补充基础测试 `tests/test_solution.py`。\n- 建议：`add_task` 应校验空标题。\n"
            return LLMResponse(
                tool_calls=[
                    ToolCall(
                        id=f"call_{agent_id}_test",
                        name="write_file",
                        arguments={"path": "tests/test_solution.py", "content": test_code},
                    ),
                    ToolCall(
                        id=f"call_{agent_id}_art",
                        name="write_artifact",
                        arguments={"name": "review-report.md", "title": "代码评审报告", "content": report},
                    ),
                ],
                usage=usage,
                finish_reason="tool_calls",
            )
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id=f"call_{agent_id}_reply",
                    name="reply_to_parent",
                    arguments={
                        "status": "completed",
                        "summary": "已产出测试与评审报告，建议补充输入校验",
                        "reply": "已编写 `tests/test_solution.py` 与 `review-report.md`，建议主 Agent 通知 coder 补充空标题校验。",
                        "files_changed": ["tests/test_solution.py"],
                        "artifacts": ["review-report.md"],
                    },
                )
            ],
            usage=usage,
            finish_reason="tool_calls",
        )

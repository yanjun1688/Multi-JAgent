"""Typed contracts shared by Main Agent, SubAgents, persistence, and the HTTP API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RunStatus = Literal["queued", "running", "awaiting_plan", "completed", "failed", "interrupted", "cancelled"]
SubAgentStatus = Literal["queued", "running", "waiting", "completed", "failed", "cancelled", "interrupted"]
PermissionMode = Literal["read_only", "workspace_write", "full_access"]
PaceMode = Literal["fast", "standard", "deep"]

PACE_PRESETS: dict[str, dict[str, Any]] = {
    "fast": {"label": "极速", "main_agent_max_turns": 16, "max_subagents_per_run": 0, "subagent_max_turns": 12},
    "standard": {"label": "标准", "main_agent_max_turns": 32, "max_subagents_per_run": 6, "subagent_max_turns": 24},
    "deep": {"label": "深度", "main_agent_max_turns": 50, "max_subagents_per_run": 12, "subagent_max_turns": 36},
}


class TaskBrief(BaseModel):
    """The task goal and optional context provided to start a SubAgent run."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=120, description="任务标题")
    description: str = Field(min_length=10, max_length=6000, description="任务目标、背景与核心要求")
    target_users: list[str] = Field(default_factory=list, max_length=12)
    constraints: list[str] = Field(default_factory=list, max_length=20)
    preset: str | None = Field(default=None, max_length=40)

    @field_validator("target_users", "constraints")
    @classmethod
    def _clean_list(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            text = item.strip()
            if not text:
                continue
            if len(text) > 300:
                raise ValueError("每一项不能超过 300 个字符")
            cleaned.append(text)
        return cleaned


class SubAgentReply(BaseModel):
    """Structured result returned by a SubAgent to its parent agent."""

    subagent_id: str
    role: str
    agent_type: str
    status: SubAgentStatus
    summary: str = ""
    reply: str = ""
    files_changed: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


class DefineSubAgentArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,31}$")
    description: str = Field(min_length=5, max_length=500)
    system_prompt: str = Field(min_length=10, max_length=8000)
    tools: list[str] | None = None
    write_scope: list[str] | None = None
    max_turns: int | None = Field(default=None, ge=2, le=40)
    allow_nested_subagents: bool = False


class SpawnSubAgentArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    agent_type: str = Field(min_length=1, max_length=64)
    role: str = Field(min_length=2, max_length=80)
    task: str = Field(min_length=5, max_length=12000)
    context_files: list[str] = Field(default_factory=list, max_length=20)
    write_scope: list[str] | None = None
    background: bool = False
    use_worktree: bool = False
    max_turns: int | None = Field(default=None, ge=2, le=40)
    model: str | None = None


class SendSubAgentMessageArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    subagent_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=8000)
    background: bool = False
    extra_turns: int | None = Field(default=None, ge=1, le=40)


class FinishTaskArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = Field(default="", max_length=2000)
    final_response: str = Field(default="", max_length=30000)
    deliverables: list[str] = Field(default_factory=list)


class ReplyToParentArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["completed", "blocked", "failed"] = "completed"
    summary: str = Field(default="", max_length=2000)
    reply: str = Field(default="", max_length=20000)
    files_changed: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)


class SubmitPlanArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=2, max_length=160)
    summary: str = Field(min_length=5, max_length=4000)
    steps: list[str] = Field(min_length=1, max_length=15)
    files_to_touch: list[str] = Field(default_factory=list, max_length=30)
    risks: list[str] = Field(default_factory=list, max_length=12)

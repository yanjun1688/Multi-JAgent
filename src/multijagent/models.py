"""Typed contracts shared by agents, the orchestrator and the HTTP API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

StageStatus = Literal["pending", "running", "completed", "failed", "blocked", "interrupted", "cancelled"]
RunStatus = Literal["queued", "running", "completed", "failed", "interrupted", "cancelled"]
AgentStatus = Literal["completed", "blocked"]
REWORKABLE_STAGES = ("requirements", "product", "ui_design", "frontend", "backend", "qa", "devops")


class TaskBrief(BaseModel):
    """The only input an operator must provide to start a delivery run."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=120, description="需求标题")
    description: str = Field(min_length=10, max_length=6000, description="业务背景、目标与核心场景")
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


class Defect(BaseModel):
    """A concrete problem that should be sent back to an owning stage."""

    model_config = ConfigDict(extra="ignore")

    target: str = Field(description="负责修复的阶段 id")
    description: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(default="", max_length=3000)


class AgentResult(BaseModel):
    """Structured hand-off written by the agent through ``finish_stage``."""

    status: AgentStatus = "completed"
    summary: str = Field(default="", max_length=2000)
    handoff: str = Field(default="", max_length=3000)
    defects: list[Defect] = Field(default_factory=list)


class GateCheck(BaseModel):
    name: str
    label: str
    passed: bool
    detail: str = ""


class GateResult(BaseModel):
    passed: bool
    checks: list[GateCheck] = Field(default_factory=list)
    defects: list[Defect] = Field(default_factory=list)


class ToolOutcome(BaseModel):
    """Result returned to the model after one tool call."""

    content: Any
    finish: AgentResult | None = None


class FinishStageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "blocked"] = "completed"
    summary: str = Field(default="", max_length=2000)
    handoff: str = Field(default="", max_length=3000)
    defects: list[Defect] = Field(default_factory=list)

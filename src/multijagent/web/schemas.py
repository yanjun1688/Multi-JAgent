"""Pydantic request schemas for the Multi-JAgent control plane API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..models import PaceMode, PermissionMode, TaskBrief


class CreateRunRequest(BaseModel):
    brief: TaskBrief | None = None
    goal: str | None = Field(default=None, max_length=6000)
    title: str | None = Field(default=None, max_length=120)
    workspace_path: str | None = Field(default=None, max_length=1000)
    permission_mode: PermissionMode = "workspace_write"
    pace_mode: PaceMode | None = None
    plan_mode: bool = False
    attachment_ids: list[str] = Field(default_factory=list, max_length=8)


class FollowUpRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    permission_mode: PermissionMode | None = None
    pace_mode: PaceMode | None = None
    plan_mode: bool | None = None
    attachment_ids: list[str] = Field(default_factory=list, max_length=8)


class SteerRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class PlanApproveRequest(BaseModel):
    note: str = Field(default="", max_length=4000)


class PlanReviseRequest(BaseModel):
    feedback: str = Field(min_length=1, max_length=4000)


class AttachmentUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1, max_length=12_000_000)
    mime_type: str = Field(default="", max_length=120)


class MemoryCreateRequest(BaseModel):
    scope: str = Field(default="global", max_length=1000)
    category: str = Field(default="general", max_length=40)
    content: str = Field(min_length=1, max_length=4000)


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "member", "viewer"] = "member"
    department: str = Field(default="研发部", max_length=64)


class EvalRunRequest(BaseModel):
    suite: str = Field(default="default", max_length=64)


class RuntimeSettingsUpdateRequest(BaseModel):
    planner_model: str | None = Field(default=None, max_length=120)
    fast_model: str | None = Field(default=None, max_length=120)
    max_cost_usd: float | None = Field(default=None, ge=0.0, le=10000.0)
    require_approval: bool | None = None
    allow_shell: bool | None = None
    sandbox_mode: Literal["process", "docker"] | None = None
    allowed_domains: str | list[str] | None = None


class PermissionUpdateRequest(BaseModel):
    permission_mode: PermissionMode


class WorkspaceUpdateRequest(BaseModel):
    workspace_path: str | None = Field(default=None, max_length=1000)


class RenameRunRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class AuthRequest(BaseModel):
    token: str = Field(min_length=1, max_length=1024)


class ResumeRequest(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["allow_once", "allow_session", "deny"]
    comment: str = Field(default="", max_length=500)


class ProjectRulesSaveRequest(BaseModel):
    workspace_path: str | None = Field(default=None, max_length=1000)
    filename: str = Field(default="AGENTS.md", max_length=120)
    content: str = Field(default="", max_length=100_000)


class MCPServerSaveRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scope: Literal["global", "project"] = "global"
    workspace_path: str | None = Field(default=None, max_length=1000)
    transport: Literal["http", "stdio"] = "http"
    url: str | None = Field(default=None, max_length=1000)
    auth_type: Literal["none", "bearer", "api_key", "custom"] = "none"
    auth_header_name: str | None = Field(default=None, max_length=120)
    auth_token: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    command: str | None = Field(default=None, max_length=500)
    args: str | list[str] | None = None
    env: dict[str, str] | None = None
    disabled: bool = False


class MCPServerTestRequest(BaseModel):
    name: str = Field(default="mcp-probe", max_length=80)
    scope: Literal["global", "project"] = "global"
    workspace_path: str | None = Field(default=None, max_length=1000)
    transport: Literal["http", "stdio"] = "http"
    url: str | None = Field(default=None, max_length=1000)
    auth_type: Literal["none", "bearer", "api_key", "custom"] = "none"
    auth_header_name: str | None = Field(default=None, max_length=120)
    auth_token: str | None = Field(default=None, max_length=2000)
    headers: dict[str, str] | None = None
    command: str | None = Field(default=None, max_length=500)
    args: str | list[str] | None = None
    env: dict[str, str] | None = None

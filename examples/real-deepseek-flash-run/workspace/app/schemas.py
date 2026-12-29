"""DeskFlow 请求体模型（Pydantic v2，extra=forbid）。

契约源：product/contracts.md §2（HTTP API 请求体）、§4（校验规则）。
约定：
- 所有字段默认空串，且 validate_default=True：即使请求体缺失字段（如 `{}`）或字段为空串，
  也会进入 field_validator 抛出中文消息，由 main.payload_error 转成 400 VALIDATION_ERROR + fields。
- 请求体缺失或不是 JSON 对象（None / 数组 / 字符串）时，由 _Payload 的 before 校验器
  退回空对象，使逐字段的中文提示生效，而不是返回 Pydantic 默认的英文模型级错误。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from .core import CATEGORIES, PRIORITIES


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)

    @model_validator(mode="before")
    @classmethod
    def _ensure_object(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return data
        return {}


class LoginPayload(_Payload):
    username: str = ""
    password: str = ""

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("请输入用户名")
        if len(text) > 32:
            raise ValueError("用户名不能超过 32 个字符")
        return text.lower()

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        text = value or ""
        if not text.strip():
            raise ValueError("请输入密码")
        if len(text) > 128:
            raise ValueError("密码不能超过 128 个字符")
        return text


class TicketCreatePayload(_Payload):
    title: str = ""
    description: str = ""
    category: str = ""
    priority: str = ""

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("标题不能为空")
        if len(text) > 120:
            raise ValueError("标题不能超过 120 个字符")
        return text

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        text = (value or "").strip()
        if len(text) < 10:
            raise ValueError("问题描述至少 10 个字符")
        if len(text) > 4000:
            raise ValueError("问题描述不能超过 4000 个字符")
        return text

    @field_validator("category")
    @classmethod
    def _category(cls, value: str) -> str:
        text = (value or "").strip()
        if text not in CATEGORIES:
            raise ValueError("请选择有效的工单分类")
        return text

    @field_validator("priority")
    @classmethod
    def _priority(cls, value: str) -> str:
        text = (value or "").strip().lower()
        if text not in PRIORITIES:
            raise ValueError("请选择有效的优先级")
        return text


class PriorityPayload(_Payload):
    priority: str = ""

    @field_validator("priority")
    @classmethod
    def _priority(cls, value: str) -> str:
        text = (value or "").strip().lower()
        if text not in PRIORITIES:
            raise ValueError("请选择有效的优先级")
        return text


class AssignPayload(_Payload):
    assignee_id: int | None = None

    @field_validator("assignee_id")
    @classmethod
    def _assignee_id(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if int(value) < 1:
            raise ValueError("指派的受理人不存在或不可受理工单")
        return int(value)


class ResolvePayload(_Payload):
    resolution_note: str = ""

    @field_validator("resolution_note")
    @classmethod
    def _note(cls, value: str) -> str:
        text = (value or "").strip()
        if len(text) < 5:
            raise ValueError("解决说明至少 5 个字符")
        if len(text) > 2000:
            raise ValueError("解决说明不能超过 2000 个字符")
        return text


class ReopenPayload(_Payload):
    reason: str = ""

    @field_validator("reason")
    @classmethod
    def _reason(cls, value: str) -> str:
        text = (value or "").strip()
        if len(text) < 5:
            raise ValueError("重开原因至少 5 个字符")
        if len(text) > 2000:
            raise ValueError("重开原因不能超过 2000 个字符")
        return text


class CommentPayload(_Payload):
    body: str = ""
    is_internal: bool = False

    @field_validator("body")
    @classmethod
    def _body(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("评论内容不能为空")
        if len(text) > 2000:
            raise ValueError("评论内容不能超过 2000 个字符")
        return text

"""Provider-neutral chat completion interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ProviderError(RuntimeError):
    """A model provider could not produce a usable response."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    parse_error: str | None = None


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    reasoning_content: str = ""
    finish_reason: str = ""


class LLMProvider(ABC):
    name: str = "base"
    model: str = "unknown"

    def begin_stage(self, stage_id: str) -> None:  # noqa: B027 - optional hook
        """Tell stateful providers (such as the demo replay) which stage is active."""

    @abstractmethod
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        """Return one assistant turn, optionally containing tool calls."""

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release provider resources."""

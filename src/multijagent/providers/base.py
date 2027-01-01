"""Provider-neutral chat completion interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class ProviderError(RuntimeError):
    """A model provider could not produce a usable response."""


class ContextWindowExceeded(ProviderError):
    """The provider rejected a request because the model context window was exceeded."""


class StreamCancelled(ProviderError):
    """Streaming completion was aborted due to run cancellation."""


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

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:  # noqa: B027 - optional hook
        """Tell stateful providers which Main Agent or SubAgent instance is active."""

    @abstractmethod
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        """Return one assistant turn, optionally containing tool calls."""

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> LLMResponse:
        """Stream one assistant turn via ``on_delta``; defaults to synchronous ``chat``."""
        response = self.chat(messages, tools)
        if on_delta is not None:
            if response.reasoning_content:
                on_delta({"kind": "reasoning", "text": response.reasoning_content})
            if response.content:
                on_delta({"kind": "content", "text": response.content})
        return response

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release provider resources."""

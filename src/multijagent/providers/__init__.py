"""Provider factory: offline scenario replay or a real tool-calling LLM."""

from __future__ import annotations

from ..config import Settings
from .base import LLMProvider, LLMResponse, ProviderError, ToolCall
from .openai_compat import OpenAICompatibleProvider


def provider_model_label(settings: Settings) -> str:
    return "scripted-deskflow-v1" if settings.provider == "demo" else settings.model


def create_provider(settings: Settings) -> LLMProvider:
    if settings.provider == "demo":
        from .demo import DemoProvider

        return DemoProvider()
    if settings.provider == "openai":
        return OpenAICompatibleProvider(
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=settings.model,
            temperature=settings.temperature,
            timeout=settings.request_timeout,
            max_tokens=settings.max_output_tokens,
        )
    raise ProviderError(f"不支持的 Provider: {settings.provider}")


__all__ = [
    "LLMProvider",
    "LLMResponse",
    "OpenAICompatibleProvider",
    "ProviderError",
    "ToolCall",
    "create_provider",
    "provider_model_label",
]

"""Provider factory: offline SubAgent replay or a real tool-calling LLM."""

from __future__ import annotations

from ..config import Settings
from .base import ContextWindowExceeded, LLMProvider, LLMResponse, ProviderError, ToolCall
from .openai_compat import OpenAICompatibleProvider

# USD per 1M tokens: (uncached_input, cached_input, output)
_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("deepseek-reasoner", (0.55, 0.14, 2.19)),
    ("deepseek-flash", (0.14, 0.014, 0.28)),
    ("deepseek", (0.27, 0.07, 1.10)),
    ("gpt-4o-mini", (0.15, 0.075, 0.60)),
    ("gpt-4o", (2.50, 1.25, 10.00)),
    ("gpt-5", (1.25, 0.125, 10.00)),
    ("claude", (3.00, 0.30, 15.00)),
    ("gemini-2.5-flash", (0.15, 0.0375, 0.60)),
    ("gemini", (1.25, 0.31, 5.00)),
)
_DEFAULT_PRICING = (0.27, 0.07, 1.10)
_USD_TO_CNY = 7.25


def estimate_call_cost(
    model: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
) -> dict[str, float]:
    """Return estimated USD/CNY cost and prompt-cache savings for one LLM call."""
    if not model or model == "scripted-subagent-v1":
        return {"cost_usd": 0.0, "cost_cny": 0.0, "cached_savings_usd": 0.0}
    lower = model.lower()
    in_price, cache_price, out_price = _DEFAULT_PRICING
    for prefix, prices in _PRICING_PER_1M:
        if prefix in lower:
            in_price, cache_price, out_price = prices
            break
    safe_prompt = max(0, int(prompt_tokens))
    safe_cached = max(0, min(safe_prompt, int(cached_tokens)))
    safe_miss = safe_prompt - safe_cached
    safe_out = max(0, int(completion_tokens))
    cost_usd = (safe_miss * in_price + safe_cached * cache_price + safe_out * out_price) / 1_000_000.0
    savings_usd = max(0.0, safe_cached * (in_price - cache_price) / 1_000_000.0)
    return {
        "cost_usd": round(cost_usd, 6),
        "cost_cny": round(cost_usd * _USD_TO_CNY, 6),
        "cached_savings_usd": round(savings_usd, 6),
    }


def provider_model_label(settings: Settings) -> str:
    return "scripted-subagent-v1" if settings.provider == "demo" else settings.model


def create_provider(settings: Settings, *, model_override: str | None = None) -> LLMProvider:
    if settings.provider == "demo":
        from .subagent_demo import SubAgentDemoProvider

        return SubAgentDemoProvider()
    if settings.provider == "openai":
        return OpenAICompatibleProvider(
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=(model_override or settings.model),
            temperature=settings.temperature,
            timeout=settings.request_timeout,
            max_tokens=settings.max_output_tokens,
        )
    raise ProviderError(f"不支持的 Provider: {settings.provider}")


def create_subagent_provider(settings: Settings, *, model_override: str | None = None) -> LLMProvider:
    return create_provider(settings, model_override=model_override)


__all__ = [
    "LLMProvider",
    "LLMResponse",
    "ContextWindowExceeded",
    "OpenAICompatibleProvider",
    "ProviderError",
    "ToolCall",
    "create_provider",
    "create_subagent_provider",
    "estimate_call_cost",
    "provider_model_label",
]

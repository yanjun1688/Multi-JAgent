"""Provider factory: offline SubAgent replay or a real tool-calling LLM."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from ..config import Settings
from .base import ContextWindowExceeded, LLMProvider, LLMResponse, ProviderError, ToolCall
from .fallback import FallbackProvider, build_fallback_provider, is_recoverable_error
from .openai_compat import OpenAICompatibleProvider

# CNY (元) per 1M tokens: (uncached_input, cached_input, output)
_PRICING_CNY_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("deepseek-reasoner", (4.0, 1.0, 16.0)),
    ("deepseek-flash", (1.0, 0.1, 2.0)),
    ("deepseek", (2.0, 0.5, 8.0)),
    ("gpt-4o-mini", (1.1, 0.55, 4.35)),
    ("gpt-4o", (18.0, 9.0, 72.5)),
    ("gpt-5", (9.0, 0.9, 72.5)),
    ("claude", (21.75, 2.175, 108.75)),
    ("gemini-2.5-flash", (1.1, 0.27, 4.35)),
    ("gemini", (9.0, 2.25, 36.25)),
)
_DEFAULT_PRICING_CNY = (2.0, 0.5, 8.0)
_USD_TO_CNY = 7.25


def _env_positive_float(name: str) -> float | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        val = float(raw)
        return val if val > 0 else None
    except ValueError:
        return None


def estimate_call_cost(
    model: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
) -> dict[str, float]:
    """Return estimated CNY (native) & USD cost and prompt-cache savings for one LLM call."""
    if not model or model == "scripted-subagent-v1":
        return {"cost_cny": 0.0, "cost_usd": 0.0, "cached_savings_cny": 0.0, "cached_savings_usd": 0.0}
    lower = model.lower()
    in_cny, cache_cny, out_cny = _DEFAULT_PRICING_CNY
    for prefix, prices in _PRICING_CNY_PER_1M:
        if prefix in lower:
            in_cny, cache_cny, out_cny = prices
            break
    env_in = _env_positive_float("LLM_PRICE_IN_CNY_PER_1M")
    env_cache = _env_positive_float("LLM_PRICE_CACHE_CNY_PER_1M")
    env_out = _env_positive_float("LLM_PRICE_OUT_CNY_PER_1M")
    if env_in is not None:
        in_cny = env_in
    if env_cache is not None:
        cache_cny = env_cache
    if env_out is not None:
        out_cny = env_out

    safe_prompt = max(0, int(prompt_tokens))
    safe_cached = max(0, min(safe_prompt, int(cached_tokens)))
    safe_miss = safe_prompt - safe_cached
    safe_out = max(0, int(completion_tokens))
    cost_cny = (safe_miss * in_cny + safe_cached * cache_cny + safe_out * out_cny) / 1_000_000.0
    savings_cny = max(0.0, safe_cached * (in_cny - cache_cny) / 1_000_000.0)
    cost_usd = cost_cny / _USD_TO_CNY
    savings_usd = savings_cny / _USD_TO_CNY
    return {
        "cost_cny": round(cost_cny, 6),
        "cost_usd": round(cost_usd, 6),
        "cached_savings_cny": round(savings_cny, 6),
        "cached_savings_usd": round(savings_usd, 6),
    }


def provider_model_label(settings: Settings) -> str:
    return "scripted-subagent-v1" if settings.provider == "demo" else settings.model


def create_provider(
    settings: Settings,
    *,
    model_override: str | None = None,
    on_fallback: Callable[[dict[str, Any]], None] | None = None,
) -> LLMProvider:
    if settings.provider == "demo":
        from .subagent_demo import SubAgentDemoProvider

        # 离线演示不包 fallback：demo 不访问网络，切换无意义。
        return SubAgentDemoProvider()
    if settings.provider == "openai":
        primary = OpenAICompatibleProvider(
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=(model_override or settings.model),
            temperature=settings.temperature,
            timeout=settings.request_timeout,
            max_tokens=settings.max_output_tokens,
        )
        # fallback 可选：fallback_model 为空时不包 FallbackProvider。
        # model_override 只影响主模型，fallback 始终用 settings.fallback_model。
        wrapped = build_fallback_provider(
            settings,
            primary=primary,
            on_fallback=on_fallback,
        )
        return wrapped if wrapped is not None else primary
    raise ProviderError(f"不支持的 Provider: {settings.provider}")


def create_subagent_provider(
    settings: Settings,
    *,
    model_override: str | None = None,
    on_fallback: Callable[[dict[str, Any]], None] | None = None,
) -> LLMProvider:
    return create_provider(
        settings,
        model_override=model_override,
        on_fallback=on_fallback,
    )


__all__ = [
    "LLMProvider",
    "LLMResponse",
    "ContextWindowExceeded",
    "FallbackProvider",
    "OpenAICompatibleProvider",
    "ProviderError",
    "ToolCall",
    "build_fallback_provider",
    "create_provider",
    "create_subagent_provider",
    "estimate_call_cost",
    "is_recoverable_error",
    "provider_model_label",
]

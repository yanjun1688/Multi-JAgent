"""Token estimation and context-bucket telemetry helpers for SubAgent runtime."""

from __future__ import annotations

import json
import math
from typing import Any

from .streaming import _content_to_text


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    ascii_count = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_count
    return max(1, math.ceil(ascii_count / 4.0 + non_ascii / 1.5))


def _estimate_context_buckets(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, int]:
    buckets = {"system": 0, "user": 0, "history": 0, "tools": _estimate_tokens(json.dumps(tools, ensure_ascii=False))}
    for msg in messages:
        role = msg.get("role")
        content_tok = _estimate_tokens(_content_to_text(msg.get("content")))
        if role == "system":
            buckets["system"] += content_tok
        elif role == "user":
            buckets["user"] += content_tok
        elif role == "assistant":
            buckets["history"] += content_tok
            if msg.get("tool_calls"):
                buckets["tools"] += _estimate_tokens(json.dumps(msg["tool_calls"], ensure_ascii=False))
        elif role == "tool":
            buckets["tools"] += content_tok
    return buckets


def _scale_buckets_to_prompt(buckets: dict[str, int], prompt_tokens: int) -> dict[str, int]:
    total = sum(max(0, int(v)) for v in buckets.values())
    if prompt_tokens <= 0 or total <= 0:
        return dict(buckets)
    scale = prompt_tokens / total
    scaled = {k: max(0, round(v * scale)) for k, v in buckets.items()}
    diff = prompt_tokens - sum(scaled.values())
    if diff != 0:
        largest_key = max(scaled, key=lambda k: scaled[k])
        scaled[largest_key] = max(0, scaled[largest_key] + diff)
    return scaled

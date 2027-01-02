"""Token estimation and context-bucket telemetry helpers for SubAgent runtime."""

from __future__ import annotations

import json
import math
from typing import Any

from .streaming import _content_to_text

# The four bucket keys the UI renders (frontend/src/js/inspector.js draws a
# stacked bar from exactly these keys). Never add keys here: the frontend derives
# each share as ``value / sum(values)`` and renames/hides nothing.
_BUCKET_KEYS: tuple[str, ...] = ("system", "user", "history", "tools")

# Fallback split used when the local estimate is completely empty but the
# provider still reports prompt tokens (e.g. empty messages + empty tools).
_DEFAULT_BUCKET_WEIGHTS: dict[str, float] = {"system": 0.3, "user": 0.3, "history": 0.2, "tools": 0.2}

# Upper bound for the *schema* contribution of the tools bucket, expressed as a
# multiple of the estimated volume of the system+user+history buckets combined.
_SCHEMA_TO_TEXT_RATIO_CAP = 2.0


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    ascii_count = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_count
    return max(1, math.ceil(ascii_count / 4.0 + non_ascii / 1.5))


def _compact_json(value: Any) -> str:
    """Serialise ``value`` the way providers do: compact separators, no padding spaces."""
    if value is None:
        return ""
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return ""


def _safe_int(value: Any) -> int:
    """Coerce a telemetry value into a non-negative ``int`` (never raises)."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _largest_key(values: dict[str, int]) -> str:
    """Deterministic argmax over ``values``: highest value, first key wins ties."""
    best_key = ""
    best_value = -1
    for key, value in values.items():
        if value > best_value:
            best_key = key
            best_value = value
    return best_key


def _allocate_default_buckets(keys: list[str], prompt_tokens: int) -> dict[str, int]:
    """Split ``prompt_tokens`` across ``keys`` using the default bucket weights."""
    allocated = {key: int(prompt_tokens * _DEFAULT_BUCKET_WEIGHTS.get(key, 0.0)) for key in keys}
    remainder = prompt_tokens - sum(allocated.values())
    if remainder > 0:
        allocated[_largest_key(allocated)] += remainder
    return allocated


def _estimate_context_buckets(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, int]:
    """Estimate raw (unscaled) token volume per context bucket.

    Bucket semantics (identical to what the inspector stacked bar renders):

    * ``system``  – ``role == "system"`` message content.
    * ``user``    – ``role == "user"`` message content (this is also where the
      runtime injects compacted summaries) **plus** every message whose role is
      missing, blank or unknown (``function``, ``developer``, custom roles, ...).
      Unknown roles are deliberately attributed to ``user`` so their text is
      never silently dropped from the chart.
    * ``history`` – assistant visible text (``role == "assistant"`` content).
    * ``tools``   – tool-definition schema + assistant ``tool_calls`` arguments +
      ``role == "tool"`` results, i.e. everything tool-shaped on the wire.

    Estimation corrections applied here (estimate hygiene only, *not* a real
    billing model – the authoritative numbers always come from the provider's
    ``prompt_tokens`` via :func:`_scale_buckets_to_prompt`):

    * JSON payloads (tool schema and ``tool_calls`` arguments) are serialised
      with compact separators ``(",", ":")`` because providers do not send the
      whitespace padding of the default ``json.dumps``; counting that padding
      systematically inflated the ``tools`` bucket.
    * An empty ``tools`` list contributes nothing (an empty schema must not cost
      the 2 character ``[]`` worth of tokens).
    * A large tool catalog (e.g. 200 tools with long descriptions) on top of a
      short conversation makes the ``tools`` bucket dominate and visually
      flattens the three text buckets. The *schema* contribution is therefore
      clamped to at most ``_SCHEMA_TO_TEXT_RATIO_CAP`` (2x) times the estimated
      volume of ``system`` + ``user`` + ``history``, and only while those three
      buckets are non-empty. Real tool traffic (``tool_calls`` arguments and tool
      results) is never clamped – it is genuine message payload.
    * ``content`` may be ``None``, a string, a content-block list or any other
      object; non-dict messages are counted as text under ``user``.

    Returns a dict keyed by exactly ``system`` / ``user`` / ``history`` /
    ``tools`` whose values are all non-negative ``int``.
    """
    totals: dict[str, int] = dict.fromkeys(_BUCKET_KEYS, 0)
    schema_tokens = _estimate_tokens(_compact_json(tools)) if tools else 0
    tool_runtime_tokens = 0
    for raw_msg in messages or []:
        if not isinstance(raw_msg, dict):
            totals["user"] += _estimate_tokens(_content_to_text(raw_msg))
            continue
        raw_role = raw_msg.get("role")
        role = raw_role.strip().lower() if isinstance(raw_role, str) else ""
        content_tokens = _estimate_tokens(_content_to_text(raw_msg.get("content")))
        if role == "system":
            totals["system"] += content_tokens
        elif role == "assistant":
            totals["history"] += content_tokens
            tool_calls = raw_msg.get("tool_calls")
            if tool_calls:
                tool_runtime_tokens += _estimate_tokens(_compact_json(tool_calls))
        elif role == "tool":
            tool_runtime_tokens += content_tokens
        else:
            # role == "user" and any unknown/blank role: never drop volume.
            totals["user"] += content_tokens

    text_total = totals["system"] + totals["user"] + totals["history"]
    if text_total > 0:
        schema_cap = int(math.floor(text_total * _SCHEMA_TO_TEXT_RATIO_CAP))
        schema_tokens = min(schema_tokens, schema_cap)
    totals["tools"] = _safe_int(schema_tokens) + _safe_int(tool_runtime_tokens)
    return {key: _safe_int(totals[key]) for key in _BUCKET_KEYS}


def _scale_buckets_to_prompt(buckets: dict[str, int], prompt_tokens: int) -> dict[str, int]:
    """Rescale estimated buckets so they add up to the provider-reported ``prompt_tokens``.

    Invariants:

    * every value is a non-negative ``int`` and the key set/order of ``buckets``
      is preserved – no bucket is ever added or removed;
    * ``prompt_tokens <= 0`` returns the (clamped) input unchanged, because the
      provider gave no target to scale against;
    * ``sum(result.values()) == prompt_tokens`` holds exactly whenever
      ``prompt_tokens > 0``;
    * if the estimate is entirely empty (``total <= 0``) while ``prompt_tokens > 0``
      (empty messages + empty tools), the prompt tokens are distributed using the
      default weights ``system .3 / user .3 / history .2 / tools .2`` and the
      rounding remainder is added to the largest bucket, so the stacked bar never
      degenerates into four zero-width segments;
    * the rounding difference is added to the largest bucket; when it is negative
      it is taken from the largest buckets first (each down to zero) so the exact
      total is preserved instead of clamping one bucket and losing the sum.
    """
    prompt = _safe_int(prompt_tokens)
    normalized = {key: _safe_int(value) for key, value in buckets.items()}
    if prompt <= 0:
        return normalized

    total = sum(normalized.values())
    if total <= 0:
        keys = list(normalized.keys()) or list(_BUCKET_KEYS)
        return _allocate_default_buckets(keys, prompt)

    scale = prompt / total
    scaled = {key: max(0, round(value * scale)) for key, value in normalized.items()}
    diff = prompt - sum(scaled.values())
    if diff > 0:
        scaled[_largest_key(scaled)] += diff
    elif diff < 0:
        deficit = -diff
        order = list(scaled)
        for key in sorted(order, key=lambda k: (-scaled[k], order.index(k))):
            if deficit <= 0:
                break
            take = min(scaled[key], deficit)
            scaled[key] -= take
            deficit -= take
    return {key: _safe_int(scaled[key]) for key in scaled}

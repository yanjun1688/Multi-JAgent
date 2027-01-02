"""Prometheus text metrics collector (zero dependency).

All numbers come from ``Database.get_usage_metrics()`` so there is a single
source of truth (the ``llm_calls`` ledger + ``runs``/``events`` tables). Any DB
failure degrades to a zero-filled document instead of a 500.
"""

from __future__ import annotations

import time
from typing import Any

_CACHE_TTL_SECONDS = 5.0
# ``id(db) -> (monotonic_ts, payload)``. Cache hits return the exact same string
# object, so in-process counters (SSE connections / worker threads) are frozen
# for at most ``cache_ttl`` seconds. That staleness is accepted: the scrape
# endpoint is polled every 15-60s and the DB aggregates are the expensive part.
_CACHE: dict[str, Any] = {}

_EMPTY_METRICS: dict[str, Any] = {
    "by_model": [],
    "totals": {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "cache_miss_tokens": 0,
        "cost_usd": 0.0,
        "calls": 0,
    },
    "run_status": {},
    "active_runs": 0,
    "queued_runs": 0,
    "event_types": {},
    "tool_calls": {"ok": 0, "failed": 0},
    "policy": [],
}


def _escape(value: Any) -> str:
    """Escape a Prometheus label value."""
    text = str(value)
    return text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _fmt(value: float) -> str:
    """Render numbers without scientific notation / trailing noise."""
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _header(lines: list[str], name: str, mtype: str, help_text: str) -> None:
    lines.append(f"# HELP {name} {help_text}")
    lines.append(f"# TYPE {name} {mtype}")


def _safe_metrics(db: Any) -> dict[str, Any]:
    getter = getattr(db, "get_usage_metrics", None)
    if getter is None:
        return dict(_EMPTY_METRICS)
    try:
        data = getter()
    except Exception:  # noqa: BLE001 - metrics must never break the scrape endpoint
        return dict(_EMPTY_METRICS)
    if not isinstance(data, dict):
        return dict(_EMPTY_METRICS)
    merged = dict(_EMPTY_METRICS)
    merged.update(data)
    return merged


def _render(data: dict[str, Any], sse_connections: int, run_threads: int) -> str:
    lines: list[str] = []

    run_status = data.get("run_status") or {}
    _header(lines, "multijagent_runs_total", "counter", "Runs grouped by current status.")
    if isinstance(run_status, dict) and run_status:
        for status, count in sorted(run_status.items()):
            lines.append(f'multijagent_runs_total{{status="{_escape(status)}"}} {_int(count)}')
    else:
        lines.append('multijagent_runs_total{status="none"} 0')

    _header(lines, "multijagent_runs_active", "gauge", "Runs currently executing.")
    lines.append(f"multijagent_runs_active {_int(data.get('active_runs'))}")

    _header(lines, "multijagent_run_queue_depth", "gauge", "Runs waiting to start.")
    lines.append(f"multijagent_run_queue_depth {_int(data.get('queued_runs'))}")

    by_model = data.get("by_model") or []
    _header(lines, "multijagent_llm_calls_total", "counter", "Billed LLM calls by model.")
    emitted = False
    if isinstance(by_model, list):
        for item in by_model:
            if not isinstance(item, dict):
                continue
            model = _escape(item.get("model") or "unknown")
            if "is_subagent" in item:
                sub = "1" if _int(item.get("is_subagent")) else "0"
                lines.append(
                    f'multijagent_llm_calls_total{{model="{model}",is_subagent="{sub}"}} {_int(item.get("calls"))}'
                )
            else:
                lines.append(f'multijagent_llm_calls_total{{model="{model}"}} {_int(item.get("calls"))}')
            emitted = True
    if not emitted:
        lines.append('multijagent_llm_calls_total{model="none"} 0')

    totals = data.get("totals") or {}
    if not isinstance(totals, dict):
        totals = {}
    _header(lines, "multijagent_llm_tokens_total", "counter", "Token totals by kind.")
    lines.append(f'multijagent_llm_tokens_total{{kind="prompt"}} {_int(totals.get("prompt_tokens"))}')
    lines.append(f'multijagent_llm_tokens_total{{kind="completion"}} {_int(totals.get("completion_tokens"))}')
    lines.append(f'multijagent_llm_tokens_total{{kind="cached"}} {_int(totals.get("cached_tokens"))}')
    lines.append(f'multijagent_llm_tokens_total{{kind="cache_miss"}} {_int(totals.get("cache_miss_tokens"))}')

    _header(lines, "multijagent_llm_cost_usd_total", "counter", "LLM spend in USD by model.")
    emitted_cost = False
    if isinstance(by_model, list):
        for item in by_model:
            if not isinstance(item, dict):
                continue
            model = _escape(item.get("model") or "unknown")
            lines.append(f'multijagent_llm_cost_usd_total{{model="{model}"}} {_fmt(_num(item.get("cost_usd")))}')
            emitted_cost = True
    if not emitted_cost:
        lines.append('multijagent_llm_cost_usd_total{model="none"} 0')

    prompt_tokens = _num(totals.get("prompt_tokens"))
    cached_tokens = _num(totals.get("cached_tokens"))
    ratio = (cached_tokens / prompt_tokens) if prompt_tokens > 0 else 0.0
    _header(lines, "multijagent_prompt_cache_hit_ratio", "gauge", "Prompt cache hit ratio (cached/prompt).")
    lines.append(f"multijagent_prompt_cache_hit_ratio {_fmt(ratio)}")

    event_types = data.get("event_types") or {}
    _header(lines, "multijagent_events_total", "counter", "Audit events by type.")
    if isinstance(event_types, dict) and event_types:
        for etype, count in sorted(event_types.items()):
            lines.append(f'multijagent_events_total{{type="{_escape(etype)}"}} {_int(count)}')
    else:
        lines.append('multijagent_events_total{type="none"} 0')

    policy_rows = data.get("policy") or []
    _header(lines, "multijagent_approvals_total", "counter", "Policy-engine decisions by rule and decision.")
    emitted_policy = False
    if isinstance(policy_rows, list):
        for item in policy_rows:
            if not isinstance(item, dict):
                continue
            rule_id = _escape(item.get("rule_id") or "unknown")
            decision = _escape(item.get("decision") or "unknown")
            lines.append(
                f'multijagent_approvals_total{{rule_id="{rule_id}",decision="{decision}"}} '
                f'{_int(item.get("count"))}'
            )
            emitted_policy = True
    if not emitted_policy:
        lines.append('multijagent_approvals_total{rule_id="none",decision="none"} 0')

    tool_calls = data.get("tool_calls") or {}
    if not isinstance(tool_calls, dict):
        tool_calls = {}
    _header(lines, "multijagent_tool_calls_total", "counter", "Tool calls by outcome.")
    lines.append(f'multijagent_tool_calls_total{{ok="true"}} {_int(tool_calls.get("ok"))}')
    lines.append(f'multijagent_tool_calls_total{{ok="false"}} {_int(tool_calls.get("failed"))}')

    _header(lines, "multijagent_sse_connections", "gauge", "Open SSE connections in this process.")
    lines.append(f"multijagent_sse_connections {_int(sse_connections)}")

    _header(lines, "multijagent_run_threads_alive", "gauge", "Live run worker threads in this process.")
    lines.append(f"multijagent_run_threads_alive {_int(run_threads)}")

    return "\n".join(lines) + "\n"


def collect_prometheus(db: Any, service: Any = None, *, cache_ttl: float = _CACHE_TTL_SECONDS) -> str:
    """Render the current metrics document as Prometheus text exposition format."""
    key = str(id(db))
    now = time.monotonic()
    if cache_ttl and cache_ttl > 0:
        cached = _CACHE.get(key)
        if isinstance(cached, tuple) and len(cached) == 2:
            ts, payload = cached
            if now - float(ts) < float(cache_ttl):
                # Cache hit: returns the previously rendered string (in-process
                # gauges are therefore at most ``cache_ttl`` seconds stale).
                return str(payload)
    else:
        _CACHE.pop(key, None)

    data = _safe_metrics(db)
    sse_connections = _int(getattr(service, "_sse_connections", 0)) if service is not None else 0
    run_threads = len(getattr(service, "_threads", {}) or {}) if service is not None else 0
    text = _render(data, sse_connections, run_threads)
    if cache_ttl and cache_ttl > 0:
        _CACHE[key] = (now, text)
    return text

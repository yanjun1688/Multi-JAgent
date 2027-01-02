"""LLM call ledger, usage totals, and Prometheus policy/usage metrics mixin."""

from __future__ import annotations

from typing import Any

from .helpers import _loads, _policy_rows_to_items, utc_now


class UsageMixin:
    def record_llm_call(
        self,
        *,
        run_id: str,
        event_id: int | None = None,
        agent_id: str | None = None,
        is_subagent: bool = False,
        kind: str = "turn",
        step: int = 0,
        turn: int = 0,
        turn_index: int = 0,
        provider: str = "",
        model: str = "",
        usage: dict[str, Any] | None = None,
        cost: dict[str, float] | None = None,
        duration_ms: int = 0,
        usage_source: str = "provider",
    ) -> int:
        """Append one billed LLM call to the usage ledger (``llm_calls``)."""
        u = usage if isinstance(usage, dict) else {}
        c = cost if isinstance(cost, dict) else {}
        prompt_tokens = int(u.get("prompt_tokens") or 0)
        completion_tokens = int(u.get("completion_tokens") or 0)
        total_tokens = int(u.get("total_tokens") or 0) or (prompt_tokens + completion_tokens)
        cached_tokens = int(u.get("cached_tokens") or 0)
        cache_miss_tokens = int(u.get("cache_miss_tokens") or 0)
        reasoning_tokens = int(u.get("reasoning_tokens") or 0)
        cache_write_tokens = int(u.get("cache_write_tokens") or 0)
        cost_usd = float(c.get("cost_usd") or 0.0)
        cost_cny = float(c.get("cost_cny") or 0.0)
        cached_savings_usd = float(c.get("cached_savings_usd") or 0.0)
        now = utc_now()  # same timestamp format as ``events.ts``
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO llm_calls (
                    run_id, event_id, agent_id, is_subagent, kind, step, turn, turn_index,
                    provider, model, prompt_tokens, completion_tokens, total_tokens,
                    cached_tokens, cache_miss_tokens, reasoning_tokens, cache_write_tokens,
                    duration_ms, cost_usd, cost_cny, cached_savings_usd, usage_source, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    event_id,
                    agent_id,
                    1 if is_subagent else 0,
                    kind or "turn",
                    int(step or 0),
                    int(turn or 0),
                    int(turn_index or 0),
                    provider or "",
                    model or "",
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    cached_tokens,
                    cache_miss_tokens,
                    reasoning_tokens,
                    cache_write_tokens,
                    max(0, int(duration_ms or 0)),
                    cost_usd,
                    cost_cny,
                    cached_savings_usd,
                    usage_source or "provider",
                    now,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_usage_totals(self, run_id: str) -> dict[str, float]:
        """Aggregated usage for a single run; never returns ``None`` values."""
        with self._read() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                    COALESCE(SUM(cache_miss_tokens), 0) AS cache_miss_tokens,
                    COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                    COALESCE(SUM(cost_cny), 0.0) AS cost_cny,
                    COUNT(*) AS calls,
                    COALESCE(SUM(CASE WHEN usage_source = 'provider' THEN 1 ELSE 0 END), 0) AS provider_calls
                FROM llm_calls WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        if row is None:
            return {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cached_tokens": 0,
                "cache_miss_tokens": 0,
                "cost_usd": 0.0,
                "cost_cny": 0.0,
                "calls": 0,
                "provider_calls": 0,
            }
        return {
            "prompt_tokens": int(row["prompt_tokens"] or 0),
            "completion_tokens": int(row["completion_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "cache_miss_tokens": int(row["cache_miss_tokens"] or 0),
            "cost_usd": float(row["cost_usd"] or 0.0),
            "cost_cny": float(row["cost_cny"] or 0.0),
            "calls": int(row["calls"] or 0),
            "provider_calls": int(row["provider_calls"] or 0),
        }

    def get_policy_metrics(self) -> list[dict[str, Any]]:
        """按 ``(rule_id, decision)`` 聚合 ``policy_decision`` 事件。

        返回 ``[{"rule_id": str, "decision": str, "count": int}]``（count 降序、
        rule_id 升序）。**不依赖 SQLite JSON1 扩展**：``data_json`` 在 Python 侧解析。
        """
        with self._read() as conn:
            rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'policy_decision'"
            ).fetchall()
        return _policy_rows_to_items(rows)

    def get_usage_metrics(self) -> dict[str, Any]:
        """Cross-run aggregates consumed by :mod:`multijagent.metrics`."""
        with self._read() as conn:
            model_rows = conn.execute(
                """
                SELECT model,
                       COUNT(*) AS calls,
                       COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM llm_calls GROUP BY model ORDER BY total_tokens DESC, model ASC
                """
            ).fetchall()
            total_row = conn.execute(
                """
                SELECT COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                       COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(cache_miss_tokens), 0) AS cache_miss_tokens,
                       COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM llm_calls
                """
            ).fetchone()
            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM runs GROUP BY status"
            ).fetchall()
            event_rows = conn.execute(
                "SELECT type, COUNT(*) AS cnt FROM events GROUP BY type"
            ).fetchall()
            tool_rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'tool_call'"
            ).fetchall()
            policy_rows = conn.execute(
                "SELECT data_json FROM events WHERE type = 'policy_decision'"
            ).fetchall()

        by_model = [
            {
                "model": str(row["model"] or ""),
                "calls": int(row["calls"] or 0),
                "prompt_tokens": int(row["prompt_tokens"] or 0),
                "completion_tokens": int(row["completion_tokens"] or 0),
                "cached_tokens": int(row["cached_tokens"] or 0),
                "cost_usd": float(row["cost_usd"] or 0.0),
            }
            for row in model_rows
        ]
        run_status = {str(row["status"] or "unknown"): int(row["cnt"] or 0) for row in status_rows}
        event_types = {str(row["type"] or "unknown"): int(row["cnt"] or 0) for row in event_rows}
        tool_ok = 0
        tool_failed = 0
        for row in tool_rows:
            data = _loads(row["data_json"], {})
            if isinstance(data, dict) and data.get("ok") is False:
                tool_failed += 1
            else:
                tool_ok += 1
        return {
            "by_model": by_model,
            "totals": {
                "prompt_tokens": int(total_row["prompt_tokens"] or 0) if total_row else 0,
                "completion_tokens": int(total_row["completion_tokens"] or 0) if total_row else 0,
                "cached_tokens": int(total_row["cached_tokens"] or 0) if total_row else 0,
                "cache_miss_tokens": int(total_row["cache_miss_tokens"] or 0) if total_row else 0,
                "cost_usd": float(total_row["cost_usd"] or 0.0) if total_row else 0.0,
                "calls": int(total_row["calls"] or 0) if total_row else 0,
            },
            "run_status": run_status,
            "active_runs": int(run_status.get("running", 0)),
            "queued_runs": int(run_status.get("queued", 0)),
            "event_types": event_types,
            "tool_calls": {"ok": tool_ok, "failed": tool_failed},
            "policy": _policy_rows_to_items(policy_rows),
        }


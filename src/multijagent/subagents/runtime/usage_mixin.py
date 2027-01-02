"""Cancellation checks, token/cost accounting, budget enforcement, and emitters."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ...errors import TokenBudgetExceeded
from ...providers import LLMProvider

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[str | None], LLMProvider]


class UsageBudgetMixin:
    def _is_run_cancelled(self) -> bool:
        return self.db.is_cancel_requested(self.run_id)

    def _spent_cost_usd(self) -> float:
        """Run spend in USD.

        The DB usage ledger is authoritative so that budget enforcement survives
        resume/followup restarts (the in-memory counter is only a fallback).
        """
        ledger_total: float | None = None
        getter = getattr(self.db, "get_usage_totals", None)
        if callable(getter):
            try:
                totals = getter(self.run_id)
                if isinstance(totals, dict) and totals.get("cost_usd") is not None:
                    ledger_total = float(totals.get("cost_usd") or 0.0)
            except Exception:  # noqa: BLE001
                ledger_total = None
        with self._lock:
            memory_total = float(self._total_cost_usd or 0.0)
        if ledger_total is None:
            return memory_total
        spent = max(ledger_total, memory_total)
        if spent > memory_total:
            # Keep the in-memory mirror aligned with the authoritative ledger.
            with self._lock:
                if spent > self._total_cost_usd:
                    self._total_cost_usd = spent
        return spent

    def _usage_record_enabled(self) -> bool:
        return bool(getattr(self.settings, "record_usage", True))

    @staticmethod
    def _as_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @classmethod
    def _usage_payload(
        cls,
        usage: dict[str, Any] | None,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int,
        cache_miss_tokens: int | None = None,
    ) -> dict[str, int]:
        """Normalize one call's usage dict for the usage ledger."""
        data = usage if isinstance(usage, dict) else {}
        prompt = cls._as_int(prompt_tokens)
        completion = cls._as_int(completion_tokens)
        cached = cls._as_int(cached_tokens)
        if cache_miss_tokens is None:
            miss = max(0, prompt - cached)
        else:
            miss = cls._as_int(cache_miss_tokens, max(0, prompt - cached))
        total = max(cls._as_int(data.get("total_tokens")), prompt + completion)
        return {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
            "cached_tokens": cached,
            "cache_miss_tokens": miss,
            "reasoning_tokens": cls._as_int(data.get("reasoning_tokens")),
            "cache_write_tokens": cls._as_int(data.get("cache_write_tokens")),
        }

    def _add_run_tokens(
        self,
        *,
        is_subagent: bool,
        agent_id: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        """Accumulate run/subagent token counters (tolerates older add_tokens signatures)."""
        if is_subagent:
            self.db.add_subagent_tokens(self.run_id, agent_id, input_tokens, output_tokens)
            return
        try:
            self.db.add_tokens(
                self.run_id,
                input_tokens,
                output_tokens,
                cached_tokens=int(cached_tokens or 0),
                cost_usd=float(cost_usd or 0.0),
            )
        except TypeError:
            # Legacy signature: add_tokens(run_id, input_tokens, output_tokens)
            self.db.add_tokens(self.run_id, input_tokens, output_tokens)

    def _record_llm_call(
        self,
        *,
        agent_id: str,
        is_subagent: bool,
        kind: str,
        step: int,
        turn: int,
        turn_index: int,
        model_name: str,
        usage: dict[str, Any],
        cost_info: dict[str, Any] | None,
        duration_ms: int,
        usage_source: str,
    ) -> None:
        """Best-effort usage-ledger write; a ledger failure must never break the run."""
        if not self._usage_record_enabled():
            return
        recorder = getattr(self.db, "record_llm_call", None)
        if not callable(recorder):
            return
        try:
            recorder(
                run_id=self.run_id,
                agent_id=agent_id,
                is_subagent=bool(is_subagent),
                kind=kind,
                step=int(step),
                turn=int(turn),
                turn_index=int(turn_index),
                provider=str(getattr(self.settings, "provider", "") or ""),
                model=str(model_name or ""),
                usage=usage,
                cost=cost_info,
                duration_ms=int(duration_ms),
                usage_source=usage_source,
            )
        except Exception:  # noqa: BLE001
            pass

    def _check_budget(self) -> None:
        cost_limit = float(getattr(self.settings, "max_cost_usd", 0.0) or 0.0)
        if cost_limit > 0:
            spent = self._spent_cost_usd()
            if spent >= cost_limit:
                raise TokenBudgetExceeded(
                    f"运行费用预算已用尽（${spent:.4f} / ${cost_limit:.4f}）；可在 .env 调整 LLM_MAX_COST_USD 后重试。"
                )
        limit = int(self.settings.max_total_tokens or 0)
        if limit <= 0:
            return
        if self.db.get_token_totals(self.run_id)["total_tokens"] >= limit:
            raise TokenBudgetExceeded(
                f"运行 Token 预算已用尽（{limit} tokens）；可在 .env 调整 LLM_MAX_TOTAL_TOKENS 后重试。"
            )

    def _make_emitter(self, agent_id: str) -> Callable[[str, str, dict[str, Any]], None]:
        def emit(event_type: str, message: str, data: dict[str, Any]) -> None:
            self._emit_raw(event_type, message, agent_id, data)

        return emit

    def read_artifact_text(self, name: str, *, preferred_stage_id: str | None = None) -> str | None:
        if preferred_stage_id:
            text = self.artifacts.read_latest(self.run_id, preferred_stage_id, name)
            if text is not None:
                return text
        run = self.db.get_run(self.run_id, include_events=False)
        if run:
            for art in reversed(run.get("artifacts", [])):
                if art.get("name") == name:
                    text = self.artifacts.read_latest(self.run_id, art["stage_id"], name)
                    if text is not None:
                        return text
        return None

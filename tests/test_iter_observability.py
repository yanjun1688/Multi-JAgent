"""Iteration round: usage ledger, Prometheus metrics and provider usage normalization."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from multijagent.config import Settings
from multijagent.metrics import collect_prometheus
from multijagent.models import TaskBrief
from multijagent.providers.openai_compat import OpenAICompatibleProvider
from multijagent.web.app import create_app


def _build(tmp_path: Path) -> tuple[TestClient, object]:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    app = create_app(settings)
    return TestClient(app), app.state.service


def _run_id(service: object) -> str:
    run = service.create_run(TaskBrief(title="Usage ledger", description="record llm calls"))
    return str(run["id"])


def test_record_llm_call_aggregates_into_usage_totals(tmp_path: Path) -> None:
    _client, service = _build(tmp_path)
    rid = _run_id(service)

    service.db.record_llm_call(
        run_id=rid,
        model="model-a",
        usage={
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "cached_tokens": 40,
            "cache_miss_tokens": 60,
            "reasoning_tokens": 5,
            "cache_write_tokens": 3,
        },
        cost={"cost_usd": 0.5, "cost_cny": 3.6, "cached_savings_usd": 0.1},
        duration_ms=42,
        usage_source="provider",
    )
    service.db.record_llm_call(
        run_id=rid,
        model="model-a",
        usage={"prompt_tokens": 10, "completion_tokens": 5},
        usage_source="missing",
    )

    totals = service.db.get_usage_totals(rid)
    assert totals["prompt_tokens"] == 110
    assert totals["completion_tokens"] == 25
    assert totals["cached_tokens"] == 40
    assert totals["calls"] == 2
    # Only provider-reported calls count towards "provider_calls".
    assert totals["provider_calls"] == 1
    assert round(float(totals["cost_usd"]), 4) == 0.5


def test_usage_metrics_exposes_expected_structure(tmp_path: Path) -> None:
    _client, service = _build(tmp_path)
    rid = _run_id(service)
    service.db.record_llm_call(
        run_id=rid,
        model="model-b",
        usage={"prompt_tokens": 10, "completion_tokens": 2, "cached_tokens": 4},
        cost={"cost_usd": 0.25},
    )

    metrics = service.db.get_usage_metrics()
    assert set(metrics) >= {"by_model", "totals", "run_status", "active_runs", "queued_runs", "event_types", "tool_calls"}
    assert metrics["totals"]["prompt_tokens"] == 10
    assert any(item["model"] == "model-b" for item in metrics["by_model"])
    assert isinstance(metrics["run_status"], dict)
    assert set(metrics["tool_calls"]) >= {"ok", "failed"}


def test_collect_prometheus_renders_text_on_empty_database(tmp_path: Path) -> None:
    _client, service = _build(tmp_path)
    text = collect_prometheus(service.db, None, cache_ttl=0)

    assert "multijagent_runs_total" in text
    assert "multijagent_prompt_cache_hit_ratio" in text
    assert "multijagent_llm_cost_usd_total" in text
    assert "multijagent_llm_tokens_total" in text
    assert text.endswith("\n")
    assert not text.startswith("\ufeff")


def test_collect_prometheus_caches_for_ttl_and_recomputes_when_disabled(tmp_path: Path) -> None:
    _client, service = _build(tmp_path)
    rid = _run_id(service)

    # Prime the cache window deterministically.
    collect_prometheus(service.db, None, cache_ttl=0)
    first = collect_prometheus(service.db, None, cache_ttl=60)

    service.db.record_llm_call(
        run_id=rid,
        model="fresh-model",
        usage={"prompt_tokens": 8, "completion_tokens": 1},
        cost={"cost_usd": 1.5},
    )

    cached = collect_prometheus(service.db, None, cache_ttl=60)
    fresh = collect_prometheus(service.db, None, cache_ttl=0)

    assert cached == first  # TTL cache hides the new row
    assert fresh != first
    assert 'model="fresh-model"' in fresh


def test_metrics_endpoint_returns_prometheus_text(tmp_path: Path) -> None:
    client, _service = _build(tmp_path)

    response = client.get("/api/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "multijagent_runs_total" in response.text


def test_normalize_usage_exposes_reasoning_and_cache_write_tokens() -> None:
    normalized = OpenAICompatibleProvider._normalize_usage(
        {
            "prompt_tokens": 100,
            "completion_tokens": 30,
            "completion_tokens_details": {"reasoning_tokens": 7},
            "cache_creation_input_tokens": 12,
        }
    )

    assert normalized["prompt_tokens"] == 100
    assert normalized["completion_tokens"] == 30
    assert normalized["reasoning_tokens"] == 7
    assert normalized["cache_write_tokens"] == 12
    assert normalized["cached_tokens"] == 0

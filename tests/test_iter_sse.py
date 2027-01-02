"""Iteration round: SSE snapshot polling, retry frame and API security headers."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from multijagent.config import Settings
from multijagent.models import TaskBrief
from multijagent.web.app import create_app


def _build(tmp_path: Path) -> tuple[TestClient, object]:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    app = create_app(settings)
    return TestClient(app), app.state.service


def test_stream_snapshot_filters_events_after_cursor(tmp_path: Path) -> None:
    _client, service = _build(tmp_path)
    rid = str(service.create_run(TaskBrief(title="Snapshot", description="cursor test"))["id"])
    first = service.db.add_event(rid, "tool_call", "first event", data={})
    second = service.db.add_event(rid, "tool_call", "second event", data={})
    third = service.db.add_event(rid, "tool_call", "third event", data={})

    snapshot = service.db.get_stream_snapshot(rid, int(first["id"]), limit=500)

    ids = [int(item["id"]) for item in snapshot["events"]]
    assert ids == [int(second["id"]), int(third["id"])]
    assert snapshot["lifecycle"] is not None
    assert "status" in snapshot["lifecycle"]


def test_stream_snapshot_matches_legacy_queries(tmp_path: Path) -> None:
    _client, service = _build(tmp_path)
    rid = str(service.create_run(TaskBrief(title="Snapshot parity", description="legacy parity"))["id"])
    service.db.add_event(rid, "tool_call", "only event", data={})

    snapshot = service.db.get_stream_snapshot(rid, 0, limit=500)

    assert snapshot["events"] == service.db.get_events_after(rid, 0, limit=500)
    assert snapshot["lifecycle"] == service.db.get_run_lifecycle(rid)


def test_sse_stream_emits_retry_frame_and_resumes_from_last_event_id(tmp_path: Path) -> None:
    client, service = _build(tmp_path)
    rid = str(service.create_run(TaskBrief(title="SSE", description="retry and resume"))["id"])
    ev1 = service.db.add_event(rid, "tool_call", "first event", data={})
    ev2 = service.db.add_event(rid, "tool_call", "second event", data={})
    service.db.finish_run(rid, "completed")

    with client.stream(
        "GET",
        f"/api/runs/{rid}/events/stream",
        headers={"Last-Event-ID": str(ev1["id"])},
    ) as response:
        assert response.status_code == 200
        body = response.read().decode("utf-8")

    assert "retry: 2000" in body
    assert f"id: {ev2['id']}" in body
    assert "second event" in body
    assert "first event" not in body


def test_api_responses_carry_hardened_headers_without_touching_openapi(tmp_path: Path) -> None:
    client, _service = _build(tmp_path)

    api_response = client.get("/api/health")
    assert api_response.status_code == 200
    assert api_response.headers["permissions-policy"].startswith("geolocation=()")
    assert api_response.headers["cross-origin-opener-policy"] == "same-origin"
    assert api_response.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"

    docs_response = client.get("/openapi.json")
    assert docs_response.status_code == 200
    # Swagger/OAuth UI depends on inline assets: the strict data-plane CSP must stay off docs paths.
    assert "content-security-policy" not in docs_response.headers

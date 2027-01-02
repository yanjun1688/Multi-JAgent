"""OBS-04: 全链路 X-Trace-ID 透传（HTTP 层 + 后台任务层）。

覆盖点：
1. 响应头回传（未带头 → 自动生成；带头 → 原样回传）；
2. 非法头清理（XSS/超长）；
3. 事件落盘带 trace_id（db.add_event 读当前 contextvar）；
4. 后台 run 继承请求线程的 trace（meta + worker 线程事件）；
5. 连续请求间上下文不泄漏（reset 生效）；
6. 401 / 404 / 500 也带 trace 头。
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from multijagent import tracing
from multijagent.models import TaskBrief
from multijagent.service import RunService
from multijagent.web.app import create_app

HEADER = tracing.TRACE_HEADER


def _build(make_settings) -> tuple[TestClient, RunService]:
    settings = make_settings()
    service = RunService(settings)
    app = create_app(settings, service=service)
    return TestClient(app), service


def _poll_run(client: TestClient, run_id: str, timeout: float = 45.0) -> dict:
    deadline = time.monotonic() + timeout
    latest: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        latest = response.json()
        if latest["status"] in {"completed", "failed", "interrupted", "cancelled"}:
            return latest
        time.sleep(0.15)
    raise AssertionError(f"run did not finish in {timeout}s; last status={latest.get('status')}")


# ----------------------------------------------------------- 1. 响应头回传
def test_health_generates_trace_header_when_client_sends_none(make_settings) -> None:
    client, _service = _build(make_settings)
    with client:
        response = client.get("/api/health")

    assert response.status_code == 200
    generated = response.headers.get(HEADER)
    assert generated, "免鉴权端点也必须回传 X-Trace-ID"
    assert 0 < len(generated) <= tracing.MAX_TRACE_ID_LENGTH


def test_client_trace_header_is_echoed_verbatim(make_settings) -> None:
    client, _service = _build(make_settings)
    with client:
        response = client.get("/api/health", headers={HEADER: "my-trace-1"})

    assert response.status_code == 200
    assert response.headers.get(HEADER) == "my-trace-1"


# --------------------------------------------------------- 2. 非法头清理
def test_illegal_trace_header_is_sanitized(make_settings) -> None:
    client, _service = _build(make_settings)
    with client:
        xss = client.get("/api/health", headers={HEADER: "<script>alert(1)</script>"})
        too_long = client.get("/api/health", headers={HEADER: "a" * 200})

    assert xss.status_code == 200
    cleaned = xss.headers.get(HEADER) or ""
    assert cleaned, "清理后仍必须是可用的 trace id"
    assert "<" not in cleaned and ">" not in cleaned and "/" not in cleaned
    assert len(cleaned) <= tracing.MAX_TRACE_ID_LENGTH

    assert too_long.status_code == 200
    truncated = too_long.headers.get(HEADER) or ""
    assert 0 < len(truncated) <= tracing.MAX_TRACE_ID_LENGTH


# ------------------------------------------------- 3. 事件落盘带 trace_id
def test_db_add_event_stamps_active_trace_id(make_settings) -> None:
    _client, service = _build(make_settings)
    run = service.create_run(TaskBrief(title="Trace probe", description="events carry trace id"))
    run_id = str(run["id"])

    with tracing.trace_context("trace-evt-1"):
        event = service.db.add_event(run_id, "obs_probe", "probe event in trace context")

    assert event["data"].get("trace_id") == "trace-evt-1", (
        "db.add_event 必须读取当前 contextvar 里的 trace_id（OBS-04）"
    )
    persisted = [e for e in service.db.get_events_after(run_id, 0, limit=200) if e["type"] == "obs_probe"]
    assert persisted and persisted[0]["data"].get("trace_id") == "trace-evt-1"


# ------------------------------------ 4. HTTP 请求 trace 贯穿到 run 与事件
@pytest.mark.integration
def test_background_run_inherits_request_trace(make_settings) -> None:
    client, service = _build(make_settings)
    with client:
        created = client.post(
            "/api/runs",
            json={"goal": "写一个最小的任务清单模块并附单元测试。"},
            headers={HEADER: "trace-run-1"},
        )
        assert created.status_code == 201, created.text
        assert created.headers.get(HEADER) == "trace-run-1"

        payload = created.json()
        run_id = payload["id"]
        # ① 请求线程里的 trace 落进 run.meta
        assert payload["meta"]["trace_id"] == "trace-run-1"

        run = _poll_run(client, run_id)
        assert run["status"] == "completed", run.get("error")
        assert run["meta"]["trace_id"] == "trace-run-1"

    # ② 事件（含后台 worker 线程产出的事件）都带同一个 trace_id
    events = service.db.get_events_after(run_id, 0, limit=1000)
    traced = [e for e in events if e["data"].get("trace_id") == "trace-run-1"]
    assert traced, "run 事件必须带 X-Trace-ID"
    assert any(e["type"] == "run_created" for e in traced)
    worker_events = [e for e in traced if e["type"] != "run_created"]
    assert worker_events, "后台线程产出的事件也必须继承请求线程的 trace_id（trace_context 包裹生效）"


# ------------------------------------------- 5. 连续请求之间上下文不泄漏
def test_trace_context_does_not_leak_between_requests(make_settings) -> None:
    client, _service = _build(make_settings)
    with client:
        first = client.get("/api/health", headers={HEADER: "trace-a"})
        second = client.get("/api/health")

    assert first.headers.get(HEADER) == "trace-a"
    second_trace = second.headers.get(HEADER) or ""
    assert second_trace
    assert second_trace != "trace-a", "上一个请求的 trace 泄漏到了下一个请求（reset 未生效）"


# ----------------------------------------------- 6. 401 / 404 / 500 带头
def test_error_responses_keep_trace_header(make_settings) -> None:
    # 404（HTTPException 路径）
    client, _service = _build(make_settings)
    with client:
        missing = client.get("/api/runs/run-does-not-exist", headers={HEADER: "trace-404"})
    assert missing.status_code == 404
    assert missing.headers.get(HEADER) == "trace-404"

    # 401（鉴权短路路径：trace 中间件必须在鉴权中间件之外）
    settings = make_settings(access_token="secret-token-for-trace")
    service = RunService(settings)
    app = create_app(settings, service=service)
    with TestClient(app) as guarded:
        denied = guarded.get("/api/runs", headers={HEADER: "trace-401"})
    assert denied.status_code == 401
    assert denied.headers.get(HEADER) == "trace-401"


def test_unhandled_exception_500_keeps_trace_header(make_settings) -> None:
    settings = make_settings()
    service = RunService(settings)
    app = create_app(settings, service=service)

    @app.get("/api/_trace_boom", tags=["system"])
    def _boom() -> dict[str, str]:  # pragma: no cover - 故意抛异常
        raise RuntimeError("boom for trace test")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/_trace_boom", headers={HEADER: "trace-500"})

    assert response.status_code == 500
    assert response.headers.get(HEADER) == "trace-500"

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "deskflow-test.db")
    with TestClient(app) as test_client:
        yield test_client


def make_ticket(client: TestClient, **overrides) -> dict:
    payload = {
        "title": "测试工单：报表页面无法导出",
        "description": "点击导出按钮后页面没有反应，控制台出现一条网络错误，希望协助排查。",
        "priority": "high",
        "category": "software",
        "requester": "陈予安",
    }
    payload.update(overrides)
    response = client.post("/api/tickets", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_health_contract(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "deskflow"
    assert body["version"] == "1.0.0"
    datetime.fromisoformat(body["time"].replace("Z", "+00:00"))


def test_seeded_tickets_are_sorted_active_first(client: TestClient) -> None:
    response = client.get("/api/tickets")
    assert response.status_code == 200
    tickets = response.json()
    assert len(tickets) == 10
    status_rank = {"open": 0, "in_progress": 1, "resolved": 2}
    priority_rank = {"urgent": 0, "high": 1, "medium": 2, "low": 3}
    keys = [(status_rank[t["status"]], priority_rank[t["priority"]]) for t in tickets]
    assert keys == sorted(keys)
    assert tickets[0]["status"] in {"open", "in_progress"}
    assert all({"id", "title", "priority", "status", "comment_count"} <= set(t) for t in tickets)


@pytest.mark.parametrize(
    ("params", "expected_id"),
    [
        ({"status": "open"}, "TK-1042"),
        ({"status": "in_progress"}, "TK-1041"),
        ({"priority": "urgent", "status": "in_progress"}, "TK-1041"),
        ({"category": "network", "status": "open"}, "TK-1040"),
        ({"requester": "陈予安"}, "TK-1042"),
        ({"priority": "low"}, "TK-1034"),
    ],
)
def test_filter_by_status_priority_category_and_requester(client: TestClient, params, expected_id) -> None:
    response = client.get("/api/tickets", params=params)
    assert response.status_code == 200
    tickets = response.json()
    assert tickets, "the seeded dataset should match this filter"
    assert expected_id in [ticket["id"] for ticket in tickets]
    for ticket in tickets:
        for key, value in params.items():
            assert ticket[key] == value


def test_search_matches_title_description_id_and_requester(client: TestClient) -> None:
    by_title = client.get("/api/tickets", params={"q": "显示器"}).json()
    assert [ticket["id"] for ticket in by_title] == ["TK-1038"]

    by_description = client.get("/api/tickets", params={"q": "获取 IP 地址"}).json()
    assert [ticket["id"] for ticket in by_description] == ["TK-1033"]

    by_id = client.get("/api/tickets", params={"q": "1036"}).json()
    assert [ticket["id"] for ticket in by_id] == ["TK-1036"]

    by_requester = client.get("/api/tickets", params={"q": "顾清"}).json()
    assert {ticket["id"] for ticket in by_requester} == {"TK-1040", "TK-1036"}

    case_insensitive = client.get("/api/tickets", params={"q": "vpn"}).json()
    assert [ticket["id"] for ticket in case_insensitive] == ["TK-1041"]

    assert client.get("/api/tickets", params={"q": "不会存在的关键词"}).json() == []


def test_search_treats_like_wildcards_as_literal_characters(client: TestClient) -> None:
    assert client.get("/api/tickets", params={"q": "%"}).json() == []
    assert client.get("/api/tickets", params={"q": "_"}).json() == []


def test_invalid_filters_are_rejected(client: TestClient) -> None:
    assert client.get("/api/tickets", params={"status": "closed"}).status_code == 422
    assert client.get("/api/tickets", params={"priority": "critical"}).status_code == 422
    assert client.get("/api/tickets", params={"category": "unknown"}).status_code == 422


def test_create_ticket_defaults_and_persistence(client: TestClient) -> None:
    response = client.post(
        "/api/tickets",
        json={
            "title": "  Ａ部门新增共享文件夹申请  ",
            "description": "  新项目启动，需要为项目组创建一个只读共享文件夹，用于归档交付材料。  ",
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created["id"] == "TK-1043"
    assert created["status"] == "open"
    assert created["priority"] == "medium"
    assert created["category"] == "other"
    assert created["requester"] == "陈予安"
    assert created["assignee"] == "待分配"
    assert created["resolved_at"] is None
    assert created["title"] == "Ａ部门新增共享文件夹申请"
    assert created["description"].startswith("新项目启动")
    assert created["comments"] == []
    assert created["comment_count"] == 0

    listed = client.get("/api/tickets").json()
    assert len(listed) == 11
    assert "TK-1043" in [ticket["id"] for ticket in listed]
    detail = client.get("/api/tickets/TK-1043")
    assert detail.status_code == 200
    assert detail.json()["title"] == created["title"]

    second = make_ticket(client)
    assert second["id"] == "TK-1044"


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": "短"},
        {"title": "   "},
        {"description": "太短了"},
        {"description": "        "},
        {"priority": "critical"},
        {"category": "unknown"},
        {"requester": "陈"},
        {"assignee": " "},
        {"extra_field": "not allowed"},
        {"title": "字" * 81},
        {"description": "字" * 1001},
    ],
)
def test_create_ticket_validation(client: TestClient, overrides) -> None:
    payload = {
        "title": "测试工单：标题长度合规",
        "description": "这是一个长度满足要求的测试问题描述，用于触发边界校验。",
        "priority": "medium",
        "category": "software",
        "requester": "陈予安",
    }
    payload.update(overrides)
    response = client.post("/api/tickets", json=payload)
    assert response.status_code == 422, response.text
    assert len(client.get("/api/tickets").json()) == 10


def test_get_unknown_ticket_returns_404(client: TestClient) -> None:
    response = client.get("/api/tickets/TK-9999")
    assert response.status_code == 404
    assert response.json()["detail"] == "工单不存在"


def test_ticket_lifecycle_sets_and_clears_resolved_at(client: TestClient) -> None:
    ticket = make_ticket(client)
    ticket_id = ticket["id"]
    assert ticket["resolved_at"] is None

    started = client.patch(f"/api/tickets/{ticket_id}", json={"status": "in_progress"})
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"
    assert started.json()["resolved_at"] is None

    resolved = client.patch(f"/api/tickets/{ticket_id}", json={"status": "resolved"})
    assert resolved.status_code == 200
    resolved_at = resolved.json()["resolved_at"]
    assert resolved.json()["status"] == "resolved"
    assert resolved_at is not None

    reprioritised = client.patch(f"/api/tickets/{ticket_id}", json={"priority": "urgent"})
    assert reprioritised.json()["resolved_at"] == resolved_at

    reopened = client.patch(f"/api/tickets/{ticket_id}", json={"status": "open"})
    assert reopened.json()["status"] == "open"
    assert reopened.json()["resolved_at"] is None


def test_patch_assignee_priority_and_reject_empty_or_unknown(client: TestClient) -> None:
    created = make_ticket(client)
    ticket_id = created["id"]
    updated = client.patch(f"/api/tickets/{ticket_id}", json={"assignee": "周淼", "priority": "urgent"})
    assert updated.status_code == 200
    assert updated.json()["assignee"] == "周淼"
    assert updated.json()["priority"] == "urgent"

    assert client.patch(f"/api/tickets/{ticket_id}", json={}).status_code == 422
    assert client.patch(f"/api/tickets/{ticket_id}", json={"status": None}).status_code == 422
    assert client.patch(f"/api/tickets/{ticket_id}", json={"status": "closed"}).status_code == 422
    assert client.patch(f"/api/tickets/{ticket_id}", json={"assignee": ""}).status_code == 422
    assert client.patch("/api/tickets/TK-9999", json={"status": "resolved"}).status_code == 404
    assert client.patch(f"/api/tickets/{ticket_id}", json={"unknown": 1}).status_code == 422


def test_comments_are_persisted_counted_and_timestamped(client: TestClient) -> None:
    created = make_ticket(client)
    ticket_id = created["id"]
    before = created["updated_at"]
    response = client.post(
        f"/api/tickets/{ticket_id}/comments",
        json={"author": "陈予安", "body": "补充：Edge 和 Chrome 都可以复现，附上截图见附件。"},
    )
    assert response.status_code == 201
    comment = response.json()
    assert comment["ticket_id"] == ticket_id
    assert comment["author"] == "陈予安"
    assert "附上截图" in comment["body"]

    detail = client.get(f"/api/tickets/{ticket_id}").json()
    assert detail["comment_count"] == 1
    assert detail["comments"][-1]["id"] == comment["id"]
    assert detail["updated_at"] >= before

    second = client.post(f"/api/tickets/{ticket_id}/comments", json={"body": "第二条进展：已定位到导出接口超时。"})
    assert second.status_code == 201
    assert second.json()["author"] == "陈予安"
    assert client.get(f"/api/tickets/{ticket_id}").json()["comment_count"] == 2

    assert client.post(f"/api/tickets/{ticket_id}/comments", json={"body": "   "}).status_code == 422
    assert client.post(f"/api/tickets/{ticket_id}/comments", json={"body": "字" * 501}).status_code == 422
    assert client.post("/api/tickets/TK-9999/comments", json={"body": "找不到工单"}).status_code == 404


def test_stats_counts_sla_and_distributions(client: TestClient) -> None:
    response = client.get("/api/stats")
    assert response.status_code == 200
    stats = response.json()
    assert stats["total"] == 10
    assert stats["open"] == 3
    assert stats["in_progress"] == 3
    assert stats["resolved"] == 4
    assert stats["urgent_open"] == 2
    assert stats["sla_rate"] == 75.0
    assert stats["by_priority"] == {"low": 1, "medium": 4, "high": 3, "urgent": 2}
    assert stats["by_category"] == {"account": 3, "hardware": 2, "network": 4, "software": 1, "other": 0}
    assert sum(stats["by_priority"].values()) == stats["total"]
    assert sum(stats["by_category"].values()) == stats["total"]
    assert 0 <= stats["resolved_today"] <= stats["resolved"]


def test_stats_follow_a_new_ticket_through_to_resolution(client: TestClient) -> None:
    before = client.get("/api/stats").json()
    created = make_ticket(client, priority="urgent")
    after_create = client.get("/api/stats").json()
    assert after_create["total"] == before["total"] + 1
    assert after_create["open"] == before["open"] + 1
    assert after_create["urgent_open"] == before["urgent_open"] + 1
    assert after_create["by_priority"]["urgent"] == before["by_priority"]["urgent"] + 1

    client.patch(f"/api/tickets/{created['id']}", json={"status": "resolved"})
    after_resolve = client.get("/api/stats").json()
    assert after_resolve["open"] == after_create["open"] - 1
    assert after_resolve["resolved"] == after_create["resolved"] + 1
    assert after_resolve["urgent_open"] == after_create["urgent_open"] - 1
    assert after_resolve["resolved_today"] == after_create["resolved_today"] + 1
    assert after_resolve["sla_rate"] == 80.0


def test_openapi_and_swagger_docs_are_available(client: TestClient) -> None:
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    assert "/api/health" in paths
    assert "/api/tickets" in paths
    assert "/api/tickets/{ticket_id}" in paths
    assert "/api/stats" in paths
    assert client.get("/api/docs").status_code == 200

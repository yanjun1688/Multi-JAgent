"""Business acceptance scenarios traced to requirements AC-001 … AC-008."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def new_client(db_path) -> TestClient:
    return TestClient(create_app(db_path))


def test_ac_001_overview_metrics_reflect_current_queue(tmp_path) -> None:
    with new_client(tmp_path / "ac001.db") as client:
        stats = client.get("/api/stats").json()
        tickets = client.get("/api/tickets").json()
        assert stats["total"] == len(tickets) == 10
        assert stats["open"] == sum(1 for t in tickets if t["status"] == "open")
        assert stats["in_progress"] == sum(1 for t in tickets if t["status"] == "in_progress")
        assert stats["resolved"] == sum(1 for t in tickets if t["status"] == "resolved")
        assert stats["urgent_open"] == sum(
            1 for t in tickets if t["priority"] == "urgent" and t["status"] != "resolved"
        )


def test_ac_002_search_and_filters_can_be_combined_and_cleared(tmp_path) -> None:
    with new_client(tmp_path / "ac002.db") as client:
        combined = client.get("/api/tickets", params={"status": "open", "priority": "high", "q": "掉线"}).json()
        assert [t["id"] for t in combined] == ["TK-1040"]
        no_match = client.get("/api/tickets", params={"status": "resolved", "q": "掉线"}).json()
        assert no_match == []
        cleared = client.get("/api/tickets").json()
        assert len(cleared) == 10


def test_ac_003_employee_submission_appears_at_top_of_its_priority_band(tmp_path) -> None:
    with new_client(tmp_path / "ac003.db") as client:
        created = client.post(
            "/api/tickets",
            json={
                "title": "新工单：设计素材库无法上传",
                "description": "上传 PSD 文件时一直停在 0%，小于 1MB 的文件也一样，影响项目交付。",
                "priority": "high",
                "category": "software",
                "requester": "陈予安",
            },
        )
        assert created.status_code == 201
        ticket = created.json()
        listed = client.get("/api/tickets", params={"status": "open"}).json()
        open_ids = [t["id"] for t in listed]
        assert open_ids[0] == "TK-1042"  # existing urgent stays first
        assert open_ids.index(ticket["id"]) < open_ids.index("TK-1040")  # newer high ticket first
        assert client.get(f"/api/tickets/{ticket['id']}").json()["description"].startswith("上传 PSD")


def test_ac_004_ticket_moves_through_lifecycle_and_can_be_reopened(tmp_path) -> None:
    db = tmp_path / "ac004.db"
    with new_client(db) as client:
        ticket_id = client.post(
            "/api/tickets",
            json={
                "title": "新工单：会议平板无法投屏",
                "description": "五楼会议室会议平板搜索不到笔记本的无线投屏信号，重启设备后仍然存在。",
                "priority": "medium",
                "category": "hardware",
            },
        ).json()["id"]
        assert client.patch(f"/api/tickets/{ticket_id}", json={"status": "in_progress"}).json()["resolved_at"] is None
        resolved = client.patch(f"/api/tickets/{ticket_id}", json={"status": "resolved"}).json()
        assert resolved["status"] == "resolved"
        assert resolved["resolved_at"] is not None
        reopened = client.patch(f"/api/tickets/{ticket_id}", json={"status": "open"}).json()
        assert reopened["status"] == "open"
        assert reopened["resolved_at"] is None


def test_ac_005_collaboration_comments_are_visible_to_the_next_reader(tmp_path) -> None:
    db = tmp_path / "ac005.db"
    with new_client(db) as client:
        ticket_id = client.post(
            "/api/tickets",
            json={
                "title": "新工单：报销系统打印格式错位",
                "description": "打印报销单时金额列跑到第二页，使用系统默认打印机和 PDF 打印都会出现。",
                "priority": "low",
                "category": "software",
            },
        ).json()["id"]
        assert client.post(f"/api/tickets/{ticket_id}/comments", json={"body": "已附上报销单截图。"}).status_code == 201
        assert client.post(f"/api/tickets/{ticket_id}/comments", json={"body": "已调整打印模板，请重新尝试。"}).status_code == 201
    with new_client(db) as client:
        detail = client.get(f"/api/tickets/{ticket_id}").json()
        assert detail["comment_count"] == 2
        assert [comment["body"] for comment in detail["comments"]] == ["已附上报销单截图。", "已调整打印模板，请重新尝试。"]


def test_ac_006_sla_is_measured_against_priority_targets(tmp_path) -> None:
    with new_client(tmp_path / "ac006.db") as client:
        stats = client.get("/api/stats").json()
        assert stats["sla_rate"] == 75.0
        ticket_id = client.post(
            "/api/tickets",
            json={
                "title": "新工单：紧急恢复被锁定的账号",
                "description": "外出同事的域账号被锁定，无法登录审批系统，需要在今天下午前恢复。",
                "priority": "urgent",
                "category": "account",
            },
        ).json()["id"]
        client.patch(f"/api/tickets/{ticket_id}", json={"status": "resolved"})
        updated = client.get("/api/stats").json()
        assert updated["sla_rate"] == 80.0
        assert updated["resolved"] == 5


def test_ac_007_interface_exposes_accessible_responsive_contract(tmp_path) -> None:
    with new_client(tmp_path / "ac007.db") as client:
        html = client.get("/").text
        javascript = client.get("/static/app.js").text
        stylesheet = client.get("/static/styles.css").text
        assert '<html lang="zh-CN">' in html
        assert 'class="skip-link"' in html
        assert 'id="app"' in html
        assert "escapeHtml" in javascript
        assert 'role="dialog"' in javascript
        assert "aria-modal" in javascript
        assert "event.key !== 'Escape'" in javascript
        assert "@media" in stylesheet
        assert "prefers-reduced-motion" in stylesheet
        assert ":focus-visible" in stylesheet


def test_ac_008_data_survives_an_application_restart_without_reseeding(tmp_path) -> None:
    db = tmp_path / "ac008.db"
    with new_client(db) as client:
        created = client.post(
            "/api/tickets",
            json={
                "title": "新工单：共享打印机需要添加新驱动",
                "description": "财务部新采购的打印设备需要统一安装驱动，请协助在部门电脑上部署。",
                "priority": "medium",
                "category": "hardware",
                "assignee": "林哲",
            },
        ).json()
        assert created["id"] == "TK-1043"
        client.patch(f"/api/tickets/{created['id']}", json={"status": "in_progress"})

    with new_client(db) as client:
        tickets = client.get("/api/tickets").json()
        assert len(tickets) == 11
        persisted = client.get("/api/tickets/TK-1043").json()
        assert persisted["status"] == "in_progress"
        assert persisted["assignee"] == "林哲"
        assert persisted["title"] == "新工单：共享打印机需要添加新驱动"
        stats = client.get("/api/stats").json()
        assert stats["total"] == 11
        assert stats["open"] == 3
        assert stats["in_progress"] == 4

"""Static frontend contract checks that run without a browser toolchain."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "deskflow-ui.db")
    with TestClient(app) as test_client:
        yield test_client


def test_index_serves_the_application_shell(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    html = response.text
    assert '<!doctype html>' in html.lower()
    assert '<html lang="zh-CN">' in html
    assert 'id="app"' in html
    assert 'data-app="deskflow"' in html
    assert '/static/styles.css' in html
    assert '/static/app.js' in html
    assert 'id="toast-region"' in html
    assert "aria-live=\"polite\"" in html
    assert "noscript" in html


def test_static_assets_are_served_with_correct_content_types(client: TestClient) -> None:
    javascript = client.get("/static/app.js")
    assert javascript.status_code == 200
    assert "javascript" in javascript.headers["content-type"]
    assert len(javascript.text) > 20_000

    stylesheet = client.get("/static/styles.css")
    assert stylesheet.status_code == 200
    assert "text/css" in stylesheet.headers["content-type"]
    assert len(stylesheet.text) > 20_000


def test_frontend_uses_real_api_endpoints_and_escapes_untrusted_text(client: TestClient) -> None:
    javascript = client.get("/static/app.js").text
    for endpoint in ("/tickets", "/stats", "/comments", "/health"):
        assert endpoint in javascript
    assert "function escapeHtml(value)" in javascript
    assert "escapeHtml(ticket.title)" in javascript
    assert "escapeMultiline(ticket.description)" in javascript
    assert "escapeMultiline(comment.body)" in javascript
    assert "innerHTML = renderTicketResults" in javascript or "innerHTML = renderTicketResults()" in javascript
    assert "fetch(`${API_ROOT}${path}`" in javascript
    assert "error.message" in javascript


def test_frontend_has_dialog_keyboard_and_overlay_contracts(client: TestClient) -> None:
    javascript = client.get("/static/app.js").text
    assert 'role="dialog"' in javascript
    assert 'aria-modal="true"' in javascript
    assert "event.key !== 'Escape'" in javascript
    assert "closeCreateModal" in javascript
    assert "closeTicket" in javascript
    assert "hashchange" in javascript
    assert "#/tickets?scope=mine" in javascript


def test_styles_define_focus_motion_and_responsive_rules(client: TestClient) -> None:
    stylesheet = client.get("/static/styles.css").text
    assert ":focus-visible" in stylesheet
    assert ".sr-only" in stylesheet
    assert "prefers-reduced-motion" in stylesheet
    assert "@media (max-width: 1080px)" in stylesheet
    assert "@media (max-width: 620px)" in stylesheet
    assert "--forest:" in stylesheet
    assert "--lime:" in stylesheet
    assert "overflow-x: auto" in stylesheet


def test_application_is_self_contained_for_offline_use(client: TestClient) -> None:
    html = client.get("/").text
    javascript = client.get("/static/app.js").text
    stylesheet = client.get("/static/styles.css").text
    combined = f"{html}\n{stylesheet}"
    assert not re.search(r'<script[^>]+src="https?://', html, re.IGNORECASE)
    assert not re.search(r'<link[^>]+href="https?://', html, re.IGNORECASE)
    assert "cdn." not in combined.lower()
    assert "unpkg" not in combined.lower()
    assert "jsdelivr" not in combined.lower()
    assert "http://" not in javascript
    assert "https://" not in javascript


def test_ui_copy_and_brand_are_present(client: TestClient) -> None:
    html = client.get("/").text
    javascript = client.get("/static/app.js").text
    assert "DeskFlow" in html
    assert "内部 IT 服务台" in html
    for label in ("总览", "全部工单", "我的请求", "新建工单", "处理进度", "评论与进展"):
        assert label in javascript
    for status in ("待处理", "处理中", "已解决"):
        assert status in javascript
    for category in ("账号与权限", "设备与硬件", "网络与连接", "软件与应用"):
        assert category in javascript


def test_api_404_is_json_even_when_ui_routes_exist(client: TestClient) -> None:
    response = client.get("/api/tickets/TK-0000")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "工单不存在"}

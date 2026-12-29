"""DeskFlow QA 公共测试设施。

约束（requirements.json NFR-004 / RISK-06、contracts.md §5）：
- 每个用例使用 tmp_path 下独立 SQLite 文件，绝不共享上一个用例的库；
- 需要账号时使用 create_app(db, seed=True) 的 5 个演示账号（口令 deskflow123）；
- SLA 场景通过直接回填 tickets 的 created_at / sla_response_due / sla_resolve_due 精确构造。
"""
from __future__ import annotations

import contextlib
import sqlite3
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import DEMO_PASSWORD, SLA_TARGET_HOURS, iso, parse_iso, utcnow
from app.main import create_app

EMPLOYEE = "zhang.min"    # 张敏，员工
EMPLOYEE2 = "zhao.lei"    # 赵磊，员工（用于越权场景）
AGENT = "li.wei"          # 李伟，支持工程师
AGENT2 = "wang.fang"      # 王芳，支持工程师
MANAGER = "chen.jing"     # 陈静，负责人

SAMPLE_DESC = "这是用于自动化测试的工单描述文本，长度满足最少十个字符的要求。"
CATEGORIES = ("账号与权限", "硬件", "网络与 VPN", "软件与许可", "邮箱与协作", "其他")


@pytest.fixture
def db_file(tmp_path):
    """独立 SQLite 文件（首次访问时由 create_app 自动建库）。"""
    return tmp_path / "deskflow_test.db"


@pytest.fixture
def app(db_file):
    return create_app(db_file)


@pytest.fixture
def api(app):
    """匿名客户端（静态资源、健康检查、未登录 401 场景）。"""
    with TestClient(app) as client:
        yield client


@pytest.fixture
def clients(db_file):
    """按角色登录的客户端工厂：clients(EMPLOYEE) / clients(AGENT) / clients() 匿名。"""
    stack = contextlib.ExitStack()

    def _make(username: str | None = None) -> TestClient:
        client = stack.enter_context(TestClient(create_app(db_file)))
        if username:
            login(client, username)
        return client

    yield _make
    stack.close()


# ---------------------------------------------------------------- 通用断言助手
def ok(resp, expect: tuple[int, ...] = (200, 201)) -> Any:
    assert resp.status_code in expect, f"期望 {expect} 实际 {resp.status_code}: {resp.text[:400]}"
    return resp.json() if resp.content else {}


def login(client: TestClient, username: str, password: str = DEMO_PASSWORD, expect: int = 200):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == expect, f"登录 {username} 期望 {expect} 实际 {resp.status_code}: {resp.text[:300]}"
    return resp


def user_of(payload: dict) -> dict:
    return payload.get("user", payload) if isinstance(payload, dict) else payload


def ticket_of(payload: dict) -> dict:
    if isinstance(payload, dict) and isinstance(payload.get("ticket"), dict):
        return payload["ticket"]
    return payload


def items_of(payload) -> list:
    if isinstance(payload, list):
        return payload
    if "items" in payload:
        return payload["items"]
    return payload.get("tickets", [])


def users_of(payload) -> list:
    return items_of(payload)


def create_ticket(client: TestClient, *, title: str = "VPN 无法连接内网",
                  description: str = SAMPLE_DESC, category: str = "网络与 VPN",
                  priority: str = "medium", expect: int = 201) -> dict:
    resp = client.post("/api/tickets", json={
        "title": title, "description": description, "category": category, "priority": priority,
    })
    assert resp.status_code == expect, f"创建工单期望 {expect} 实际 {resp.status_code}: {resp.text[:400]}"
    return ticket_of(resp.json())


def detail_of(client: TestClient, code: str, expect: int = 200) -> dict:
    resp = client.get(f"/api/tickets/{code}")
    assert resp.status_code == expect, f"详情 {code} 期望 {expect} 实际 {resp.status_code}: {resp.text[:300]}"
    return resp.json()


def list_tickets(client: TestClient, **params) -> tuple[list, dict]:
    resp = client.get("/api/tickets", params=params)
    assert resp.status_code == 200, f"列表 {params} 失败: {resp.status_code} {resp.text[:300]}"
    payload = resp.json()
    return items_of(payload), payload


def backdate_ticket(db_path, code: str, *, priority: str, created_ago_hours: float) -> None:
    """把工单的创建时间与两个 SLA 截止时间回填到过去（hours 可为小数）。"""
    created = utcnow() - timedelta(hours=created_ago_hours)
    response_hours, resolve_hours = SLA_TARGET_HOURS[priority]
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    try:
        conn.execute(
            "UPDATE tickets SET created_at = ?, sla_response_due = ?, sla_resolve_due = ? WHERE code = ?",
            (iso(created), iso(created + timedelta(hours=response_hours)),
             iso(created + timedelta(hours=resolve_hours)), code),
        )
        conn.commit()
    finally:
        conn.close()


def plus_hours(iso_text: str, hours: int) -> str:
    return iso(parse_iso(iso_text) + timedelta(hours=hours))

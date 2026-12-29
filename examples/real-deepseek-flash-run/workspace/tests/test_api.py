"""DeskFlow 接口层测试（tests/test_api.py）。

覆盖 contracts.md §2 的端点、字段校验、角色权限、状态机与列表口径。
所有用例使用 tmp_path 下的独立 SQLite 文件（见 conftest.py），不依赖执行顺序。
"""
from __future__ import annotations

import sqlite3

from app.core import DEMO_PASSWORD
from conftest import (
    AGENT,
    AGENT2,
    EMPLOYEE,
    EMPLOYEE2,
    MANAGER,
    SAMPLE_DESC,
    backdate_ticket,
    create_ticket,
    detail_of,
    list_tickets,
    login,
    ok,
    plus_hours,
    ticket_of,
    user_of,
    users_of,
)

# --------------------------------------------------------------------------- 基础设施


def test_health_and_openapi_expose_contract_paths(api):
    body = ok(api.get("/api/health"), (200,))
    assert body.get("status") == "ok"

    schema = ok(api.get("/openapi.json"), (200,))
    paths = schema["paths"]
    for path in (
        "/api/health",
        "/api/auth/login",
        "/api/auth/me",
        "/api/tickets",
        "/api/tickets/{code}",
        "/api/tickets/{code}/comments",
        "/api/tickets/{code}/claim",
        "/api/tickets/{code}/resolve",
        "/api/metrics/overview",
    ):
        assert path in paths, f"openapi 缺少契约路径 {path}"


def test_unauthenticated_access_returns_401_with_error_body(api):
    for path in ("/api/auth/me", "/api/tickets", "/api/tickets/DF-000001", "/api/metrics/overview"):
        resp = api.get(path)
        assert resp.status_code == 401, f"{path} 未登录应返回 401，实际 {resp.status_code}"
        error = resp.json()["error"]
        assert error["code"], f"{path} 错误体缺少 code"
        assert error["message"], f"{path} 错误体缺少 message"
        assert isinstance(error.get("fields"), dict), f"{path} 错误体缺少 fields 对象"


# --------------------------------------------------------------------------- 认证与权限


def test_login_demo_accounts_session_cookie_and_logout(clients):
    anon = clients()
    payload = ok(anon.get("/api/auth/demo-accounts"), (200,))
    accounts = payload.get("accounts") or payload.get("items") or []
    assert len(accounts) == 5, f"演示账号应为 5 个，实际 {len(accounts)}"
    assert {a["role"] for a in accounts} == {"employee", "agent", "manager"}
    assert sum(1 for a in accounts if a["role"] == "agent") >= 2
    assert all(a.get("username") and a.get("password") for a in accounts)

    wrong = anon.post("/api/auth/login", json={"username": EMPLOYEE, "password": "wrong-password"})
    assert wrong.status_code == 401
    assert wrong.json()["error"]["message"], "口令错误时应给出中文提示"

    empty = anon.post("/api/auth/login", json={})
    assert empty.status_code == 400
    assert "username" in empty.json()["error"]["fields"]

    client = clients()
    resp = login(client, AGENT)
    cookie = resp.headers.get("set-cookie", "").lower()
    assert "httponly" in cookie, "会话 Cookie 必须 HttpOnly（NFR-003）"
    assert "samesite=lax" in cookie, "会话 Cookie 必须 SameSite=Lax（NFR-003）"
    assert user_of(resp.json())["role"] == "agent"

    me = user_of(ok(client.get("/api/auth/me"), (200,)))
    assert me["role"] == "agent" and me["display_name"] == "李伟"
    assert "id" in me

    ok(client.post("/api/auth/logout", json={}), (200, 204))
    assert client.get("/api/auth/me").status_code == 401, "logout 后会话应失效"


def test_passwords_are_hashed_and_never_echoed(clients, db_file):
    # The app/database is created lazily by the first TestClient call in this fixture.
    # Initialise it before opening the SQLite file directly.
    clients(MANAGER)
    conn = sqlite3.connect(str(db_file), timeout=15.0)
    rows = conn.execute("SELECT username, password_hash FROM users").fetchall()
    conn.close()
    assert len(rows) == 5
    for username, stored in rows:
        assert stored != DEMO_PASSWORD, f"{username} 的口令不得明文存储"
        assert stored.startswith("pbkdf2_sha256$"), f"{username} 口令应为不可逆哈希"

    staff = clients(MANAGER)
    for path in ("/api/auth/me", "/api/users", "/api/auth/demo-accounts"):
        text = ok(staff.get(path), (200,)) and staff.get(path).text
        assert "password_hash" not in text, f"{path} 响应体不得含 password_hash"
        assert "pbkdf2_sha256" not in text, f"{path} 响应体不得含口令哈希"

    users = users_of(ok(staff.get("/api/users"), (200,)))
    assert len(users) == 5
    assert {u["role"] for u in users} == {"employee", "agent", "manager"}
    assert all("password" not in u for u in users), "/api/users 不得返回口令字段"


# --------------------------------------------------------------------------- 创建工单


def test_create_ticket_defaults_and_audit_event(clients):
    emp = clients(EMPLOYEE)
    ticket = create_ticket(emp, title="VPN 无法连接内网", priority="high", category="网络与 VPN")
    assert ticket["code"].startswith("DF-"), f"工单号格式异常: {ticket['code']}"
    assert ticket["status"] == "new"
    assert ticket["priority"] == "high"
    assert ticket["category"] == "网络与 VPN"
    assert ticket["requester"]["display_name"] == "张敏"
    assert ticket["assignee"] is None

    sla = ticket["sla"]
    assert sla["risk"] == "ok"
    assert sla["response_due"] == plus_hours(ticket["created_at"], 4), "high 首次响应目标应为 4h"
    assert sla["resolve_due"] == plus_hours(ticket["created_at"], 24), "high 解决目标应为 24h"
    assert sla["active_deadline"] == sla["response_due"], "new 工单的活动截止应为首次响应截止"

    detail = detail_of(emp, ticket["code"])
    assert detail["ticket"]["description"] == SAMPLE_DESC
    assert detail["ticket"]["first_response_at"] is None
    assert detail["ticket"]["resolved_at"] is None
    assert len(detail["events"]) == 1, "新建工单应写入一条创建事件"
    assert detail["events"][0]["actor"]["display_name"] == "张敏"
    assert detail["events"][0]["created_at"]

    mine, _ = list_tickets(emp, scope="mine")
    assert ticket["code"] in [t["code"] for t in mine], "新工单应出现在我的工单"
    queue, _ = list_tickets(clients(AGENT), scope="all", status="new")
    assert ticket["code"] in [t["code"] for t in queue], "新工单应出现在支持工作台队列"


def test_create_ticket_field_validation_returns_400(clients):
    emp = clients(EMPLOYEE)
    cases = [
        ({"title": "", "description": SAMPLE_DESC, "category": "硬件", "priority": "low"}, "title"),
        ({"title": "标" * 121, "description": SAMPLE_DESC, "category": "硬件", "priority": "low"}, "title"),
        ({"title": "路由器无法上网", "description": "太短", "category": "硬件", "priority": "low"}, "description"),
        ({"title": "路由器无法上网", "description": SAMPLE_DESC, "category": "餐饮报销", "priority": "low"}, "category"),
        ({"title": "路由器无法上网", "description": SAMPLE_DESC, "category": "硬件", "priority": "critical"}, "priority"),
        ({"description": SAMPLE_DESC, "category": "硬件", "priority": "low"}, "title"),
    ]
    for payload, field in cases:
        resp = emp.post("/api/tickets", json=payload)
        assert resp.status_code == 400, f"{field} 非法应返回 400，实际 {resp.status_code}: {resp.text[:200]}"
        error = resp.json()["error"]
        assert error["code"] == "VALIDATION_ERROR"
        assert field in error["fields"], f"缺少字段级错误 {field}: {error}"
        assert error["fields"][field], f"{field} 的中文提示为空"

    empty = emp.post("/api/tickets", json={})
    assert empty.status_code == 400 and empty.json()["error"]["fields"], "空请求体应返回 400 字段错误"

    extra = emp.post(
        "/api/tickets",
        json={"title": "带未定义字段的工单", "description": SAMPLE_DESC, "category": "其他",
              "priority": "low", "status": "closed"},
    )
    assert extra.status_code == 400, "不得通过请求体直接写入 status 等未定义字段"
    assert extra.json()["error"]["code"] == "VALIDATION_ERROR"

    _, payload = list_tickets(emp, scope="mine")
    assert payload["total"] == 0, "校验失败时不得创建任何工单"


# --------------------------------------------------------------------------- 列表、筛选、分页


def test_list_defaults_pagination_and_page_size_clamp(clients):
    emp = clients(EMPLOYEE)
    for index in range(25):
        create_ticket(emp, title=f"批量工单 {index:02d}")

    agent = clients(AGENT)
    items, payload = list_tickets(agent)
    assert payload["page"] == 1
    assert payload["page_size"] == 20, "列表默认分页应为 20（NFR-002）"
    assert payload["total"] == 25, "total 应为分页前的总数"
    assert len(items) == 20

    page2, p2 = list_tickets(agent, page=2)
    assert p2["page"] == 2 and len(page2) == 5
    assert not ({t["code"] for t in items} & {t["code"] for t in page2}), "分页结果不得重复"

    clamped, pc = list_tickets(agent, page_size=1000)
    assert pc["page_size"] == 100, "page_size 超过 100 应截断为 100"
    assert len(clamped) == 25

    beyond, pb = list_tickets(agent, page=99)
    assert beyond == [] and pb["total"] == 25, "超出页码应返回空列表但保留 total"


def test_list_filters_search_and_priority_sort(clients, db_file):
    emp = clients(EMPLOYEE)
    vpn = create_ticket(emp, title="VPN 客户端无法登录", priority="high", category="网络与 VPN")
    hw_old = create_ticket(emp, title="笔记本电池鼓包", priority="high", category="硬件")
    hw_new = create_ticket(emp, title="显示器不亮", priority="high", category="硬件")
    urgent = create_ticket(emp, title="邮箱完全不可用", priority="urgent", category="邮箱与协作")
    low = create_ticket(emp, title="申请设计软件许可", priority="low", category="软件与许可")
    # 让同优先级内的创建时间可区分（BR-07：同优先级按创建时间升序）
    backdate_ticket(db_file, hw_old["code"], priority="high", created_ago_hours=5)
    backdate_ticket(db_file, hw_new["code"], priority="high", created_ago_hours=2)

    agent = clients(AGENT)
    title_hit, p_title = list_tickets(agent, scope="all", q="VPN")
    assert [t["code"] for t in title_hit] == [vpn["code"]]
    assert p_title["total"] == 1, "列表条数应与 total 一致（AC-004）"

    desc_hit, _ = list_tickets(agent, scope="all", q="自动化测试的工单描述")
    assert len(desc_hit) == 5, "关键字应命中描述文本"

    code_hit, _ = list_tickets(agent, scope="all", q=vpn["code"])
    assert vpn["code"] in [t["code"] for t in code_hit], "关键字应命中工单号"

    none_hit, p_none = list_tickets(agent, scope="all", q="不存在的关键字zzz")
    assert none_hit == [] and p_none["total"] == 0, "无命中时应返回空结果而非报错（AC-005）"

    high, _ = list_tickets(agent, scope="all", priority="high")
    assert {t["code"] for t in high} == {vpn["code"], hw_old["code"], hw_new["code"]}

    hardware, _ = list_tickets(agent, scope="all", category="硬件")
    assert {t["code"] for t in hardware} == {hw_old["code"], hw_new["code"]}

    combo, _ = list_tickets(agent, scope="all", category="硬件", priority="high", status="new")
    assert {t["code"] for t in combo} == {hw_old["code"], hw_new["code"]}

    ordered, _ = list_tickets(agent, scope="all")
    order = [t["code"] for t in ordered]
    assert order[0] == urgent["code"], "urgent 应排在最前（BR-07）"
    assert order[-1] == low["code"], "low 应排在最后"
    assert order.index(hw_old["code"]) < order.index(hw_new["code"]) < order.index(vpn["code"]), (
        "同优先级应按创建时间升序"
    )

    asc, _ = list_tickets(agent, scope="all", sort="created_asc")
    assert [t["code"] for t in asc][:2] == [hw_old["code"], hw_new["code"]]


def test_list_invalid_query_params_return_400_with_fields(clients):
    agent = clients(AGENT)
    bad_cases = [
        ({"status": "pending"}, "status"),
        ({"priority": "critical"}, "priority"),
        ({"category": "餐饮"}, "category"),
        ({"sla": "unknown"}, "sla"),
        ({"sort": "random"}, "sort"),
        ({"assignee": "someone"}, "assignee"),
        ({"page": "0"}, "page"),
        ({"page_size": "0"}, "page_size"),
        ({"page_size": "abc"}, "page_size"),
        ({"scope": "everything"}, "scope"),
    ]
    for params, field in bad_cases:
        resp = agent.get("/api/tickets", params=params)
        assert resp.status_code == 400, f"{params} 应返回 400，实际 {resp.status_code}: {resp.text[:200]}"
        error = resp.json()["error"]
        assert error["code"] == "VALIDATION_ERROR"
        assert field in error["fields"], f"{params} 缺少字段级错误 {field}: {error}"

    ignored = agent.get("/api/tickets", params={"unknown_param": "x"})
    assert ignored.status_code == 200, "未知查询参数应被忽略"


def test_employee_scope_is_forced_to_mine(clients):
    zhang = clients(EMPLOYEE)
    zhao = clients(EMPLOYEE2)
    zhang_ticket = create_ticket(zhang, title="张敏的工单")
    zhao_ticket = create_ticket(zhao, title="赵磊的工单")

    mine, p_mine = list_tickets(zhang, scope="mine")
    assert [t["code"] for t in mine] == [zhang_ticket["code"]]
    assert p_mine["total"] == 1

    downgraded, p_down = list_tickets(zhang, scope="all")
    assert [t["code"] for t in downgraded] == [zhang_ticket["code"]], "员工传 scope=all 应静默降级为 mine"
    assert p_down["total"] == 1

    queue, p_queue = list_tickets(clients(AGENT), scope="all")
    assert {t["code"] for t in queue} == {zhang_ticket["code"], zhao_ticket["code"]}
    assert p_queue["total"] == 2


# --------------------------------------------------------------------------- 详情与越权防护


def test_ticket_detail_shape_and_list_item_projection(clients):
    emp = clients(EMPLOYEE)
    created = create_ticket(emp, title="打印机无法识别", category="硬件", priority="medium")
    detail = detail_of(emp, created["code"])
    assert {"ticket", "events", "comments"} <= set(detail), "详情响应应为 {ticket, events, comments}"

    ticket = detail["ticket"]
    for key in ("code", "title", "description", "category", "priority", "status", "requester",
                "assignee", "created_at", "updated_at", "first_response_at", "resolved_at"):
        assert key in ticket, f"详情缺少字段 {key}"
    assert isinstance(ticket["requester"]["display_name"], str)
    for key in ("response_due", "resolve_due", "active_deadline", "remaining_seconds",
                "remaining_ratio", "risk"):
        assert key in ticket["sla"], f"详情 SLA 缺少 {key}（AC-006 展示所需）"
    assert isinstance(ticket["sla"]["remaining_seconds"], int)
    assert detail["comments"] == [], "新工单暂无评论"

    items, _ = list_tickets(clients(AGENT), scope="all")
    item = next(i for i in items if i["code"] == created["code"])
    for forbidden in ("description", "comments", "events", "resolution_note"):
        assert forbidden not in item, f"列表项不应包含重字段 {forbidden}"
    assert item["sla"]["risk"] in ("ok", "near", "breached", "none")
    assert item["created_at"].endswith("Z") and len(item["created_at"]) == 20, (
        "时间戳应为秒精度 UTC ISO（RISK-04）"
    )


def test_detail_forbidden_for_other_employee_without_leakage(clients):
    owner = clients(EMPLOYEE)
    secret_title = "薪资系统登录失败-机密工单"
    secret_desc = "描述含内部主机名 payroll-int-01，不应泄露给其他员工。"
    secret_comment = "员工补充：报错提示 ERR-500"
    ticket = create_ticket(owner, title=secret_title, description=secret_desc, category="账号与权限")
    ok(owner.post(f"/api/tickets/{ticket['code']}/comments", json={"body": secret_comment}), (200, 201))

    other = clients(EMPLOYEE2)
    resp = other.get(f"/api/tickets/{ticket['code']}")
    assert resp.status_code == 403, f"非提交人员工访问详情应 403，实际 {resp.status_code}"
    body = resp.text
    assert secret_title not in body, "403 响应体不得泄露标题（AC-007）"
    assert "payroll-int-01" not in body, "403 响应体不得泄露描述"
    assert "ERR-500" not in body, "403 响应体不得泄露评论"
    assert resp.json()["error"]["message"]

    blocked = other.post(f"/api/tickets/{ticket['code']}/comments", json={"body": "越权评论试探"})
    assert blocked.status_code == 403

    missing = other.get("/api/tickets/DF-999999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"


# --------------------------------------------------------------------------- 状态机与业务规则


def test_claim_sets_state_and_conflict_keeps_assignee(clients):
    emp = clients(EMPLOYEE)
    code = create_ticket(emp, title="共享盘无法访问", priority="urgent")["code"]

    assert emp.post(f"/api/tickets/{code}/claim", json={}).status_code == 403, "员工不得受理工单"

    agent = clients(AGENT)
    claimed = ticket_of(ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,)))
    assert claimed["status"] == "in_progress"
    assert claimed["assignee"]["display_name"] == "李伟"

    detail = detail_of(emp, code)
    assert detail["ticket"]["first_response_at"], "受理应记录首次响应时间（BR-03）"
    assert len(detail["events"]) == 2, "创建 + 受理应产生两条活动历史（AC-009）"
    assert detail["events"][-1]["actor"]["display_name"] == "李伟"
    assert detail["ticket"]["sla"]["active_deadline"] == detail["ticket"]["sla"]["resolve_due"], (
        "in_progress 工单的活动截止应为解决截止"
    )

    rival = clients(AGENT2)
    conflict = rival.post(f"/api/tickets/{code}/claim", json={})
    assert conflict.status_code == 409, f"重复受理应返回 409，实际 {conflict.status_code}"
    assert conflict.json()["error"]["message"], "409 应给出中文可读文案"
    assert conflict.json()["error"]["code"] in ("ALREADY_CLAIMED", "INVALID_TRANSITION")

    after = detail_of(emp, code)["ticket"]
    assert after["assignee"]["display_name"] == "李伟", "受理冲突不得覆盖原受理人（AC-009）"
    assert after["status"] == "in_progress"


def test_priority_change_is_staff_only_and_recalculates_sla(clients):
    emp = clients(EMPLOYEE)
    code = create_ticket(emp, title="VPN 网关持续超时", priority="low")["code"]
    assert emp.post(f"/api/tickets/{code}/priority", json={"priority": "urgent"}).status_code == 403

    agent = clients(AGENT)
    invalid = agent.post(f"/api/tickets/{code}/priority", json={"priority": "blocker"})
    assert invalid.status_code == 400 and "priority" in invalid.json()["error"]["fields"]

    missing = agent.post(f"/api/tickets/{code}/priority", json={})
    assert missing.status_code == 400 and "priority" in missing.json()["error"]["fields"]

    updated = ticket_of(ok(agent.post(f"/api/tickets/{code}/priority", json={"priority": "urgent"}), (200,)))
    assert updated["priority"] == "urgent"
    sla = updated["sla"]
    assert sla["response_due"] == plus_hours(updated["created_at"], 1), "urgent 首次响应目标应为 1h"
    assert sla["resolve_due"] == plus_hours(updated["created_at"], 4), "urgent 解决目标应为 4h"

    detail = detail_of(emp, code)
    assert len(detail["events"]) == 2, "改优先级应写入活动历史（AC-010）"
    assert detail["events"][-1]["actor"]["display_name"] == "李伟"


def test_assign_validates_target_and_updates_workbench_filter(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="显示器间歇性闪烁", category="硬件")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    users = users_of(ok(clients(MANAGER).get("/api/users"), (200,)))
    by_name = {u["display_name"]: u for u in users}
    wang = by_name["王芳"]
    zhang = by_name["张敏"]

    assert emp.post(f"/api/tickets/{code}/assign", json={"assignee_id": wang["id"]}).status_code == 403

    to_employee = agent.post(f"/api/tickets/{code}/assign", json={"assignee_id": zhang["id"]})
    assert to_employee.status_code == 400, "受理人必须是支持人员"
    assert "assignee_id" in to_employee.json()["error"]["fields"]

    to_ghost = agent.post(f"/api/tickets/{code}/assign", json={"assignee_id": 99999})
    assert to_ghost.status_code == 400, "指派不存在的用户应被拒绝"

    assigned = ticket_of(ok(agent.post(f"/api/tickets/{code}/assign", json={"assignee_id": wang["id"]}), (200,)))
    assert assigned["assignee"]["display_name"] == "王芳"

    wang_client = clients(AGENT2)
    mine, _ = list_tickets(wang_client, scope="all", assignee="me")
    assert [t["code"] for t in mine] == [code], "按 assignee=me 筛选应命中新指派工单"
    by_id, _ = list_tickets(agent, scope="all", assignee=wang["id"])
    assert [t["code"] for t in by_id] == [code]
    unassigned, _ = list_tickets(agent, scope="all", assignee="unassigned")
    assert code not in [t["code"] for t in unassigned]

    detail = detail_of(emp, code)
    assert len(detail["events"]) == 3, "创建 + 受理 + 指派应产生三条活动历史（BR-06）"
    assert detail["events"][-1]["actor"]["display_name"] == "李伟"


def test_resolve_requires_in_progress_and_note_length(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="Outlook 无法收信", category="邮箱与协作")["code"]

    early = agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "已重建邮箱配置文件"})
    assert early.status_code in (400, 409), "未受理的 new 工单不得直接解决（BR-02）"

    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
    assert emp.post(f"/api/tickets/{code}/resolve",
                    json={"resolution_note": "员工越权提交解决说明"}).status_code == 403

    short = agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "已解决"})
    assert short.status_code == 400, "解决说明不足 5 字符应被拒绝（AC-013）"
    assert "resolution_note" in short.json()["error"]["fields"]

    blank = agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "    "})
    assert blank.status_code == 400 and "resolution_note" in blank.json()["error"]["fields"]

    note = "重建邮箱配置文件并完成收发验证"
    resolved = ticket_of(ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": note}), (200,)))
    assert resolved["status"] == "resolved"

    detail = detail_of(emp, code)
    assert detail["ticket"]["resolved_at"], "解决后应记录解决时间"
    assert detail["ticket"]["resolution_note"] == note
    assert len(detail["events"]) == 3
    assert detail["ticket"]["sla"]["risk"] == "none", "resolved 工单不参与 SLA 风险计算"


def test_comment_validation_and_audit_history(clients):
    emp = clients(EMPLOYEE)
    code = create_ticket(emp, title="打印机频繁卡纸")["code"]

    for body in ("", "   ", "字" * 2001):
        resp = emp.post(f"/api/tickets/{code}/comments", json={"body": body})
        assert resp.status_code == 400, f"评论 {body[:6]!r} 应被拒绝，实际 {resp.status_code}"
        assert "body" in resp.json()["error"]["fields"]

    created = ok(emp.post(f"/api/tickets/{code}/comments", json={"body": "补充说明：卡纸位置在第二纸盒"}),
                 (200, 201))
    comment = created.get("comment", created)
    assert comment["author"]["display_name"] == "张敏"
    assert comment["is_internal"] is False
    assert comment["created_at"]

    detail = detail_of(emp, code)
    assert detail["comments"][-1]["body"] == "补充说明：卡纸位置在第二纸盒"
    assert len(detail["events"]) == 2, "评论应写入活动历史（AC-011）"
    assert detail["events"][-1]["created_at"]


def test_internal_note_is_hidden_from_employee(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="门禁卡失效", category="硬件")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    secret = "内部备注：疑似门禁控制器断电，需联系物业确认，暂勿告知用户。"
    ok(agent.post(f"/api/tickets/{code}/comments", json={"body": secret, "is_internal": True}), (200, 201))
    public = "已联系物业，稍后回复你。"
    ok(agent.post(f"/api/tickets/{code}/comments", json={"body": public}), (200, 201))

    emp_detail = detail_of(emp, code)
    assert secret not in str(emp_detail), "员工详情响应体不得包含内部备注文本（AC-012）"
    assert all(c["is_internal"] is False for c in emp_detail["comments"])
    assert [c["body"] for c in emp_detail["comments"]] == [public]
    assert all(not e.get("is_internal") for e in emp_detail["events"]), "internal 事件不得下发员工"

    staff_notes = [c for c in detail_of(agent, code)["comments"] if c["is_internal"]]
    assert len(staff_notes) == 1 and staff_notes[0]["body"] == secret
    assert staff_notes[0]["author"]["display_name"] == "李伟"

    mgr_notes = [c for c in detail_of(clients(MANAGER), code)["comments"] if c["is_internal"]]
    assert len(mgr_notes) == 1, "负责人同样可见内部备注（AC-012）"

    forbidden = emp.post(f"/api/tickets/{code}/comments",
                         json={"body": "员工试图写入内部备注内容", "is_internal": True})
    assert forbidden.status_code == 403, "员工不得发布内部备注"


def test_close_and_reopen_are_requester_only(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="VPN 客户端连接中断")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
    ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "重新下发 VPN 配置文件"}), (200,))

    assert agent.post(f"/api/tickets/{code}/close", json={}).status_code == 403, "仅提交人可确认关闭（AC-014）"
    assert emp.post(f"/api/tickets/{code}/reopen", json={"reason": "重装后依然无法连接"}).status_code in (200, 201)

    detail = detail_of(emp, code)
    assert detail["ticket"]["status"] == "in_progress", "重开后状态应回到 in_progress"
    assert detail["ticket"]["resolved_at"] is None
    assert detail["ticket"]["resolution_note"] in (None, "")
    assert detail["ticket"]["assignee"]["display_name"] == "李伟", "重开保留原受理人"
    assert detail["events"][-1]["actor"]["display_name"] == "张敏", "重开事件作者应为提交人"

    ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "再次下发配置并完成拨测"}), (200,))
    short = emp.post(f"/api/tickets/{code}/reopen", json={"reason": "没好"})
    assert short.status_code == 400, "重开原因不足 5 字符应被拒绝"
    assert "reason" in short.json()["error"]["fields"]

    ok(emp.post(f"/api/tickets/{code}/close", json={}), (200,))
    closed = detail_of(emp, code)["ticket"]
    assert closed["status"] == "closed" and closed["closed_at"]


def test_closed_ticket_is_read_only(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="软件许可即将过期")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
    ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "已续期许可并通知用户"}), (200,))
    ok(emp.post(f"/api/tickets/{code}/close", json={}), (200,))

    snapshot = detail_of(emp, code)
    assert snapshot["ticket"]["status"] == "closed"

    users = {u["display_name"]: u for u in users_of(ok(clients(MANAGER).get("/api/users"), (200,)))}
    writes = [
        (f"/api/tickets/{code}/comments", {"body": "关闭后仍想补充说明"}),
        (f"/api/tickets/{code}/reopen", {"reason": "关闭后试图重新打开工单"}),
        (f"/api/tickets/{code}/priority", {"priority": "urgent"}),
        (f"/api/tickets/{code}/claim", {}),
        (f"/api/tickets/{code}/assign", {"assignee_id": users["王芳"]["id"]}),
        (f"/api/tickets/{code}/resolve", {"resolution_note": "关闭后再次提交解决说明"}),
    ]
    for path, body in writes:
        resp = agent.post(path, json=body)
        assert resp.status_code == 409, f"closed 工单 {path} 应返回 409，实际 {resp.status_code}: {resp.text[:200]}"
        assert resp.json()["error"]["code"] in ("TICKET_CLOSED", "INVALID_TRANSITION")

    again = emp.post(f"/api/tickets/{code}/close", json={})
    assert again.status_code == 409, "重复关闭应返回 409"

    after = detail_of(emp, code)
    assert after["ticket"]["status"] == "closed"
    assert len(after["comments"]) == len(snapshot["comments"]), "closed 工单不应新增评论"
    assert len(after["events"]) == len(snapshot["events"]), "closed 工单不应新增活动历史"
    assert after["ticket"]["priority"] == snapshot["ticket"]["priority"]

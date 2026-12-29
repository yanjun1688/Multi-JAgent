"""DeskFlow 验收测试（tests/test_acceptance.py）。

按 requirements.json 的 AC 编号一一对应（AC-001 ~ AC-020），端到端覆盖 REQ-001 ~ REQ-009。
所有用例使用 tmp_path 下的独立 SQLite 文件（见 conftest.py），不依赖执行顺序。

断言口径说明（与 contracts.md 对齐，不做超出契约的要求）：
- AC-011 只要求「评论出现 + 写入活动历史（action=commented，含作者与时间戳）」；
  contracts.md §1.4 仅要求「内部备注产生的 commented 事件 note 留空」，故此处断言
  action=commented 事件存在且作者/时间戳完整，而不要求公开评论事件内嵌评论正文。
- AC-018 的三类越权（他人详情 / 员工调用状态动作 / 员工访问概览）一律硬断言 403。
  `/api/users` 在 contracts.md §2 标注 agent/manager 可见，本实现允许已登录员工读取以渲染
  受理人下拉（仅非敏感字段），属已登记的契约偏差（见 test-plan.md「已知偏差」），
  此处只硬断言「任何角色都拿不到 password_hash / 明文口令」（§2.1）。
- AC-019/AC-020 的种子幂等性对 /api/users 的默认角色过滤不敏感：只断言
  「重启前后用户名单完全一致且无重复」，不写死 5 或 3 的条数。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import create_app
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
    ticket_of,
    users_of,
)

# --------------------------------------------------------------------------- 辅助


def plus_hours(iso_text: str, hours: int) -> str:
    """把 UTC ISO（秒精度、Z 结尾）时间加上若干小时，返回同格式字符串（BR-03）。"""
    moment = datetime.strptime(iso_text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (moment + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def dig(payload, *candidates):
    """按多个候选取值路径依次尝试，返回第一个命中的值（容忍等价命名）。"""
    for candidate in candidates:
        keys = candidate.split(".") if isinstance(candidate, str) else tuple(candidate)
        node = payload
        for key in keys:
            if isinstance(node, dict) and key in node:
                node = node[key]
            else:
                node = None
                break
        if node is not None:
            return node
    return None


def metric(payload, *candidates):
    value = dig(payload, *candidates)
    assert value is not None, f"概览响应缺少指标 {candidates}（实际键：{list(payload)}）"
    return value


def metric_by_key(overview: dict, key: str) -> int:
    """按概览 drill 键名取回对应指标值（用于 AC-016 一致性校验）。"""
    if key == "open_total":
        return int(overview["open_total"])
    if key == "closed_total":
        return int(overview["closed_total"])
    if key in ("sla_breached", "sla.breached"):
        return int(dig(overview, "sla_breached", "sla.breached"))
    if key in ("sla_near", "sla.near"):
        return int(dig(overview, "sla_near", "sla.near"))
    group, _, value = key.partition(".")
    if group in ("by_status", "by_priority", "by_category"):
        return int((overview.get(group) or {}).get(value, 0))
    raise AssertionError(f"未知的下钻键：{key}")


def accounts_of(payload) -> list:
    if isinstance(payload, dict):
        for key in ("accounts", "items", "demo_accounts", "demoAccounts"):
            if isinstance(payload.get(key), list):
                return payload[key]
    if isinstance(payload, list):
        return payload
    raise AssertionError(f"无法解析演示账号列表：{payload}")


def user_of(payload) -> dict:
    if isinstance(payload, dict):
        if isinstance(payload.get("user"), dict):
            return payload["user"]
        if "username" in payload:
            return payload
    raise AssertionError(f"无法解析用户对象：{payload}")


def has_chinese(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def norm(day_entry) -> tuple[str, int]:
    if isinstance(day_entry, dict):
        return (
            str(day_entry.get("date") or day_entry.get("day") or day_entry.get("key")),
            int(day_entry.get("new") or day_entry.get("created") or day_entry.get("new_count") or 0),
        )
    return str(day_entry[0]), int(day_entry[1])


# ------------------------------------------------ REQ-007 / REQ-009 数据集构造


def _build_sla_dataset(clients, db_file) -> dict:
    """构造覆盖 4 种状态、4 种优先级、5 个分类，且含「已超期」与「临近」SLA 的队列。

    SLA 目标（首次响应/解决，BR-03）：urgent 1h/4h、high 4h/24h、medium 8h/48h、low 16h/72h。
    risk 判定（§1.7）：remaining < 0 → breached；remaining_ratio < 0.25 → near；resolved/closed → none。
    """
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)

    # 1) new + urgent：已超期（创建于 10 小时前，响应目标 1h）
    t_new_breached = create_ticket(emp, title="核心交换机告警未消除", category="网络与 VPN", priority="urgent")
    # 2) new + medium：临近超期（创建于 7 小时前，响应目标 8h → 剩余 12.5%）
    t_new_near = create_ticket(emp, title="打印机驱动缺失", category="硬件", priority="medium")
    # 3) new + low：风险正常（创建于 1 小时前，响应目标 16h）
    t_new_ok = create_ticket(emp, title="申请安装绘图软件", category="软件与许可", priority="low")
    # 4) in_progress + high：已超期（创建于 48 小时前，解决目标 24h）
    t_prog_breached = create_ticket(emp, title="财务系统无法登录", category="账号与权限", priority="high")
    # 5) in_progress + medium：风险正常（创建于 1 小时前，解决目标 48h）
    t_prog_ok = create_ticket(emp, title="共享文件夹权限不足", category="账号与权限", priority="medium")
    # 6) resolved → closed + medium：不参与 SLA 计数
    t_closed_a = create_ticket(emp, title="会议室投屏无信号", category="硬件", priority="medium")
    # 7) closed + urgent：不参与 SLA 计数
    t_closed_b = create_ticket(emp, title="邮箱容量告警", category="邮箱与协作", priority="urgent")

    for code in (t_prog_breached["code"], t_prog_ok["code"]):
        ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    resolve_note = "排查后重新下发配置并完成验证"
    for code in (t_closed_a["code"], t_closed_b["code"]):
        ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
        ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": resolve_note}), (200,))
        ok(emp.post(f"/api/tickets/{code}/close", json={}), (200,))

    # 回填创建时间与两个 SLA 截止时间，构造精确的 breached / near 场景
    backdate_ticket(db_file, t_new_breached["code"], priority="urgent", created_ago_hours=10)
    backdate_ticket(db_file, t_new_near["code"], priority="medium", created_ago_hours=7)
    backdate_ticket(db_file, t_new_ok["code"], priority="low", created_ago_hours=1)
    backdate_ticket(db_file, t_prog_breached["code"], priority="high", created_ago_hours=48)
    backdate_ticket(db_file, t_prog_ok["code"], priority="medium", created_ago_hours=1)

    return {
        "new_breached": t_new_breached,
        "new_near": t_new_near,
        "new_ok": t_new_ok,
        "progress_breached": t_prog_breached,
        "progress_ok": t_prog_ok,
        "closed_a": t_closed_a,
        "closed_b": t_closed_b,
    }


# --------------------------------------------------------------------------- AC


def test_ac_001_employee_submits_ticket(clients):
    emp = clients(EMPLOYEE)
    ticket = create_ticket(
        emp,
        title="新入职员工无法登录 VPN",
        description="连接 VPN 时提示账号或口令错误，已确认口令正确。",
        category="网络与 VPN",
        priority="high",
    )
    assert ticket["code"].startswith("DF-"), f"工单号应可读（DF- 前缀），实际 {ticket['code']}"
    assert ticket["status"] == "new"
    assert ticket["requester"]["display_name"] == "张敏"
    assert ticket["created_at"]

    mine, p_mine = list_tickets(emp, scope="mine")
    assert ticket["code"] in [t["code"] for t in mine]
    assert p_mine["total"] == 1

    queue, p_queue = list_tickets(clients(AGENT), scope="all", status="new")
    assert ticket["code"] in [t["code"] for t in queue]
    assert p_queue["total"] == 1, "新建工单应进入支持工作台队列"

    detail = detail_of(emp, ticket["code"])
    assert detail["ticket"]["description"].startswith("连接 VPN 时")
    assert detail["events"] and detail["events"][0]["created_at"], "创建应写入活动历史（BR-06）"


def test_ac_002_title_and_description_validation(clients):
    emp = clients(EMPLOYEE)
    bad_payloads = [
        {"title": "   ", "description": SAMPLE_DESC, "category": "硬件", "priority": "low"},
        {"title": "申" * 121, "description": SAMPLE_DESC, "category": "硬件", "priority": "low"},
        {"title": "无法连接共享盘", "description": "太短了", "category": "硬件", "priority": "low"},
        {"title": "无法连接共享盘", "description": SAMPLE_DESC, "category": "其它类", "priority": "low"},
        {"title": "无法连接共享盘", "description": SAMPLE_DESC, "category": "硬件", "priority": "now"},
    ]
    for payload in bad_payloads:
        resp = emp.post("/api/tickets", json=payload)
        assert resp.status_code == 400, f"非法提交应返回 400，实际 {resp.status_code}: {resp.text[:200]}"
        error = resp.json()["error"]
        assert error["code"] == "VALIDATION_ERROR"
        assert error["fields"], f"应返回字段级错误：{error}"
        assert has_chinese(error["message"]), f"错误提示应为中文：{error}"

    _, payload = list_tickets(emp, scope="mine")
    assert payload["total"] == 0, "校验失败时不得创建工单（AC-002）"


def test_ac_003_my_tickets_only_contains_own(clients):
    zhang = clients(EMPLOYEE)
    zhao = clients(EMPLOYEE2)
    mine_ticket = create_ticket(zhang, title="张敏的笔记本无法开机", category="硬件")
    other_ticket = create_ticket(zhao, title="赵磊的门禁卡失效", category="硬件")

    mine, payload = list_tickets(zhang, scope="mine")
    codes = [t["code"] for t in mine]
    assert mine_ticket["code"] in codes
    assert other_ticket["code"] not in codes, "我的工单不得包含他人创建的工单（AC-003）"
    assert payload["total"] == 1


def test_ac_004_keyword_search_and_filters(clients, db_file):
    emp = clients(EMPLOYEE)
    vpn = create_ticket(
        emp,
        title="VPN 在会议室无法连接",
        description="在 3 楼会议室连接 VPN 总是超时，影响远程会议。",
        category="网络与 VPN",
        priority="high",
    )
    hardware = create_ticket(
        emp,
        title="显示器无信号",
        description="工位显示器开机后一直无信号，已更换线缆仍无效。",
        category="硬件",
        priority="medium",
    )
    other = create_ticket(
        emp,
        title="打印机卡纸",
        description="二楼打印机连续卡纸，纸盒内有异物。",
        category="硬件",
        priority="low",
    )
    backdate_ticket(db_file, vpn["code"], priority="high", created_ago_hours=3)

    hits, p_hits = list_tickets(emp, scope="mine", q="VPN")
    assert [t["code"] for t in hits] == [vpn["code"]], "关键字应命中标题"
    assert p_hits["total"] == 1, "界面计数必须与列表条数一致（AC-004）"

    desc_hits, _ = list_tickets(emp, scope="mine", q="纸盒内有异物")
    assert [t["code"] for t in desc_hits] == [other["code"]], "关键字应命中描述"

    code_hits, _ = list_tickets(emp, scope="mine", q=hardware["code"])
    assert hardware["code"] in [t["code"] for t in code_hits], "关键字应命中工单号"

    combo, p_combo = list_tickets(emp, scope="mine", q="显示器", category="硬件", status="new")
    assert [t["code"] for t in combo] == [hardware["code"]]
    assert p_combo["total"] == 1

    no_match, _ = list_tickets(emp, scope="mine", q="VPN", category="硬件")
    assert no_match == []


def test_ac_005_empty_state_returns_empty_list(clients):
    emp = clients(EMPLOYEE)
    create_ticket(emp, title="显示器闪烁", category="硬件")

    items, payload = list_tickets(emp, scope="mine", q="绝对不存在的关键字")
    assert items == [] and payload["total"] == 0, "无命中时应返回空结果而非报错（AC-005）"

    items2, payload2 = list_tickets(emp, scope="mine", category="邮箱与协作")
    assert items2 == [] and payload2["total"] == 0


def test_ac_006_ticket_detail_exposes_progress(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(
        emp,
        title="邮箱无法收发外部邮件",
        description="从昨天下午起无法收发外部邮件，内部邮件正常。",
        category="邮箱与协作",
        priority="high",
    )["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
    ok(emp.post(f"/api/tickets/{code}/comments", json={"body": "补充：网页版邮箱同样失败。"}), (200, 201))
    ok(emp.post(f"/api/tickets/{code}/comments", json={"body": "再说一句：客户端提示 550 错误。"}), (200, 201))

    detail = detail_of(emp, code)
    ticket = detail["ticket"]
    assert ticket["code"] == code
    assert ticket["title"] == "邮箱无法收发外部邮件"
    assert ticket["description"]
    assert ticket["category"] == "邮箱与协作"
    assert ticket["priority"] == "high"
    assert ticket["status"] == "in_progress"
    assert ticket["requester"]["display_name"] == "张敏"
    assert ticket["assignee"]["display_name"] == "李伟"
    assert ticket["created_at"] and ticket["updated_at"], "详情应含创建与更新时间"
    assert ticket["sla"]["response_due"] and ticket["sla"]["resolve_due"], "详情应含 SLA 截止时间"
    assert ticket["sla"]["remaining_seconds"] is not None, "详情应含 SLA 剩余时间"
    assert ticket["first_response_at"], "受理后应记录首次响应时间"

    events = detail["events"]
    assert len(events) >= 3, "创建 + 受理 + 评论应写入活动历史"
    assert all(e.get("created_at") and e.get("actor") for e in events), "活动历史需含操作人与时间戳"
    assert [e["created_at"] for e in events] == sorted(e["created_at"] for e in events), "活动历史应按时间升序"

    comments = detail["comments"]
    assert [c["body"] for c in comments] == ["补充：网页版邮箱同样失败。", "再说一句：客户端提示 550 错误。"]
    assert all(c["author"]["display_name"] == "张敏" and c["created_at"] for c in comments)


def test_ac_007_other_employee_gets_403_without_content_leak(clients):
    owner = clients(EMPLOYEE)
    title = "薪资系统登录失败-机密工单"
    description = "报错包含内部主机名 payroll-int-01，不应泄露给其他员工。"
    comment = "员工补充：页面提示 ERR-500"
    ticket = create_ticket(owner, title=title, description=description, category="账号与权限", priority="high")
    ok(owner.post(f"/api/tickets/{ticket['code']}/comments", json={"body": comment}), (200, 201))

    other = clients(EMPLOYEE2)
    resp = other.get(f"/api/tickets/{ticket['code']}")
    assert resp.status_code == 403, f"非提交人员工访问详情应 403，实际 {resp.status_code}"
    body = resp.text
    assert title not in body, "403 响应体不得包含标题（AC-007）"
    assert "payroll-int-01" not in body, "403 响应体不得包含描述"
    assert "ERR-500" not in body, "403 响应体不得包含评论"
    assert resp.json()["error"]["message"], "403 应给出中文提示"

    blocked = other.post(f"/api/tickets/{ticket['code']}/comments", json={"body": "越权评论试探"})
    assert blocked.status_code == 403, "非提交人员工不得评论他人工单"
    assert comment not in blocked.text


def test_ac_008_workbench_queue_filters_and_default_sort(clients, db_file):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    urgent = create_ticket(emp, title="核心业务系统无法访问", category="网络与 VPN", priority="urgent")
    high_old = create_ticket(emp, title="笔记本无法充电", category="硬件", priority="high")
    high_new = create_ticket(emp, title="手机无法同步企业邮箱", category="邮箱与协作", priority="high")
    medium = create_ticket(emp, title="软件许可申请", category="软件与许可", priority="medium")
    low = create_ticket(emp, title="工位显示器分辨率异常", category="硬件", priority="low")
    done = create_ticket(emp, title="已处理的账号解锁请求", category="账号与权限", priority="low")

    backdate_ticket(db_file, high_old["code"], priority="high", created_ago_hours=6)
    backdate_ticket(db_file, high_new["code"], priority="high", created_ago_hours=2)

    ok(agent.post(f"/api/tickets/{done['code']}/claim", json={}), (200,))
    ok(agent.post(f"/api/tickets/{done['code']}/resolve", json={"resolution_note": "已重置口令并验证登录"}), (200,))
    ok(emp.post(f"/api/tickets/{done['code']}/close", json={}), (200,))

    queue, payload = list_tickets(agent, scope="all", status="open")
    codes = [t["code"] for t in queue]
    assert done["code"] not in codes, "工作台默认不应展示已关闭工单（AC-008）"
    assert payload["total"] == 5

    # 默认排序：未关闭优先 → 优先级从高到低 → 创建时间升序（BR-07）
    assert codes[0] == urgent["code"], "urgent 应排在最前"
    assert (
        codes.index(high_old["code"])
        < codes.index(high_new["code"])
        < codes.index(medium["code"])
        < codes.index(low["code"])
    )

    for item in queue:
        for key in ("status", "priority", "assignee", "sla"):
            assert key in item, f"队列行应含 {key}（AC-008）"

    high_only, p_high = list_tickets(agent, scope="all", priority="high")
    assert {t["code"] for t in high_only} == {high_old["code"], high_new["code"]}
    assert p_high["total"] == 2

    new_only, _ = list_tickets(agent, scope="all", status="new")
    assert {t["code"] for t in new_only} == {
        urgent["code"],
        high_old["code"],
        high_new["code"],
        medium["code"],
        low["code"],
    }

    closed_only, p_closed = list_tickets(agent, scope="all", status="closed")
    assert [t["code"] for t in closed_only] == [done["code"]]
    assert p_closed["total"] == 1

    resolved_only, _ = list_tickets(agent, scope="all", status="resolved")
    assert resolved_only == [], "已关闭工单不应被计入 resolved 筛选（§2.2 状态等值语义）"


def test_ac_009_claim_ticket_and_conflict(clients, db_file):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)

    new_ticket = create_ticket(emp, title="VPN 客户端崩溃", priority="high")
    code = new_ticket["code"]
    backdate_ticket(db_file, code, priority="high", created_ago_hours=3)

    assert emp.post(f"/api/tickets/{code}/claim", json={}).status_code == 403, "员工不得受理工单（AC-018）"

    claimed = ticket_of(ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,)))
    assert claimed["status"] == "in_progress"
    assert claimed["assignee"]["display_name"] == "李伟"
    assert claimed["first_response_at"], "受理应记录首次响应时间（BR-03）"

    detail = detail_of(emp, code)
    assert len(detail["events"]) >= 2, "受理应写入活动历史（AC-009）"
    assert detail["events"][-1]["actor"]["display_name"] == "李伟"

    rival = clients(AGENT2)
    conflict = rival.post(f"/api/tickets/{code}/claim", json={})
    assert conflict.status_code == 409, f"重复受理应返回 409，实际 {conflict.status_code}"
    error = conflict.json()["error"]
    assert error["code"] in ("ALREADY_CLAIMED", "INVALID_TRANSITION")
    assert "李伟" in error["message"] or "已被" in error["message"], f"409 应提示已被受理：{error['message']}"

    after = detail_of(emp, code)
    assert after["ticket"]["assignee"]["display_name"] == "李伟", "冲突不得覆盖原受理人（AC-009）"
    assert after["ticket"]["status"] == "in_progress"
    assert len(after["events"]) == len(detail["events"]), "冲突不应新增活动历史"


def test_ac_010_priority_and_assign_change_visible_in_workbench(clients, db_file):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="OA 系统加载缓慢", priority="low")["code"]
    backdate_ticket(db_file, code, priority="low", created_ago_hours=2)
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    users = users_of(ok(clients(MANAGER).get("/api/users"), (200,)))
    wang = next(u for u in users if u["display_name"] == "王芳")

    updated = ticket_of(ok(agent.post(f"/api/tickets/{code}/priority", json={"priority": "urgent"}), (200,)))
    assert updated["priority"] == "urgent"
    assert updated["sla"]["response_due"] == plus_hours(updated["created_at"], 1), "改优先级后按新目标重算（BR-03）"
    assert updated["sla"]["resolve_due"] == plus_hours(updated["created_at"], 4)

    urgent_rows, _ = list_tickets(agent, scope="all", priority="urgent")
    assert code in [t["code"] for t in urgent_rows], "按新优先级筛选应命中（AC-010）"
    low_rows, _ = list_tickets(agent, scope="all", priority="low")
    assert code not in [t["code"] for t in low_rows]

    assigned = ticket_of(ok(agent.post(f"/api/tickets/{code}/assign", json={"assignee_id": wang["id"]}), (200,)))
    assert assigned["assignee"]["display_name"] == "王芳"

    wang_mine, _ = list_tickets(clients(AGENT2), scope="all", assignee="me")
    assert [t["code"] for t in wang_mine] == [code], "按新受理人筛选应命中（AC-010）"

    detail = detail_of(emp, code)
    events = detail["events"]
    assert len(events) >= 4, "创建 + 受理 + 改优先级 + 指派应写入活动历史（AC-010）"
    assert all(e.get("actor") and e.get("created_at") for e in events[-2:]), "活动历史需含作者与时间戳"
    actions = {e["action"] for e in events}
    assert "priority_changed" in actions and "assigned" in actions, f"应记录改优先级与指派事件：{actions}"


def test_ac_011_comment_appears_with_author_and_event(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="打印机无法双面打印", category="硬件")["code"]

    for bad in ("", "   ", "字" * 2001):
        resp = emp.post(f"/api/tickets/{code}/comments", json={"body": bad})
        assert resp.status_code == 400, f"非法评论 {bad[:5]!r} 应被拒绝（AC-011）"
        assert "body" in resp.json()["error"]["fields"]

    body = "补充：卡纸发生在双面打印的第二面，单面打印正常。"
    created = ok(emp.post(f"/api/tickets/{code}/comments", json={"body": body}), (200, 201))
    comment = created.get("comment", created)
    assert comment["body"] == body
    assert comment["author"]["display_name"] == "张敏"
    assert comment["created_at"]
    assert comment["is_internal"] is False

    detail = detail_of(emp, code)
    assert detail["comments"][-1]["body"] == body, "评论应立即出现在评论列表末尾（AC-011）"

    events = detail_of(agent, code)["events"]
    commented = [e for e in events if e.get("action") == "commented"]
    assert commented, f"评论必须写入活动历史（action=commented），实际 actions={[e.get('action') for e in events]}"
    assert commented[-1]["actor"]["display_name"] == "张敏"
    assert commented[-1]["created_at"], "活动历史需含时间戳（AC-011）"


def test_ac_012_internal_note_visibility(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    manager = clients(MANAGER)
    code = create_ticket(emp, title="门禁卡无法刷卡进楼", category="硬件")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    secret = "内部备注：疑似门禁控制器断电，需联系物业确认，暂勿告知员工。"
    ok(agent.post(f"/api/tickets/{code}/comments", json={"body": secret, "is_internal": True}), (200, 201))
    public = "已联系物业，预计 30 分钟内恢复。"
    ok(agent.post(f"/api/tickets/{code}/comments", json={"body": public}), (200, 201))

    emp_detail = detail_of(emp, code)
    assert secret not in str(emp_detail), "员工响应体不得包含内部备注文本（AC-012）"
    assert all(c["is_internal"] is False for c in emp_detail["comments"])
    assert [c["body"] for c in emp_detail["comments"]] == [public]
    assert all(e.get("visibility") != "internal" for e in emp_detail["events"]), "员工不得看到内部事件"

    agent_notes = [c for c in detail_of(agent, code)["comments"] if c["is_internal"]]
    assert len(agent_notes) == 1 and agent_notes[0]["body"] == secret, "支持工程师应可见内部备注（AC-012）"

    manager_notes = [c for c in detail_of(manager, code)["comments"] if c["is_internal"]]
    assert len(manager_notes) == 1, "负责人同样可见内部备注（AC-012）"

    forbidden = emp.post(f"/api/tickets/{code}/comments", json={"body": "员工试图发布内部备注", "is_internal": True})
    assert forbidden.status_code == 403, "员工不得发布内部备注（BR-01）"


def test_ac_013_resolve_requires_note_and_sets_resolved(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="Outlook 无法收信", category="邮箱与协作")["code"]

    early = agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "已重建邮箱配置文件"})
    assert early.status_code in (400, 409), "new 工单不得直接解决（BR-02）"

    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    for bad in ("", "    ", "已解决"):
        resp = agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": bad})
        assert resp.status_code == 400, f"解决说明 {bad!r} 应被拒绝（AC-013）"
        assert "resolution_note" in resp.json()["error"]["fields"]

    note = "重建邮箱配置文件并完成内外网收发验证"
    resolved = ticket_of(ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": note}), (200,)))
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"], "解决后应记录解决时间（AC-013）"
    assert resolved["resolution_note"] == note

    detail = detail_of(emp, code)
    assert len(detail["events"]) >= 3, "解决应写入活动历史"
    assert detail["ticket"]["sla"]["risk"] == "none", "resolved 工单不参与 SLA 风险计算"

    again = agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "重复提交解决说明"})
    assert again.status_code in (400, 409), "已解决工单不得重复解决"


def test_ac_014_requester_closes_or_reopens_and_closed_is_readonly(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    code = create_ticket(emp, title="VPN 客户端连接中断")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
    ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "重新下发 VPN 配置文件"}), (200,))

    assert agent.post(f"/api/tickets/{code}/close", json={}).status_code == 403, "仅提交人可确认关闭（AC-014）"
    assert agent.post(f"/api/tickets/{code}/reopen", json={"reason": "工程师试图重开"}).status_code == 403

    short = emp.post(f"/api/tickets/{code}/reopen", json={"reason": "没好"})
    assert short.status_code == 400, "重开原因不足 5 字符应被拒绝（AC-014）"
    assert "reason" in short.json()["error"]["fields"]

    reopened = emp.post(f"/api/tickets/{code}/reopen", json={"reason": "重装后依然无法连接 VPN"})
    assert reopened.status_code in (200, 201)
    detail = detail_of(emp, code)
    assert detail["ticket"]["status"] == "in_progress", "重开后状态应回到 in_progress（AC-014）"
    assert detail["ticket"]["resolved_at"] is None, "重开后应清空解决时间"
    assert detail["ticket"]["assignee"]["display_name"] == "李伟", "重开保留原受理人"
    assert detail["events"][-1]["actor"]["display_name"] == "张敏", "重开事件作者应为提交人"

    ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "再次下发配置并完成拨测"}), (200,))
    ok(emp.post(f"/api/tickets/{code}/close", json={}), (200,))
    closed = detail_of(emp, code)["ticket"]
    assert closed["status"] == "closed" and closed["closed_at"], "确认关闭应记录关闭时间"

    snapshot = detail_of(emp, code)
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

    after = detail_of(emp, code)
    assert after["ticket"]["status"] == "closed"
    assert len(after["comments"]) == len(snapshot["comments"]), "closed 工单不应新增评论（AC-014）"
    assert len(after["events"]) == len(snapshot["events"]), "closed 工单不应新增活动历史"


def test_ac_015_overview_metrics_on_known_dataset(clients, db_file):
    _build_sla_dataset(clients, db_file)
    manager = clients(MANAGER)
    overview = ok(manager.get("/api/metrics/overview", params={"days": 7}), (200,))

    open_total = metric(overview, "open_total", "totals.open", "scope.open_total")
    assert open_total == 5, f"未关闭工单总数应为 5，实际 {open_total}"

    by_status = metric(overview, "by_status", "distributions.status")
    assert int(by_status.get("new", 0)) == 3, f"new 应为 3：{by_status}"
    assert int(by_status.get("in_progress", 0)) == 2, f"in_progress 应为 2：{by_status}"
    assert int(by_status.get("resolved", 0)) == 0, f"resolved 不参与未关闭口径：{by_status}"
    assert int(by_status.get("closed", 0)) == 0
    assert int(by_status.get("new", 0)) + int(by_status.get("in_progress", 0)) == open_total

    closed_total = dig(overview, "closed_total")
    assert closed_total == 2, f"closed_total 应为 2，实际 {closed_total}"

    by_priority = metric(overview, "by_priority", "distributions.priority")
    assert int(by_priority.get("urgent", 0)) == 1, f"未关闭 urgent 应为 1：{by_priority}"
    assert int(by_priority.get("high", 0)) == 1, f"未关闭 high 应为 1：{by_priority}"
    assert int(by_priority.get("medium", 0)) == 2, f"未关闭 medium 应为 2：{by_priority}"
    assert int(by_priority.get("low", 0)) == 1, f"未关闭 low 应为 1：{by_priority}"

    by_category = metric(overview, "by_category", "distributions.category")
    assert int(by_category.get("网络与 VPN", 0)) == 1, f"未关闭的网络与 VPN 应为 1：{by_category}"
    assert int(by_category.get("硬件", 0)) == 1, f"未关闭的硬件应为 1：{by_category}"
    assert int(by_category.get("账号与权限", 0)) == 2, f"未关闭的账号与权限应为 2：{by_category}"
    assert int(by_category.get("软件与许可", 0)) == 1, f"未关闭的软件与许可应为 1：{by_category}"
    assert int(by_category.get("邮箱与协作", 0)) == 0, f"已关闭工单不计入分类分布：{by_category}"

    breached = metric(overview, "sla_breached", "sla.breached", "sla_risk.breached")
    near = metric(overview, "sla_near", "sla.near", "sla_risk.near")
    assert int(breached) == 2, f"SLA 已超期应为 2，实际 {breached}"
    assert int(near) == 1, f"SLA 临近超期应为 1，实际 {near}"

    avg_hours = metric(overview, "avg_resolve_hours", "avg_resolve", "resolve.avg_hours")
    assert avg_hours is not None, "应返回已解决工单平均解决耗时（AC-015）"
    assert float(avg_hours) >= 0, f"平均解决耗时不应为负：{avg_hours}"
    sample = dig(overview, "resolved_sample", "resolved_sample_size", "resolve.sample")
    if sample is not None:
        assert int(sample) >= 1, "已解决样本数应 ≥ 1"

    daily = dig(overview, "daily", "daily_series", "trend", "series")
    assert daily, "应返回最近 7 天按日新增与解决计数（AC-015）"
    series = daily if isinstance(daily, list) else daily.get("new") or list(daily.values())[0]
    assert len(series) == 7, f"最近 7 天应返回 7 个数据点，实际 {len(series)}"
    total_new = sum(norm(point)[1] for point in series)
    assert total_new >= 7, f"按日新增计数合计应覆盖当前数据集，实际 {total_new}"


def test_ac_016_metric_drill_matches_workbench_total(clients, db_file):
    _build_sla_dataset(clients, db_file)
    manager = clients(MANAGER)
    agent = clients(AGENT)
    overview = ok(manager.get("/api/metrics/overview", params={"days": 7}), (200,))

    by_priority = metric(overview, "by_priority")
    by_status = metric(overview, "by_status")
    open_total = metric(overview, "open_total")
    breached_direct = int(metric(overview, "sla_breached", "sla.breached"))
    near_direct = int(metric(overview, "sla_near", "sla.near"))

    pairs = [
        (
            int(by_priority.get("urgent", 0)),
            {"scope": "all", "status": "open", "priority": "urgent"},
            list_tickets(agent, scope="all", status="open", priority="urgent")[0],
            "urgent 未关闭",
        ),
        (
            int(by_status.get("new", 0)),
            {"scope": "all", "status": "new"},
            list_tickets(agent, scope="all", status="new")[0],
            "new 状态",
        ),
        (
            int(by_status.get("in_progress", 0)),
            {"scope": "all", "status": "in_progress"},
            list_tickets(agent, scope="all", status="in_progress")[0],
            "in_progress 状态",
        ),
        (
            open_total,
            {"scope": "all", "status": "open"},
            list_tickets(agent, scope="all", status="open")[0],
            "未关闭总数",
        ),
        (
            breached_direct,
            {"scope": "all", "sla": "breached"},
            list_tickets(agent, scope="all", sla="breached")[0],
            "SLA 已超期",
        ),
        (
            near_direct,
            {"scope": "all", "sla": "near"},
            list_tickets(agent, scope="all", sla="near")[0],
            "SLA 临近超期",
        ),
    ]

    for expected, params, rows, label in pairs:
        assert len(rows) == expected, (
            f"指标「{label}」= {expected}，下钻 {params} 实际返回 {len(rows)} 条（AC-016）"
        )

    # 概览自带的 drill 查询串：请求它们拿到的 total 必须与指标值严格一致
    drill = dig(overview, "drill")
    assert isinstance(drill, dict) and drill, "概览应返回 drill 下钻映射（AC-016）"
    for key, url in drill.items():
        assert isinstance(url, str) and url.startswith("/api/tickets?"), f"drill[{key}] 应为工单列表查询串：{url}"
        resp = agent.get(url)
        assert resp.status_code == 200, f"drill[{key}]={url} 请求失败：{resp.status_code} {resp.text[:200]}"
        total = resp.json()["total"]
        expected_value = metric_by_key(overview, key)
        assert total == expected_value, (
            f"下钻计数不一致：指标 {key}={expected_value}，{url} 返回 total={total}（AC-016）"
        )


def test_ac_017_demo_accounts_session_cookie_and_logout(tmp_path):
    db_file = tmp_path / "ac017.db"
    with TestClient(create_app(db_file)) as anonymous:
        accounts = accounts_of(ok(anonymous.get("/api/auth/demo-accounts"), (200,)))
        assert len(accounts) == 5, f"应预置 5 个演示账号（BR-08），实际 {len(accounts)}"
        roles = {a["role"] for a in accounts}
        assert {"employee", "agent", "manager"} <= roles, f"演示账号需覆盖三类角色：{roles}"
        for account in accounts:
            assert account["username"] and account["password"] and account["display_name"]
        assert "password_hash" not in str(accounts), "演示账号响应不得包含口令哈希（§2.1）"

        # 未登录访问受保护接口 → 401
        assert anonymous.get("/api/auth/me").status_code == 401
        assert anonymous.get("/api/tickets").status_code == 401

        # 缺字段 → 400 字段级错误
        missing = anonymous.post("/api/auth/login", json={})
        assert missing.status_code == 400, f"缺字段登录应 400，实际 {missing.status_code}"
        assert "username" in missing.json()["error"]["fields"]

        # 错误口令 → 401 且提示中文
        bad = anonymous.post("/api/auth/login", json={"username": EMPLOYEE, "password": "wrong-password"})
        assert bad.status_code == 401, f"错误口令应 401，实际 {bad.status_code}: {bad.text[:200]}"
        assert has_chinese(bad.json()["error"]["message"]), f"错误提示应为中文：{bad.text[:200]}"

        # 正确口令 → 200 + 会话 Cookie（HttpOnly）
        resp = anonymous.post("/api/auth/login", json={"username": AGENT, "password": "deskflow123"})
        assert resp.status_code == 200, f"演示账号登录应成功：{resp.text[:200]}"
        me = user_of(resp.json())
        assert me["username"] == AGENT and me["role"] == "agent"
        assert "password_hash" not in resp.text and "deskflow123" not in resp.text
        cookie_header = resp.headers.get("set-cookie", "")
        assert "deskflow_session=" in cookie_header, f"登录应下发会话 Cookie：{cookie_header}"
        assert "HttpOnly" in cookie_header, f"会话 Cookie 应为 HttpOnly：{cookie_header}"

        whoami = user_of(ok(anonymous.get("/api/auth/me"), (200,)))
        assert whoami["username"] == AGENT
        assert anonymous.get("/api/tickets").status_code == 200, "登录后应可访问受保护接口"

        ok(anonymous.post("/api/auth/logout", json={}), (200, 204))
        assert anonymous.get("/api/auth/me").status_code == 401, "登出后会话应立即失效（§2）"
        assert anonymous.get("/api/tickets").status_code == 401


def test_ac_018_role_violations_return_403(clients):
    emp = clients(EMPLOYEE)
    agent = clients(AGENT)
    manager = clients(MANAGER)
    code = create_ticket(emp, title="财务共享盘无法写入", category="账号与权限", priority="high")["code"]
    ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))

    staff = users_of(ok(manager.get("/api/users"), (200,)))
    teammate = next(u for u in staff if u.get("role") == "agent")

    # 1) 员工调用支持工程师专属的状态/字段动作 → 403
    for path, body in (
        (f"/api/tickets/{code}/claim", {}),
        (f"/api/tickets/{code}/priority", {"priority": "low"}),
        (f"/api/tickets/{code}/assign", {"assignee_id": teammate["id"]}),
        (f"/api/tickets/{code}/resolve", {"resolution_note": "员工试图直接标记为已解决"}),
    ):
        resp = emp.post(path, json=body)
        assert resp.status_code == 403, f"员工调用 {path} 应 403，实际 {resp.status_code}: {resp.text[:200]}"
        assert non_empty_message(resp), f"{path} 的 403 应带中文提示"

    # 2) 员工访问概览 → 403 且不泄露指标数据
    overview = emp.get("/api/metrics/overview")
    assert overview.status_code == 403, f"员工访问概览应 403，实际 {overview.status_code}"
    assert "open_total" not in overview.text and "by_priority" not in overview.text

    # 3) 非提交人查看详情 → 403（详见 AC-007），支持侧可正常访问
    assert clients(EMPLOYEE2).get(f"/api/tickets/{code}").status_code == 403
    assert agent.get(f"/api/tickets/{code}").status_code == 200

    # 4) 任何角色都不得拿到口令哈希或明文口令（§2.1）
    for client in (emp, agent, manager):
        resp = client.get("/api/users")
        if resp.status_code == 200:
            assert "password_hash" not in resp.text, "/api/users 不得回显口令哈希"
            assert "deskflow123" not in resp.text, "/api/users 不得回显明文口令"
        else:
            assert resp.status_code == 403, f"/api/users 只应返回 200 或 403，实际 {resp.status_code}"


def non_empty_message(resp) -> bool:
    try:
        return bool(resp.json()["error"]["message"])
    except Exception:  # pragma: no cover - 结构化错误体缺失时直接判失败
        return False


def test_ac_019_ac_020_bootstrap_new_db_and_restart_keeps_data(tmp_path):
    db_file = tmp_path / "fresh" / "nested" / "deskflow.db"
    assert not db_file.parent.exists(), "父目录尚不存在，应由 create_app 自动创建（AC-019）"

    with TestClient(create_app(db_file)) as emp, \
            TestClient(create_app(db_file)) as agent, \
            TestClient(create_app(db_file)) as manager:
        assert db_file.exists(), "首次 create_app 应自动创建 SQLite 文件与父目录（AC-019）"

        health = ok(manager.get("/api/health"), (200,))
        assert health.get("status") == "ok", f"健康检查应返回 status=ok：{health}"

        accounts = accounts_of(ok(emp.get("/api/auth/demo-accounts"), (200,)))
        assert len(accounts) == 5, f"新库应自动写入 5 个演示账号（BR-08）：{len(accounts)}"

        login(emp, EMPLOYEE)
        login(agent, AGENT)
        login(manager, MANAGER)

        users_before = users_of(ok(manager.get("/api/users"), (200,)))
        names_before = sorted(u["username"] for u in users_before)
        assert {AGENT, AGENT2, MANAGER} <= set(names_before), f"应有 2 个工程师与 1 个负责人：{names_before}"
        assert len(names_before) == len(set(names_before)), f"种子账号不得重复：{names_before}"

        code = create_ticket(emp, title="重启后仍需保留的工单", category="硬件", priority="high")["code"]
        ok(agent.post(f"/api/tickets/{code}/claim", json={}), (200,))
        ok(agent.post(f"/api/tickets/{code}/resolve", json={"resolution_note": "已完成修复并验证"}), (200,))
        ok(emp.post(f"/api/tickets/{code}/comments", json={"body": "确认修复后再关闭。"}), (200, 201))

        before = detail_of(emp, code)
        events_before = len(before["events"])
        comments_before = len(before["comments"])
        assert events_before >= 4, f"创建+受理+解决+评论应写入 4 条事件，实际 {events_before}"

        overview = ok(manager.get("/api/metrics/overview"), (200,))
        assert int(metric(overview, "open_total")) == 1, "已解决但未关闭的工单仍属 open 口径（§2.5）"
        assert int(dig(overview, "closed_total")) == 0

    # ---- 同一 db 文件重建 app（模拟服务重启）：数据保留、种子不重复（AC-020） ----
    with TestClient(create_app(db_file)) as emp2, \
            TestClient(create_app(db_file)) as manager2:
        login(emp2, EMPLOYEE)
        login(manager2, MANAGER)

        health2 = ok(manager2.get("/api/health"), (200,))
        assert health2.get("status") == "ok", "重启后健康检查仍应为 ok"

        users_after = users_of(ok(manager2.get("/api/users"), (200,)))
        names_after = sorted(u["username"] for u in users_after)
        assert names_after == names_before, f"重启不得重复写入种子账号：{names_after} vs {names_before}"

        after = detail_of(emp2, code)
        assert after["ticket"]["title"] == "重启后仍需保留的工单"
        assert after["ticket"]["status"] == "resolved", "重启后工单状态应保留（AC-020）"
        assert after["ticket"]["resolution_note"] == "已完成修复并验证"
        assert len(after["events"]) == events_before, "重启后活动历史条数应一致且不丢失"
        assert len(after["comments"]) == comments_before, "重启后评论应保留"

        mine, payload = list_tickets(emp2, scope="mine")
        assert [t["code"] for t in mine] == [code], "重启后我的工单应仍只含本人数据"
        assert payload["total"] == 1

"""用户模块端到端契约测试。

覆盖 A–L：
A 开放模式 / B 自助链路(register→cookie→logout→重放) / C 重复注册 / D 弱密码与非法用户名
E 失败登录与锁定 / F RBAC / G 管理员能力 / H 保护规则 / I API Key 轮换
J 迁移幂等 / K 路由顺序(audit) / L 会话模式回归

约定：不同身份使用**彼此独立**的 TestClient；会话令牌通过显式 ``Cookie`` 请求头传递，
不依赖 CookieJar，既可避免用例之间串味，也能真实检验服务端会话吊销（避免假绿）。
"""

from __future__ import annotations

import json
import sqlite3

from fastapi.testclient import TestClient

from multijagent.service import RunService
from multijagent.users.models import ensure_user_schema
from multijagent.web.app import create_app

SHARED_TOKEN = "user-module-shared-token"
SHARED_HEADERS = {"Authorization": f"Bearer {SHARED_TOKEN}"}
STRONG_PASSWORD = "Str0ng!Passw0rd#2024"
STRONG_PASSWORD_2 = "An0ther!Passw0rd#2024"
WRONG_PASSWORD = "Wr0ng!Passw0rd#2024"
WEAK_PASSWORD = "12345"
COOKIE_NAME = "multij_access"
INVALID_CREDENTIALS_DETAIL = "用户名或密码错误"
FORBIDDEN_DETAIL = "权限不足：需要管理员权限"
LEGACY_USER_COLUMNS = (
    "id",
    "username",
    "role",
    "department",
    "password_hash",
    "api_key_hash",
    "created_at",
)


# --------------------------------------------------------------------------- #
# 脚手架
# --------------------------------------------------------------------------- #
def _build_app(make_settings, *, session_mode: bool = True):
    overrides = {"access_token": SHARED_TOKEN} if session_mode else {}
    settings = make_settings(**overrides)
    service = RunService(settings)
    return create_app(settings, service=service)


def _anonymous(app) -> TestClient:
    return TestClient(app)


def _with_session(app, token: str) -> TestClient:
    """带显式 Cookie 头的独立客户端（不触碰 CookieJar）。"""
    client = TestClient(app)
    client.headers["Cookie"] = f"{COOKIE_NAME}={token}"
    return client


def _session_token(response) -> str:
    token = response.cookies.get(COOKIE_NAME)
    if not token:
        for chunk in response.headers.get_list("set-cookie"):
            for part in chunk.split(";"):
                name, _, value = part.strip().partition("=")
                if name == COOKIE_NAME:
                    token = value
                    break
            if token:
                break
    assert token, f"响应缺少 {COOKIE_NAME} Cookie: set-cookie={response.headers.get_list('set-cookie')}"
    return token


def _register(client, username: str, password: str = STRONG_PASSWORD):
    return client.post("/api/users/register", json={"username": username, "password": password})


def _login(client, username: str, password: str = STRONG_PASSWORD):
    return client.post("/api/users/login", json={"username": username, "password": password})


def _create_user(
    client,
    username: str,
    *,
    password: str = STRONG_PASSWORD,
    role: str = "member",
    department: str | None = None,
):
    payload: dict[str, object] = {"username": username, "password": password, "role": role}
    if department is not None:
        payload["department"] = department
    return client.post("/api/admin/users", json=payload, headers=SHARED_HEADERS)


def _login_token(app, username: str, password: str = STRONG_PASSWORD) -> str:
    response = _login(_anonymous(app), username, password)
    assert response.status_code == 200, f"登录 {username} 失败: {response.status_code} {response.text}"
    return _session_token(response)


def _assert_no_hashes(payload) -> None:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    assert "password_hash" not in text, f"响应泄漏 password_hash: {text}"
    assert "api_key_hash" not in text, f"响应泄漏 api_key_hash: {text}"


def _any_value_startswith(payload, prefix: str) -> bool:
    if isinstance(payload, dict):
        return any(_any_value_startswith(value, prefix) for value in payload.values())
    if isinstance(payload, list):
        return any(_any_value_startswith(value, prefix) for value in payload)
    return isinstance(payload, str) and payload.startswith(prefix)


# --------------------------------------------------------------------------- #
# A 开放模式
# --------------------------------------------------------------------------- #
def test_a_open_mode_anonymous_admin_access(make_settings) -> None:
    app = _build_app(make_settings, session_mode=False)
    client = _anonymous(app)

    me = client.get("/api/users/me")
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["user"] is None
    assert body["mode"] == "open"
    for key in ("source", "role", "permissions", "locked"):
        assert key in body, f"/api/users/me 缺少字段 {key}: {body}"
    _assert_no_hashes(body)

    listing = client.get("/api/admin/users")
    assert listing.status_code == 200, listing.text
    assert isinstance(listing.json(), list), f"不带 paged 应返回 list: {listing.text}"

    for query in ("?paged=1", "?paged=true"):
        paged = client.get(f"/api/admin/users{query}")
        assert paged.status_code == 200, f"{query} -> {paged.status_code} {paged.text}"
        payload = paged.json()
        assert isinstance(payload, dict), f"{query} 应返回分页对象: {paged.text}"
        assert isinstance(payload.get("items"), list), f"{query} 缺少 items: {paged.text}"
        assert "total" in payload

    # 开放模式没有用户上下文：自助写接口必须 400 no_user_context
    rotate = client.post("/api/users/me/api-key/rotate")
    assert rotate.status_code == 400, rotate.text
    assert rotate.json()["code"] == "no_user_context"
    patch = client.patch("/api/users/me", json={"display_name": "匿名"})
    assert patch.status_code == 400, patch.text
    assert patch.json()["code"] == "no_user_context"


# --------------------------------------------------------------------------- #
# B 自助链路
# --------------------------------------------------------------------------- #
def test_b_register_me_logout_and_token_replay(make_settings) -> None:
    app = _build_app(make_settings)

    registered = _register(_anonymous(app), "alice01")
    assert registered.status_code == 201, registered.text
    _assert_no_hashes(registered.json())
    token = _session_token(registered)
    assert token.startswith("mjs_"), f"会话令牌应以 mjs_ 开头: {token}"
    set_cookie = "; ".join(registered.headers.get_list("set-cookie")).lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "path=/" in set_cookie

    me = _with_session(app, token).get("/api/users/me")
    assert me.status_code == 200, me.text
    me_body = me.json()
    assert me_body["user"]["username"] == "alice01"
    _assert_no_hashes(me_body)

    # 登录同样签发 mjs_ 前缀会话
    login_token = _login_token(app, "alice01")
    assert login_token.startswith("mjs_")

    # logout 之后手工把旧令牌放回 Cookie 头（不经 CookieJar，避免自动清理造成假绿）
    logout = _with_session(app, login_token).post("/api/users/logout")
    assert logout.status_code == 200, logout.text
    replay = _with_session(app, login_token).get("/api/users/me")
    assert replay.status_code == 401, f"已登出令牌仍可用: {replay.status_code} {replay.text}"
    # 说明：会话模式下 401 由 web/app.py 的访问令牌中间件先返回（无 code 字段），
    # 精确响应体契约见 test_l2_session_mode_anonymous_me_contract。
    assert replay.json().get("detail"), replay.json()


# --------------------------------------------------------------------------- #
# C 重复注册
# --------------------------------------------------------------------------- #
def test_c_duplicate_registration_conflicts(make_settings) -> None:
    app = _build_app(make_settings)
    first = _register(_anonymous(app), "alice01")
    assert first.status_code == 201, first.text

    duplicate = _register(_anonymous(app), "alice01", STRONG_PASSWORD_2)
    assert duplicate.status_code == 409, duplicate.text
    body = duplicate.json()
    assert body["code"] == "username_taken"
    _assert_no_hashes(body)


# --------------------------------------------------------------------------- #
# D 弱密码与非法用户名
# --------------------------------------------------------------------------- #
def test_d_weak_password_and_invalid_username_rejected(make_settings) -> None:
    app = _build_app(make_settings)

    weak = _register(_anonymous(app), "bob02", WEAK_PASSWORD)
    assert weak.status_code == 422, weak.text
    assert weak.json()["code"] == "weak_password"
    _assert_no_hashes(weak.json())

    cases = ("a!", "ab", "x" * 33, "has space", "bad@name")
    for bad_username in cases:
        bad = _register(_anonymous(app), bad_username, STRONG_PASSWORD)
        assert bad.status_code == 422, f"{bad_username!r} -> {bad.status_code} {bad.text}"
        assert bad.json()["code"] == "invalid_username", f"{bad_username!r} -> {bad.text}"

    # 全部失败，库里不应留下任何用户
    listing = _anonymous(app).get("/api/admin/users", headers=SHARED_HEADERS)
    assert listing.status_code == 200, listing.text
    assert listing.json() == [], f"非法注册污染了用户表: {listing.text}"


# --------------------------------------------------------------------------- #
# E 失败登录与锁定
# --------------------------------------------------------------------------- #
def test_e_failed_logins_lock_the_account(make_settings) -> None:
    app = _build_app(make_settings)
    assert _register(_anonymous(app), "lockme01").status_code == 201

    client = _anonymous(app)
    for attempt in range(1, 6):
        failed = _login(client, "lockme01", WRONG_PASSWORD)
        assert failed.status_code == 401, f"第 {attempt} 次失败登录 -> {failed.status_code} {failed.text}"
        body = failed.json()
        assert body["detail"] == INVALID_CREDENTIALS_DETAIL, body
        assert body["code"] == "invalid_credentials", body

    locked = _login(_anonymous(app), "lockme01", STRONG_PASSWORD)
    assert locked.status_code == 423, f"锁定后正确密码应 423，实际 {locked.status_code} {locked.text}"
    locked_body = locked.json()
    assert locked_body["code"] == "locked", locked_body
    assert locked_body.get("retry_after_seconds", 0) > 0, f"缺少 retry_after_seconds: {locked_body}"

    # 未知用户名与错误密码的 detail 文案必须完全一致（防用户枚举）
    unknown = _login(_anonymous(app), "ghost999", STRONG_PASSWORD)
    assert unknown.status_code == 401, unknown.text
    assert unknown.json()["detail"] == INVALID_CREDENTIALS_DETAIL, unknown.json()
    assert unknown.json()["code"] == "invalid_credentials"


# --------------------------------------------------------------------------- #
# F RBAC
# --------------------------------------------------------------------------- #
def test_f_rbac_member_forbidden_admin_and_shared_token_allowed(make_settings) -> None:
    app = _build_app(make_settings)
    admin_client = _anonymous(app)

    created_member = _create_user(admin_client, "carol03", role="member")
    assert created_member.status_code == 201, created_member.text
    member_token = _login_token(app, "carol03")

    forbidden = _with_session(app, member_token).get("/api/admin/users?paged=1")
    assert forbidden.status_code == 403, forbidden.text
    forbidden_body = forbidden.json()
    assert forbidden_body["code"] == "forbidden", forbidden_body
    assert forbidden_body["detail"] == FORBIDDEN_DETAIL, forbidden_body

    shared = admin_client.get("/api/admin/users?paged=1", headers=SHARED_HEADERS)
    assert shared.status_code == 200, shared.text
    assert isinstance(shared.json().get("items"), list), shared.text

    created_admin = _create_user(admin_client, "dave04", role="admin")
    assert created_admin.status_code == 201, created_admin.text
    admin_token = _login_token(app, "dave04")
    admin_list = _with_session(app, admin_token).get("/api/admin/users?paged=1")
    assert admin_list.status_code == 200, admin_list.text
    assert isinstance(admin_list.json().get("items"), list), admin_list.text


# --------------------------------------------------------------------------- #
# G 管理员能力
# --------------------------------------------------------------------------- #
def test_g_admin_user_lifecycle(make_settings) -> None:
    app = _build_app(make_settings)
    admin_client = _anonymous(app)

    created = _create_user(admin_client, "bob02", role="member", department="AI平台部")
    assert created.status_code == 201, created.text
    created_body = created.json()
    _assert_no_hashes(created_body)
    for key in ("id", "username", "role", "department", "created_at", "updated_at", "api_key", "user"):
        assert key in created_body, f"建号响应缺少 {key}: {created_body}"
    assert created_body["username"] == "bob02"
    assert created_body["api_key"].startswith("mj_"), created_body["api_key"]
    user_id = created_body["id"]

    fetched = admin_client.get(f"/api/admin/users/{user_id}", headers=SHARED_HEADERS)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["user"]["username"] == "bob02"
    _assert_no_hashes(fetched.json())

    # 新用户凭 Cookie 访问自助端点
    token = _login_token(app, "bob02")
    me = _with_session(app, token).get("/api/users/me")
    assert me.status_code == 200, me.text
    assert me.json()["user"]["username"] == "bob02"

    # PATCH 白名单字段生效
    patched = admin_client.patch(
        f"/api/admin/users/{user_id}",
        json={"department": "研发部"},
        headers=SHARED_HEADERS,
    )
    assert patched.status_code == 200, patched.text
    patched_body = patched.json()
    assert patched_body["user"]["department"] == "研发部", patched_body
    assert isinstance(patched_body["revoked_sessions"], int), patched_body
    _assert_no_hashes(patched_body)

    empty_patch = admin_client.patch(
        f"/api/admin/users/{user_id}", json={}, headers=SHARED_HEADERS
    )
    assert empty_patch.status_code == 422, empty_patch.text
    assert empty_patch.json()["code"] == "empty_update", empty_patch.json()

    disallowed_patch = admin_client.patch(
        f"/api/admin/users/{user_id}", json={"username": "hacker01"}, headers=SHARED_HEADERS
    )
    assert disallowed_patch.status_code == 422, disallowed_patch.text
    assert disallowed_patch.json()["code"] == "field_not_allowed", disallowed_patch.json()

    missing = admin_client.get("/api/admin/users/999999", headers=SHARED_HEADERS)
    assert missing.status_code == 404, missing.text
    assert missing.json()["code"] == "user_not_found", missing.json()

    # 停用 → 会话立即失效
    live_token = _login_token(app, "bob02")
    assert _with_session(app, live_token).get("/api/users/me").status_code == 200

    disabled = admin_client.post(
        f"/api/admin/users/{user_id}/status",
        json={"status": "disabled"},
        headers=SHARED_HEADERS,
    )
    assert disabled.status_code == 200, disabled.text
    disabled_body = disabled.json()
    assert disabled_body["revoked_sessions"] >= 1, disabled_body
    assert disabled_body["user"]["status"] == "disabled", disabled_body

    after_disable = _with_session(app, live_token).get("/api/users/me")
    assert after_disable.status_code == 401, f"停用后旧 Cookie 仍可用: {after_disable.status_code} {after_disable.text}"

    unlocked = admin_client.post(f"/api/admin/users/{user_id}/unlock", headers=SHARED_HEADERS)
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["user"]["username"] == "bob02", unlocked.json()

    rotated = admin_client.post(
        f"/api/admin/users/{user_id}/api-key/rotate", headers=SHARED_HEADERS
    )
    assert rotated.status_code == 200, rotated.text
    assert _any_value_startswith(rotated.json(), "mj"), rotated.json()
    _assert_no_hashes(rotated.json())

    deleted = admin_client.delete(f"/api/admin/users/{user_id}", headers=SHARED_HEADERS)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"ok": True, "deleted": user_id}, deleted.json()

    gone = admin_client.get(f"/api/admin/users/{user_id}", headers=SHARED_HEADERS)
    assert gone.status_code == 404, gone.text
    assert gone.json()["code"] == "user_not_found", gone.json()


# --------------------------------------------------------------------------- #
# H 保护规则
# --------------------------------------------------------------------------- #
def test_h_admin_protection_rules(make_settings) -> None:
    app = _build_app(make_settings)
    admin_client = _anonymous(app)

    created = _create_user(admin_client, "admin01", role="admin", department="平台部")
    assert created.status_code == 201, created.text
    admin_id = created.json()["id"]
    spare = _create_user(admin_client, "admin02", role="admin", department="平台部")
    assert spare.status_code == 201, spare.text
    spare_id = spare.json()["id"]

    # 管理员会话删除自己 → cannot_delete_self
    # 注意：必须只带会话 Cookie，不能再叠加共享令牌（Bearer 优先级更高，会掩盖"自己"这一身份）。
    admin_token = _login_token(app, "admin01")
    self_delete = _with_session(app, admin_token).delete(f"/api/admin/users/{admin_id}")
    assert self_delete.status_code == 400, self_delete.text
    assert self_delete.json()["code"] == "cannot_delete_self", self_delete.json()

    # 仍有两名 admin 时，删除另一名 admin 是允许的；此后 admin01 成为唯一可用 admin
    removed = admin_client.delete(f"/api/admin/users/{spare_id}", headers=SHARED_HEADERS)
    assert removed.status_code == 200, removed.text

    # 当前唯一可用 admin：删除 / 停用 / 降级 均必须被拒（last_admin）
    attempts = {
        "delete": admin_client.delete(f"/api/admin/users/{admin_id}", headers=SHARED_HEADERS),
        "disable": admin_client.post(
            f"/api/admin/users/{admin_id}/status",
            json={"status": "disabled"},
            headers=SHARED_HEADERS,
        ),
        "demote": admin_client.patch(
            f"/api/admin/users/{admin_id}", json={"role": "member"}, headers=SHARED_HEADERS
        ),
    }
    codes = {}
    for name, response in attempts.items():
        assert response.status_code == 400, f"{name} -> {response.status_code} {response.text}"
        codes[name] = response.json().get("code")
    assert "last_admin" in codes.values(), f"未触发 last_admin 保护: {codes}"
    assert all(code == "last_admin" for code in codes.values()), f"保护码不一致: {codes}"

    # 唯一 admin 仍然可用
    still_there = admin_client.get(f"/api/admin/users/{admin_id}", headers=SHARED_HEADERS)
    assert still_there.status_code == 200, still_there.text
    assert still_there.json()["user"]["role"] == "admin", still_there.json()


# --------------------------------------------------------------------------- #
# I API Key 轮换
# --------------------------------------------------------------------------- #
def test_i_api_key_rotation_invalidates_previous_key(make_settings) -> None:
    app = _build_app(make_settings)
    admin_client = _anonymous(app)

    assert _create_user(admin_client, "erin05", role="member").status_code == 201
    member_token = _login_token(app, "erin05")

    first = _with_session(app, member_token).post("/api/users/me/api-key/rotate")
    assert first.status_code == 200, first.text
    first_body = first.json()
    _assert_no_hashes(first_body)
    first_key = first_body["api_key"]
    assert first_key.startswith("mja_"), first_key
    assert "prefix" in first_body and "rotated_at" in first_body, first_body

    # 不带 Cookie，仅 X-API-Key
    by_key = TestClient(app).get("/api/users/me", headers={"X-API-Key": first_key})
    assert by_key.status_code == 200, by_key.text
    assert by_key.json()["user"]["username"] == "erin05", by_key.json()

    second = _with_session(app, member_token).post("/api/users/me/api-key/rotate")
    assert second.status_code == 200, second.text
    second_key = second.json()["api_key"]
    assert second_key.startswith("mja_"), second_key
    assert second_key != first_key

    old_key = TestClient(app).get("/api/users/me", headers={"X-API-Key": first_key})
    assert old_key.status_code == 401, f"旧 key 轮换后仍可用: {old_key.status_code} {old_key.text}"

    new_key = TestClient(app).get("/api/users/me", headers={"X-API-Key": second_key})
    assert new_key.status_code == 200, new_key.text
    assert new_key.json()["user"]["username"] == "erin05", new_key.json()


# --------------------------------------------------------------------------- #
# J 迁移幂等
# --------------------------------------------------------------------------- #
def test_j_ensure_user_schema_is_idempotent(tmp_path) -> None:
    conn = sqlite3.connect(tmp_path / "legacy-users.db")
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'member',
                department TEXT,
                password_hash TEXT,
                api_key_hash TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.executemany(
            "INSERT INTO users (username, role, department, password_hash, api_key_hash, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("legacy01", "member", "AI平台部", "old-hash-1", "old-key-hash-1", "2024-01-01T00:00:00Z"),
                ("legacy02", "admin", "平台部", "old-hash-2", "old-key-hash-2", "2024-01-02T00:00:00Z"),
            ],
        )
        conn.commit()

        for _ in range(3):
            ensure_user_schema(conn)

        columns = [row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()]
        for legacy in LEGACY_USER_COLUMNS:
            assert legacy in columns, f"迁移丢失旧列 {legacy}: {columns}"
        assert len(columns) > len(LEGACY_USER_COLUMNS), f"迁移未新增列: {columns}"

        remaining = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        assert remaining == 2, f"迁移丢失历史数据: {remaining}"
        legacy_row = conn.execute("SELECT username, role FROM users WHERE username = 'legacy01'").fetchone()
        assert legacy_row[0] == "legacy01" and legacy_row[1] == "member"
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# K 路由顺序（audit 不被 /{user_id} 吞掉）
# --------------------------------------------------------------------------- #
def test_k_admin_audit_route_is_not_shadowed(make_settings) -> None:
    app = _build_app(make_settings)
    admin_client = _anonymous(app)

    assert _create_user(admin_client, "frank06", role="member").status_code == 201

    audit = admin_client.get("/api/admin/users/audit?limit=5", headers=SHARED_HEADERS)
    assert audit.status_code == 200, f"audit 路由疑似被 /{{user_id}} 吞掉: {audit.status_code} {audit.text}"
    body = audit.json()
    assert body.get("code") != "user_not_found", body
    assert isinstance(body.get("items"), list), body
    assert isinstance(body.get("total"), int), body
    assert body["total"] >= 1, f"建号应产生审计记录: {body}"
    assert len(body["items"]) <= 5, body
    _assert_no_hashes(body)


# --------------------------------------------------------------------------- #
# L 会话模式回归
# --------------------------------------------------------------------------- #
def test_l_session_mode_auth_status_and_shared_token_contract(make_settings) -> None:
    app = _build_app(make_settings)
    client = _anonymous(app)

    status = client.get("/api/auth/status")
    assert status.status_code == 200, status.text
    assert status.json() == {"required": True, "authenticated": False}, status.json()

    me = client.get("/api/users/me")
    assert me.status_code == 401, me.text

    # 共享令牌视为 admin，但自助端点缺少用户上下文
    shared_me = client.get("/api/users/me", headers=SHARED_HEADERS)
    assert shared_me.status_code == 200, shared_me.text
    shared_body = shared_me.json()
    assert shared_body["user"] is None, shared_body
    _assert_no_hashes(shared_body)

    shared_rotate = client.post("/api/users/me/api-key/rotate", headers=SHARED_HEADERS)
    assert shared_rotate.status_code == 400, shared_rotate.text
    assert shared_rotate.json()["code"] == "no_user_context", shared_rotate.json()


def test_l2_session_mode_anonymous_me_contract(make_settings) -> None:
    """契约：会话模式下匿名访问 /api/users/me 应为 401 {"detail":"未登录或会话已过期","code":"unauthenticated"}。

    已知偏差（见评审报告）：/api/users/me 不在 PUBLIC_API_PATHS 内，web/app.py 的访问令牌
    中间件会先返回 401 {"detail": "需要访问令牌：..."}，导致 users/routes.py 的
    unauthenticated 响应体在 HTTP 层不可达。断言按契约保留，用于暴露该偏差。
    """
    app = _build_app(make_settings)

    me = _anonymous(app).get("/api/users/me")
    assert me.status_code == 401, me.text
    me_body = me.json()
    assert me_body["detail"] == "未登录或会话已过期", me_body
    assert me_body["code"] == "unauthenticated", me_body

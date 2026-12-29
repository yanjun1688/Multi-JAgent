"""前端外壳与静态资源契约测试（NFR-003 / NFR-005 / NFR-006 / NFR-007、contracts.md §3）。

断言面：同源四件套（`/` + `/static/styles.css` + `/static/app.js`）、DOM 锚点、
可访问性语义、响应式与 reduced-motion、转义与无外链，以及前端引用的接口在
`/openapi.json` 中真实存在。全部走真实 HTTP（TestClient），不读进程内变量。
"""
from __future__ import annotations

import re

import pytest

from conftest import ok

# 前端契约锚点（contracts.md §3.2 / index.html 静态外壳）
SHELL_ANCHORS = (
    'id="app"',
    "data-app",
    'href="#main-content"',
    'id="main-content"',
    'id="toast-region"',
    'id="toast"',
    'role="status"',
    'role="alert"',
    'id="error-banner"',
    'id="nav-my-tickets"',
    'id="nav-workbench"',
    'id="nav-overview"',
    'href="/static/styles.css"',
    'src="/static/app.js"',
    'lang="zh-CN"',
    'name="viewport"',
)

# 前端必须真实调用的接口（与 /openapi.json 交叉核对）
FRONTEND_ENDPOINTS = (
    "/api/auth/login",
    "/api/auth/me",
    "/api/auth/logout",
    "/api/auth/demo-accounts",
    "/api/tickets",
    "/api/metrics/overview",
    "/api/users",
)

OPENAPI_REQUIRED_PATHS = (
    "/api/health",
    "/api/auth/login",
    "/api/auth/me",
    "/api/auth/demo-accounts",
    "/api/tickets",
    "/api/tickets/{code}",
    "/api/tickets/{code}/claim",
    "/api/tickets/{code}/priority",
    "/api/tickets/{code}/assign",
    "/api/tickets/{code}/resolve",
    "/api/tickets/{code}/close",
    "/api/tickets/{code}/reopen",
    "/api/tickets/{code}/comments",
    "/api/metrics/overview",
    "/api/users",
)


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    """模块级只读资源缓存：匿名客户端拉取首页与两个静态文件。"""
    from fastapi.testclient import TestClient

    from app.main import create_app

    db = tmp_path_factory.mktemp("ui") / "ui.db"
    with TestClient(create_app(db)) as client:
        html = client.get("/")
        css = client.get("/static/styles.css")
        js = client.get("/static/app.js")
        openapi = client.get("/openapi.json")
    for resp in (html, css, js, openapi):
        assert resp.status_code == 200, f"{resp.request.url} → {resp.status_code}"
    return {
        "html": html.text,
        "css": css.text,
        "js": js.text,
        "openapi": openapi.json(),
        "html_headers": dict(html.headers),
        "css_headers": dict(css.headers),
        "js_headers": dict(js.headers),
    }


def test_home_shell_anchors_and_role_nav_defaults(assets):
    html = assets["html"]
    missing = [a for a in SHELL_ANCHORS if a not in html]
    assert not missing, f"首页缺少契约锚点: {missing}"
    assert '<div id="app"' in html
    # 角色未解锁的工作台/概览入口默认 hidden（越权入口不渲染，AC-018）
    for anchor in ('id="nav-workbench"', 'id="nav-overview"'):
        tag = re.search(r"<a[^>]*" + re.escape(anchor) + r"[^>]*>", html)
        assert tag, f"未找到导航节点 {anchor}"
        assert "hidden" in tag.group(0), f"{anchor} 应默认 hidden，由角色解锁"
    # 员工可见入口不隐藏
    mine = re.search(r'<a[^>]*id="nav-my-tickets"[^>]*>', html)
    assert mine and "hidden" not in mine.group(0)
    assert 'id="nav-new-ticket"' in html
    assert assets["html_headers"].get("content-type", "").startswith("text/html")


def test_static_assets_content_type_and_missing_asset_404(assets, api):
    assert assets["css_headers"].get("content-type", "").startswith("text/css")
    assert "javascript" in assets["js_headers"].get("content-type", "")
    assert len(assets["css"]) > 2000 and len(assets["js"]) > 2000
    # 不存在的静态资源返回 404，不得回落到首页 HTML
    missing = api.get("/static/not-exists.js")
    assert missing.status_code == 404
    # 同源：静态资源不得重定向到跨域地址
    for resp in (api.get("/"), api.get("/static/styles.css"), api.get("/static/app.js")):
        assert "location" not in {k.lower() for k in resp.headers}
    # 任何 /static/* 都必须落在 app/static 内（禁止路径穿越）
    escaped = api.get("/static/../app/main.py")
    assert escaped.status_code in (400, 404)


def test_no_external_resources_or_cdn(assets):
    html, css, js = assets["html"], assets["css"], assets["js"]
    # 外链脚本/样式/字体：src|href 指向绝对 URL 或协议相对 URL
    assert not re.search(r'(?:src|href)\s*=\s*["\'](?:https?:)?//', html, re.I), "首页存在外链资源"
    assert not re.search(r"url\(\s*[\"']?(?:https?:)?//", css, re.I), "CSS 存在外链资源"
    assert "@import" not in css, "CSS 不得使用 @import 外链"
    for name, text in (("index.html", html), ("styles.css", css), ("app.js", js)):
        lowered = text.lower()
        for marker in ("fonts.googleapis", "fonts.gstatic", "cdn.jsdelivr", "unpkg.com", "cdnjs"):
            assert marker not in lowered, f"{name} 引用了外部资源 {marker}"
        assert "http://" not in lowered and "https://" not in lowered, f"{name} 出现外部 URL"


def test_app_js_escape_helpers_and_no_eval(assets):
    js = assets["js"]
    assert "escapeHtml" in js, "缺少 escapeHtml 转义函数"
    assert js.count("escapeHtml(") >= 5, "escapeHtml 未被广泛使用"
    assert "escapeMultiline" in js or "textContent" in js
    assert "new Function(" not in js
    assert not re.search(r"(?<![\w.])eval\s*\(", js), "app.js 不得使用 eval"
    assert "document.write" not in js

    # 关键交互锚点由 JS 渲染，必须存在（前端契约 §3.2）
    for token in ("list-count", "ticket-list", "ticket-form", "ticket-detail", "comment-form", "forbidden"):
        assert token in js, f"app.js 缺少渲染锚点 {token}"


def test_dialog_a11y_semantics_and_closed_readonly_copy(assets):
    js = assets["js"]
    # 浮层：role=dialog + aria-modal + Esc 关闭 + 焦点管理
    assert "aria-modal" in js, "浮层缺少 aria-modal"
    assert '"dialog"' in js or "'dialog'" in js, "浮层缺少 role=dialog"
    assert "Escape" in js, "浮层缺少 Esc 键关闭"
    assert "aria-labelledby" in js or "aria-label" in js, "浮层缺少可访问名称"
    assert "focus" in js.lower(), "缺少焦点管理（打开聚焦/关闭回归）"
    # closed 只读文案（AC-014）
    assert "工单已关闭" in js, "缺少 closed 只读提示文案"
    # 写操作区不得因界面入口泄露给无权角色：需要存在误导/越权兜底文案
    assert "权限" in js, "缺少无权访问的可读提示"


def test_styles_accessibility_and_responsive_tokens(assets):
    css = assets["css"]
    assert ":focus-visible" in css, "缺少可见焦点样式（NFR-005）"
    assert "prefers-reduced-motion" in css, "缺少 reduced-motion 适配"
    assert re.search(r"max-width:\s*640px", css), "缺少 640px 窄屏折卡片断点（NFR-006）"
    assert re.search(r"max-width:\s*1023px", css), "缺少桌面/平板断点"
    assert "overflow-wrap" in css and re.search(r"min-width:\s*0", css), "缺少防横向溢出规则"
    assert ".sr-only" in css, "缺少 sr-only 工具类"
    assert "[data-status" in css and "[data-priority" in css and "[data-sla" in css, (
        "状态/优先级/SLA 语义选择器缺失"
    )
    assert "44px" in css, "窄屏点击目标应 ≥44px"
    # 令牌：主题变量集中声明
    assert ":root" in css and "--color-" in css
    # 禁止把状态颜色写成唯一区分手段：徽标需由伪元素补符号（NFR-005）
    assert "::before" in css or "::after" in css, "徽标缺少符号编码（颜色之外的第二编码）"


def test_status_and_priority_labels_are_text_not_color_only(assets):
    js = assets["js"]
    for label in ("新建", "处理中", "已解决", "已关闭"):
        assert label in js, f"缺少状态中文文字 {label}"
    for label in ("紧急", "高", "中", "低"):
        assert label in js, f"缺少优先级中文文字 {label}"
    assert "SLA" in js, "缺少 SLA 展示文案"
    assert "内部备注" in js, "缺少内部备注标记文案（AC-012）"
    # 中文空态/错误提示（AC-005）
    assert re.search(r"暂无|没有找到|未找到|暂无匹配", js), "缺少中文空态提示"
    assert not re.search(r">\s*(No data|Empty|Loading)\s*<", js, re.I)


def test_frontend_endpoints_and_hash_routes_match_real_api(assets):
    js = assets["js"]
    for endpoint in FRONTEND_ENDPOINTS:
        assert endpoint in js, f"app.js 未调用 {endpoint}"
    for action in ("/claim", "/priority", "/assign", "/resolve", "/close", "/reopen", "/comments"):
        assert action in js, f"app.js 缺少状态动作 {action}"
    for route in ("#/workbench", "#/my-tickets", "#/tickets/new", "#/overview"):
        assert route in js, f"app.js 缺少 hash 路由 {route}"
    assert "data-drill" in js and "data-metric" in js, "概览下钻锚点缺失（AC-016）"

    paths = assets["openapi"].get("paths", {})
    missing = [p for p in OPENAPI_REQUIRED_PATHS if p not in paths]
    assert not missing, f"/openapi.json 缺少契约端点: {missing}"
    assert "/api/health" in paths
    # 健康检查在 openapi 中至少暴露 GET
    assert "get" in {m.lower() for m in paths["/api/health"].keys()}
    # 动作端点必须为 POST（写操作不得用 GET 暴露）
    for suffix in ("claim", "priority", "assign", "resolve", "close", "reopen"):
        path = f"/api/tickets/{{code}}/{suffix}"
        methods = {m.lower() for m in paths[path].keys()}
        assert "post" in methods, f"{path} 必须以 POST 暴露"

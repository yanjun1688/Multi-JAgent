"""前后端分离契约测试。

后端（``src/multijagent/web``）只提供 ``/api/*``、``/api/docs`` 与 ``/openapi.json``；
前端是独立的 ``frontend/``（Vite）工程。本文件：

A. 校验后端 HTTP 行为不再托管前端页面/静态资源；
B. 校验后端源码与打包配置不再携带前端资源；
C. 迁移原先挂在静态资源断言里的前端安全/可访问性必需项（断言强度不降低）；
D. 若已构建 ``frontend/dist``，校验构建产物契约（未构建则 skip）；
E. 补齐 SSE 流与 Cookie 登录链路在“后端只做 API”后的连通性契约。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multijagent.models import TaskBrief
from multijagent.service import RunService
from multijagent.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND_WEB_APP = ROOT / "src" / "multijagent" / "web" / "app.py"

# 原静态断言中要求存在的安全 / 可访问性 / 契约片段（不得删减）。
APP_JS_REQUIRED = (
    # XSS 转义函数去重后改为引用 constants.js 的同名实现（不再本地重定义）。
    "const escapeHtml = window.MJ.constants.escapeHtml",
    "escapeHtml(run.title)",
    'sandbox=""',
    "renderMarkdown",
    "MJBLOCKPLACEHOLDER",
    'role="dialog"',
    'aria-modal="true"',
    "/api/runs",
    "/api/artifacts/",
    "artifact-mode",
    "window.addEventListener('hashchange'",
)
APP_JS_FORBIDDEN = (
    "eval(",
    "new Function(",
    "innerHTML = record.content",
    "cdn.jsdelivr",
    "unpkg.com",
    'fetch("http',
    "fetch('http",
    'src="http',
    'href="http',
)
STYLES_CSS_REQUIRED = (
    ":focus-visible",
    "@media (max-width: 680px)",
    "prefers-reduced-motion",
    ".artifact-drawer",
)


def _client(settings) -> TestClient:
    service = RunService(settings)
    return TestClient(create_app(settings, service=service))


# ---------------------------------------------------------------------------
# A. 后端不再托管前端（HTTP 行为）
# ---------------------------------------------------------------------------


def test_backend_does_not_serve_frontend_assets(settings) -> None:
    with _client(settings) as client:
        assert client.get("/").status_code == 404
        assert client.get("/index.html").status_code == 404
        assert client.get("/static/app.js").status_code == 404
        assert client.get("/static/styles.css").status_code == 404
        assert client.get("/static/index.html").status_code == 404
        assert client.get("/styles.css").status_code == 404
        assert client.get("/app.js").status_code == 404


def test_backend_api_contract_is_intact(settings) -> None:
    with _client(settings) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert client.get("/api/ready").status_code == 200

        meta = client.get("/api/meta").json()
        assert meta["app"] == "Multi-JAgent"
        assert meta["version"] == "2.0.0"
        assert meta["provider"]["provider"] == "demo"
        assert len(meta["subagent_profiles"]) >= 6

        assert client.get("/api/docs").status_code == 200


def test_openapi_exposes_only_api_paths(settings) -> None:
    with _client(settings) as client:
        schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    for expected in (
        "/api/runs",
        "/api/runs/{run_id}/followup",
        "/api/runs/{run_id}/files",
        "/api/artifacts/{artifact_id}",
        "/api/health",
    ):
        assert expected in paths
    # 前后端分离：OpenAPI 里不能再登记页面或静态资源路由。
    assert "/" not in paths
    assert "/static/{path}" not in paths
    assert not [path for path in paths if path.startswith("/static")]
    assert not [path for path in paths if not path.startswith("/api/")]


# ---------------------------------------------------------------------------
# B. 后端源码 / 打包配置不再携带前端资源
# ---------------------------------------------------------------------------


def test_backend_package_carries_no_frontend_assets() -> None:
    assert not (ROOT / "src" / "multijagent" / "web" / "static").exists()
    source = BACKEND_WEB_APP.read_text(encoding="utf-8")
    for forbidden in ("StaticFiles", "FileResponse", "WEB_DIR", "web/static", "index.html"):
        assert forbidden not in source
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "web/static" not in pyproject


# ---------------------------------------------------------------------------
# C. 前端工程契约（只读文件断言，不执行 npm）
# ---------------------------------------------------------------------------


def test_frontend_package_json_declares_vite_scripts() -> None:
    package = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    for script in ("dev", "build", "preview"):
        assert script in package["scripts"]
    assert "vite" in package["devDependencies"]


def test_frontend_vite_config_proxies_api_in_dev_and_preview() -> None:
    candidates = [FRONTEND / name for name in ("vite.config.js", "vite.config.mjs", "vite.config.ts")]
    configs = [path for path in candidates if path.exists()]
    assert configs, "frontend/vite.config.(js|mjs|ts) 缺失"
    text = configs[0].read_text(encoding="utf-8")
    assert "'/api'" in text
    assert "MULTIJ_API_TARGET" in text
    assert "8787" in text
    assert "changeOrigin" in text
    assert "preview" in text  # 预览模式同样代理，避免 preview 下 /api 404


def test_frontend_index_html_is_a_vite_module_entry() -> None:
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert 'id="app"' in html
    assert 'src="/src/main.js"' in html
    assert 'type="module"' in html
    assert "/static/" not in html
    assert 'src="http' not in html
    assert 'href="http' not in html


def test_frontend_main_js_import_order_is_preserved() -> None:
    text = (FRONTEND / "src" / "main.js").read_text(encoding="utf-8")
    assert (
        text.index("./js/constants.js")
        < text.index("./js/inspector.js")
        < text.index("./js/views_workspace.js")
        < text.index("./js/users.js")
        < text.index("./app.js")
    )


def test_frontend_app_js_keeps_xss_and_a11y_hardening() -> None:
    js_files = [*sorted((FRONTEND / "src" / "js").glob("app_*.js")), FRONTEND / "src" / "app.js"]
    javascript = "\n".join(p.read_text(encoding="utf-8") for p in js_files if p.is_file())
    for required in APP_JS_REQUIRED:
        assert required in javascript, f"frontend/src/app.js 缺少 {required!r}"
    for forbidden in APP_JS_FORBIDDEN:
        assert forbidden not in javascript, f"frontend/src/app.js 不应包含 {forbidden!r}"
    assert "cdn." not in javascript.lower(), "前端不得引用第三方 CDN"


def test_frontend_styles_css_keeps_a11y_and_relative_assets() -> None:
    css_files = [FRONTEND / "src" / "styles.css", *sorted((FRONTEND / "src" / "styles").glob("*.css"))]
    css = "\n".join(p.read_text(encoding="utf-8") for p in css_files if p.is_file())
    for required in STYLES_CSS_REQUIRED:
        assert required in css, f"frontend/src/styles.css 缺少 {required!r}"
    assert "/static/" not in css
    assert "./assets/home-backdrop.jpg" in css


def test_frontend_sources_have_no_hardcoded_static_prefix() -> None:
    sources = sorted((FRONTEND / "src").rglob("*.js"))
    assert sources, "frontend/src 下未找到任何 .js 源文件"
    offenders = [
        str(path.relative_to(ROOT)) for path in sources if "/static/" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, f"以下前端源码仍硬编码 /static/ 前缀：{offenders}"


# ---------------------------------------------------------------------------
# D. 构建产物契约（仅在已执行 vite build 时校验）
# ---------------------------------------------------------------------------


def test_frontend_dist_build_artifact_contract() -> None:
    index = FRONTEND / "dist" / "index.html"
    if not index.exists():
        pytest.skip("frontend/dist/index.html 不存在：尚未执行 npm run build，跳过构建产物契约校验")
    html = index.read_text(encoding="utf-8")
    assert 'id="app"' in html
    assert "assets/" in html
    assert re.search(r"assets/[A-Za-z0-9_.-]+-[A-Za-z0-9_-]{6,}\.(js|css)", html), "构建产物缺少带 hash 的 js/css"
    assert "/static/" not in html
    assert 'src="http' not in html
    assert 'href="http' not in html
    assets = FRONTEND / "dist" / "assets"
    assert list(assets.glob("*.js")), "dist/assets 下没有 js 产物"
    assert list(assets.glob("*.css")), "dist/assets 下没有 css 产物"
    assert [p for p in assets.glob("home-backdrop*.jpg")], "dist/assets 下没有 home-backdrop 图片产物"


# ---------------------------------------------------------------------------
# E. 分离后仍需保持的运行时链路：SSE 与 Cookie 登录
# ---------------------------------------------------------------------------


def test_sse_stream_endpoint_still_streams_after_separation(make_settings) -> None:
    """后端仅剩 API，但 SSE 长连接契约必须保持可用。"""
    settings = make_settings()
    service = RunService(settings)
    app = create_app(settings, service=service)
    run = service.create_run(TaskBrief(title="SSE 契约", description="校验分离后 SSE 仍然可用。"))
    service.db.add_event(run["id"], "stage_completed", "契约测试事件")
    # 终止 run，让 events 流在发送 stream_end 后自然结束，避免测试阻塞。
    service.db.finish_run(run["id"], "failed", "模拟失败，用于 SSE 契约测试")
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
        assert "/api/runs/{run_id}/events/stream" in schema["paths"]
        assert client.get("/api/runs/run-missing/events/stream").status_code == 404
        with client.stream("GET", f"/api/runs/{run['id']}/events/stream?after=0") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            body = "\n".join(response.iter_lines())
    assert "stage_completed" in body
    assert "event: stream_end" in body


def test_login_cookie_flow_works_when_backend_only_serves_api(make_settings) -> None:
    """先前的 Cookie 登录测试同时断言了静态资源；这里只补“无页面后端下登录链路完好”。"""
    settings = make_settings(access_token="test-access-token")
    service = RunService(settings)
    service.create_run(TaskBrief(title="Auth Separation", description="分离后登录链路校验。"))
    app = create_app(settings, service=service)
    with TestClient(app) as client:
        assert client.get("/").status_code == 404
        assert client.get("/static/app.js").status_code == 404
        assert client.get("/api/meta").status_code == 401

        login = client.post("/api/auth/login", json={"token": "test-access-token"})
        assert login.status_code == 200
        cookie = login.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "samesite=strict" in cookie
        assert "multij_access=" in cookie
        assert "path=/" in cookie
        assert login.json()["ok"] is True

        # 带 Cookie 即可访问受保护 API；后端依旧不提供任何页面。
        assert client.get("/api/meta").status_code == 200
        assert client.get("/api/runs").status_code == 200
        assert client.get("/").status_code == 404
        assert client.get("/static/app.js").status_code == 404

        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/meta").status_code == 401

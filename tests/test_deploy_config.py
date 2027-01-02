"""Deployment contract tests (pure text assertions, no docker / no network).

These tests read the checked-in deployment artifacts (nginx config, compose file,
CI workflow, frontend package scripts) and assert the security/ops contracts that
the deployment hardening work established. They never start containers or talk to
a network, so they run in any offline environment.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
NGINX_CONF = REPO_ROOT / "deploy" / "nginx" / "frontend.conf"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
FRONTEND_PACKAGE = REPO_ROOT / "frontend" / "package.json"
BUNDLE_BUDGET_SCRIPT = REPO_ROOT / "frontend" / "scripts" / "check-bundle-budget.mjs"

BASELINE_SECURITY_HEADERS = (
    "Content-Security-Policy",
    "Permissions-Policy",
    "Cross-Origin-Opener-Policy",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _location_block(conf: str, header: str) -> str:
    """Slice out one ``location`` block by brace matching (no fragile regex)."""
    start = conf.index(header)
    depth = 0
    for index in range(start, len(conf)):
        char = conf[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return conf[start : index + 1]
    raise AssertionError(f"未找到 `{header}` 对应的闭合大括号")


def test_nginx_sets_baseline_security_headers() -> None:
    conf = _read(NGINX_CONF)
    for header in BASELINE_SECURITY_HEADERS:
        assert header in conf, f"frontend.conf 缺少安全响应头: {header}"


def test_nginx_csp_keeps_sse_connect_src_and_blocks_framing() -> None:
    conf = _read(NGINX_CONF)
    csp_lines = [
        line.strip()
        for line in conf.splitlines()
        if line.strip().startswith("add_header") and "Content-Security-Policy" in line
    ]
    assert csp_lines, "frontend.conf 未声明任何 Content-Security-Policy"
    for line in csp_lines:
        # SSE（/api/runs/{id}/events/stream）依赖同源 connect-src
        assert "connect-src 'self'" in line
        # 禁止被第三方站点 iframe 嵌套
        assert "frame-ancestors 'none'" in line
        assert "object-src 'none'" in line


def test_nginx_repeats_csp_inside_assets_and_index_locations() -> None:
    conf = _read(NGINX_CONF)
    assets_block = _location_block(conf, "location /assets/ {")
    index_block = _location_block(conf, "location = /index.html {")

    for label, block in (("location /assets/", assets_block), ("location = /index.html", index_block)):
        assert block.count("add_header Content-Security-Policy") >= 1, f"{label} 未重复声明 CSP"
        assert "frame-ancestors 'none'" in block, f"{label} 的 CSP 缺少 frame-ancestors"
        assert "connect-src 'self'" in block, f"{label} 的 CSP 缺少 connect-src"
        assert block.count("add_header Permissions-Policy") >= 1, f"{label} 未重复声明 Permissions-Policy"
        assert block.count("add_header Cross-Origin-Opener-Policy") >= 1, f"{label} 未重复声明 COOP"


def test_nginx_keeps_sse_buffering_off_and_spa_try_files() -> None:
    conf = _read(NGINX_CONF)
    assert "proxy_buffering off" in conf
    assert "gzip off" in conf
    assert "try_files" in conf
    assert "try_files $uri $uri/ /index.html;" in conf

    api_block = _location_block(conf, "location /api/ {")
    assert "proxy_pass http://multijagent:8787;" in api_block
    assert "proxy_buffering off" in api_block
    assert "gzip off" in api_block
    # 不得带 URI 部分，避免后端路由漂移（/api/... 原样透传）
    assert "proxy_pass http://multijagent:8787/;" not in api_block


def test_compose_applies_runtime_hardening_and_loopback_ports() -> None:
    compose = _read(COMPOSE_FILE)
    for needle in (
        "security_opt",
        "no-new-privileges:true",
        "cap_drop",
        "pids_limit",
        "mem_limit",
        "127.0.0.1:8787:8787",
        "MULTIJ_ALLOW_SELF_REGISTER",
    ):
        assert needle in compose, f"docker-compose.yml 缺少硬化项: {needle}"


def test_ci_workflow_runs_coverage_e2e_and_docker_contracts() -> None:
    ci = _read(CI_WORKFLOW)
    assert "\t" not in ci, "ci.yml 不允许使用 Tab 缩进"
    assert "--cov-fail-under" in ci
    assert "browser_smoke.py" in ci
    assert "--target frontend" in ci
    assert "schedule" in ci
    assert "quality:" in ci
    assert "package:" in ci


def test_ci_workflow_declares_e2e_and_docker_jobs() -> None:
    ci = _read(CI_WORKFLOW)
    assert "\n  e2e:\n" in ci, "ci.yml 缺少 e2e job"
    assert "\n  docker:\n" in ci, "ci.yml 缺少 docker job"
    # e2e：真实浏览器冒烟 + Playwright 缓存 + 产物回传
    assert "~/.cache/ms-playwright" in ci
    assert "actions/upload-artifact@" in ci
    # docker：两个 target 分别构建，并用 nginx -T 校验配置
    assert "docker build --target backend" in ci
    assert "nginx -T" in ci


def test_frontend_package_scripts_expose_budget_and_keep_syntax_check() -> None:
    package = json.loads(_read(FRONTEND_PACKAGE))
    scripts = package["scripts"]
    assert "budget" in scripts, "frontend/package.json 缺少 budget 脚本"
    assert "check-bundle-budget.mjs" in scripts["budget"]
    assert scripts["check"] == "node scripts/check-syntax.mjs"
    assert scripts["build"] == "vite build"


def test_bundle_budget_script_exists_and_fails_on_overflow() -> None:
    assert BUNDLE_BUDGET_SCRIPT.is_file(), "缺少 frontend/scripts/check-bundle-budget.mjs"
    script = _read(BUNDLE_BUDGET_SCRIPT)
    assert "dist" in script
    assert "process.exit(1)" in script

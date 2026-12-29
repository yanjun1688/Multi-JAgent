#!/usr/bin/env python3
"""DeskFlow 只读冒烟测试。

对运行中的 DeskFlow 实例执行只读 HTTP 检查（全部为 GET，不写入任何业务数据），
逐条打印 PASS/FAIL，全部通过返回退出码 0，否则返回 1。

用法：
    python deploy/smoke_test.py --base-url http://127.0.0.1:8000
    DESKFLOW_BASE_URL=http://127.0.0.1:8765 python deploy/smoke_test.py

检查项（均为 product/contracts.md §2/§5 固定的只读端点）：
1. GET /api/health            → 200 且 JSON status == "ok"
2. GET /                       → 200 text/html 且含 id="app" 与本地静态资源引用
3. GET /openapi.json           → 200 且 paths 含 /api/health、/api/tickets
4. GET /static/styles.css      → 200 且 Content-Type 为 CSS
5. GET /static/app.js          → 200 且 Content-Type 为 JavaScript
6. GET /api/auth/demo-accounts → 200 且 accounts 为含 4 个字段的演示账号列表

依赖：httpx（见 requirements.txt）。
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Callable

try:
    import httpx
except ModuleNotFoundError:  # pragma: no cover - 仅缺少依赖时触发
    print("FAIL  缺少依赖 httpx，请先执行：python -m pip install -r requirements.txt")
    raise SystemExit(2)

DEFAULT_BASE_URL = os.environ.get("DESKFLOW_BASE_URL", "http://127.0.0.1:8000")
DEMO_ACCOUNT_KEYS = {"username", "password", "display_name", "role"}


def _json(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
    except ValueError as exc:
        raise AssertionError(f"响应不是合法 JSON：{exc}") from exc
    assert isinstance(data, dict), f"响应 JSON 顶层不是对象：{type(data).__name__}"
    return data


def check_health(client: httpx.Client) -> str:
    resp = client.get("/api/health")
    assert resp.status_code == 200, f"状态码 {resp.status_code}，期望 200"
    data = _json(resp)
    assert data.get("status") == "ok", f"status={data.get('status')!r}，期望 'ok'"
    return f"status=ok version={data.get('version')}"


def check_index(client: httpx.Client) -> str:
    resp = client.get("/")
    assert resp.status_code == 200, f"状态码 {resp.status_code}，期望 200"
    ctype = resp.headers.get("content-type", "")
    assert "text/html" in ctype, f"Content-Type={ctype!r}，期望含 text/html"
    html = resp.text
    assert 'id="app"' in html, '首页 HTML 未包含 id="app"'
    assert "/static/styles.css" in html and "/static/app.js" in html, (
        "首页未引用 /static/styles.css 与 /static/app.js"
    )
    return f"html={len(html)}B 含 id=\"app\" 与本地静态资源引用"


def check_openapi(client: httpx.Client) -> str:
    resp = client.get("/openapi.json")
    assert resp.status_code == 200, f"状态码 {resp.status_code}，期望 200"
    data = _json(resp)
    paths = data.get("paths") or {}
    assert "/api/health" in paths, "openapi.json 的 paths 缺少 /api/health"
    assert "/api/tickets" in paths, "openapi.json 的 paths 缺少 /api/tickets"
    assert "get" in paths["/api/health"], "/api/health 未声明 GET 方法"
    return f"paths={len(paths)} 含 /api/health 与 /api/tickets"


def _check_asset(client: httpx.Client, path: str, expect_type: str) -> str:
    resp = client.get(path)
    assert resp.status_code == 200, f"{path} 状态码 {resp.status_code}，期望 200"
    ctype = resp.headers.get("content-type", "")
    assert expect_type in ctype, f"{path} Content-Type={ctype!r}，期望含 {expect_type}"
    assert len(resp.content) > 0, f"{path} 响应体为空"
    return f"{len(resp.content)}B type={ctype.split(';')[0].strip()}"


def check_demo_accounts(client: httpx.Client) -> str:
    resp = client.get("/api/auth/demo-accounts")
    assert resp.status_code == 200, f"状态码 {resp.status_code}，期望 200"
    data = _json(resp)
    accounts = data.get("accounts")
    assert isinstance(accounts, list), "accounts 不是数组"
    assert accounts, "accounts 为空：实例未写入种子数据（请确认以默认 seed=True 启动）"
    for acc in accounts:
        assert isinstance(acc, dict), "accounts 元素不是对象"
        missing = DEMO_ACCOUNT_KEYS - set(acc.keys())
        assert not missing, f"演示账号缺少字段 {sorted(missing)}"
    return f"accounts={len(accounts)}"


CHECKS: list[tuple[str, Callable[[httpx.Client], str]]] = [
    ("GET /api/health", check_health),
    ("GET / 首页含 #app", check_index),
    ("GET /openapi.json 含 /api/health", check_openapi),
    ("GET /static/styles.css", lambda c: _check_asset(c, "/static/styles.css", "text/css")),
    ("GET /static/app.js", lambda c: _check_asset(c, "/static/app.js", "javascript")),
    ("GET /api/auth/demo-accounts", check_demo_accounts),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeskFlow 只读冒烟测试")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"实例地址，默认 {DEFAULT_BASE_URL}（也可用环境变量 DESKFLOW_BASE_URL 指定）",
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="单请求超时秒数，默认 10")
    args = parser.parse_args(argv)

    base_url = args.base_url.rstrip("/")
    print(f"DeskFlow 冒烟测试 → {base_url}")
    failures = 0
    try:
        with httpx.Client(base_url=base_url, timeout=args.timeout, follow_redirects=False) as client:
            for name, fn in CHECKS:
                try:
                    detail = fn(client)
                except AssertionError as exc:
                    failures += 1
                    print(f"FAIL  {name}  — {exc}")
                except httpx.HTTPError as exc:
                    failures += 1
                    print(f"FAIL  {name}  — 请求失败：{exc.__class__.__name__}: {exc}")
                else:
                    print(f"PASS  {name}  — {detail}")
    except httpx.HTTPError as exc:
        print(f"FAIL  无法连接 {base_url}  — {exc.__class__.__name__}: {exc}")
        return 1

    total = len(CHECKS)
    print(f"结果：{total - failures}/{total} 通过，{failures} 失败")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

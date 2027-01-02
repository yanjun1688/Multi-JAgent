"""BUG-UI-SYNC-01 前端状态同步修复的 pytest 桥接测试。

把 ``frontend/scripts/check-ui-sync.mjs``（纯 Node ESM 断言脚本，覆盖
``ui_sync.js`` 的 ``runView`` / ``needsResync`` / ``shouldResubscribe`` /
``shouldCloseStream`` 真值表）作为子进程跑一遍，再补一组静态断言确认修复
真的落在 ``frontend/src/app.js`` 与 ``frontend/src/js/ui_sync.js``：

  ① 顶部徽章 / 左侧会话列表 / 底部输入框状态栏共用同一个视图模型；
  ② 焦点 + 可见性 + 低频轮询触发同步，``pageshow`` 不再因「本地以为是终态」直接 return；
  ③ 后端回到 running/queued 时会重建 SSE 订阅、终态时会关流。

本机没有 node 时 pytest 会 skip，不会让 CI 变红。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "frontend" / "scripts" / "check-ui-sync.mjs"
APP_JS = REPO_ROOT / "frontend" / "src" / "app.js"
UI_SYNC_JS = REPO_ROOT / "frontend" / "src" / "js" / "ui_sync.js"
MAIN_JS = REPO_ROOT / "frontend" / "src" / "main.js"
PACKAGE_JSON = REPO_ROOT / "frontend" / "package.json"


@pytest.fixture(scope="module")
def app_source() -> str:
    assert APP_JS.is_file(), f"未找到 {APP_JS}"
    files = [*sorted((REPO_ROOT / "frontend" / "src" / "js").glob("app_*.js")), APP_JS]
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in files)


@pytest.fixture(scope="module")
def ui_sync_source() -> str:
    assert UI_SYNC_JS.is_file(), f"未找到 {UI_SYNC_JS}"
    return UI_SYNC_JS.read_text(encoding="utf-8", errors="replace")


def test_ui_sync_node_script_passes() -> None:
    """node 侧真值表断言：runView / needsResync / shouldResubscribe / shouldCloseStream。"""
    assert SCRIPT.is_file(), f"未找到前端状态同步断言脚本：{SCRIPT}"
    node = shutil.which("node")
    if not node:
        pytest.skip("本机未安装 node，跳过前端状态同步断言脚本")
    proc = subprocess.run(
        [node, str(SCRIPT)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, (
        f"check-ui-sync.mjs 退出码 {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "ui sync ok" in proc.stdout, f"缺少成功标记，stdout={proc.stdout!r}"


def test_ui_sync_exports_pure_helpers(ui_sync_source: str) -> None:
    """纯函数层必须真的导出这几个判定函数（否则 app.js 的调用就是空壳）。"""
    for name in ("function runView", "function needsResync", "function shouldResubscribe", "function shouldCloseStream"):
        assert name in ui_sync_source, f"ui_sync.js 缺少 {name}"
    assert "window.MJ.uiSync" in ui_sync_source, "ui_sync.js 未挂到 window.MJ.uiSync"


def test_three_surfaces_share_one_view_model(app_source: str) -> None:
    """三处渲染点（侧栏 / 顶部徽章 / 输入框状态栏）都走同一个 currentRunView()。"""
    assert "function currentRunView(" in app_source, "app.js 缺少统一视图模型 currentRunView()"
    # 视图模型自身走 uiSync.runView，并把任务账本归属校验交给纯函数
    assert "runView(run, state.tasks, state.tasksLoadedForRun, runId" in app_source, (
        "currentRunView 未把 tasks / tasksLoadedForRun 交给 runView 做归属校验"
    )
    # 三个渲染函数都必须调用它
    for fn in ("function renderSidebar(", "function renderTopHeader(", "function renderChatView("):
        start = app_source.find(fn)
        assert start >= 0, f"app.js 缺少 {fn}"
        # 取该函数后的 6000 字符窗口，确认内部引用了 currentRunView()
        window = app_source[start : start + 6000]
        assert "currentRunView()" in window, f"{fn} 未使用统一视图模型 currentRunView()"
    # 选中行优先用权威详情（currentRunView），非选中行才用列表 stub
    assert "curView && curView.id === r.id" in app_source, (
        "会话列表未按「选中行用权威视图模型、非选中行用列表数据」区分"
    )


def test_task_counts_never_leak_from_previous_run(ui_sync_source: str) -> None:
    """任务计数必须校验账本归属：tasksLoadedForRun !== 当前 runId 时不得显示上个 run 的计数。"""
    assert "tasksLoadedForRun === rid" in ui_sync_source or "tasksLoadedForRun === runId" in ui_sync_source, (
        "runView 未校验任务账本归属（tasksLoadedForRun）"
    )
    assert "…/…" in ui_sync_source, "未就绪时应有占位计数（…/…）"


def test_focus_visibility_and_polling_wired(app_source: str) -> None:
    """重新获得焦点、页面恢复可见、低频轮询都要触发同步。"""
    assert "visibilitychange" in app_source, "缺少 visibilitychange 监听"
    assert "addEventListener('focus'" in app_source or 'addEventListener("focus"' in app_source, (
        "缺少 window focus 监听"
    )
    assert "setInterval(" in app_source, "缺少低频后台轮询 setInterval"
    assert "SYNC_POLL_MS" in app_source, "轮询间隔未走 SYNC_POLL_MS 常量"
    # 轮询在页面隐藏 / 已卸载时应跳过（不空转）
    assert "document.hidden" in app_source, "轮询未在页面隐藏时跳过"
    assert "syncSelectedRun" in app_source, "缺少统一的 syncSelectedRun() 同步入口"


def test_pageshow_no_longer_short_circuits_on_local_terminal(app_source: str) -> None:
    """旧根因：pageshow 里「本地以为是终态就 return」导致外部续跑后不再同步。"""
    assert "reason: 'pageshow'" in app_source or 'reason: "pageshow"' in app_source, (
        "pageshow 未走 syncSelectedRun({ reason: 'pageshow' })"
    )
    start = app_source.find("addEventListener('pageshow'")
    if start < 0:
        start = app_source.find('addEventListener("pageshow"')
    assert start >= 0, "app.js 缺少 pageshow 监听"
    # 只看 pageshow 处理器自己的代码块（到下一个 window.addEventListener 或 syncSelectedRun 调用为止）
    handler_end = app_source.find("syncSelectedRun(", start)
    assert handler_end > start, "pageshow 处理器未调用 syncSelectedRun"
    handler = app_source[start : handler_end + len("syncSelectedRun({ reason: 'pageshow' });")]
    # 注释里提到旧实现（说明修复原因）是允许的，这里只检查**可执行代码行**。
    code_lines = [
        ln for ln in handler.splitlines() if ln.strip() and not ln.strip().startswith(("//", "/*", "*"))
    ]
    assert "streamRunIsTerminal" not in "\n".join(code_lines), (
        "pageshow 处理器仍以 streamRunIsTerminal 短路（BUG-UI-SYNC-01 根因之一未消除）"
    )


def test_resync_and_stream_reconcile_wired(app_source: str) -> None:
    """同步结果要驱动：重拉详情/任务/消息流，并按后端状态重建或关闭 SSE。"""
    assert "needsResync(" in app_source, "app.js 未调用 needsResync 判定是否需要同步"
    assert "shouldResubscribe(" in app_source, "app.js 未调用 shouldResubscribe 判定是否重建 SSE"
    assert "shouldCloseStream(" in app_source, "app.js 未调用 shouldCloseStream 判定是否关流"
    assert "attachStream(" in app_source, "未重建 SSE 订阅（attachStream）"
    assert "syncInFlight" in app_source, "同步缺少防重入标记 syncInFlight"


def test_ui_sync_loaded_before_app_in_main_js() -> None:
    """ui_sync.js 必须在 constants 之后、inspector/app 之前被加载（app.js 依赖它）。"""
    assert MAIN_JS.is_file(), f"未找到 {MAIN_JS}"
    main = MAIN_JS.read_text(encoding="utf-8", errors="replace")
    assert "./js/ui_sync.js" in main, "main.js 未 import ui_sync.js"
    order = [
        main.index("./js/constants.js"),
        main.index("./js/ui_sync.js"),
        main.index("./js/inspector.js"),
        main.index("./app.js"),
    ]
    assert order == sorted(order), (
        f"main.js 的 import 顺序应为 constants → ui_sync → inspector → app，实际位置 {order}"
    )


def test_npm_script_registered() -> None:
    """npm run test:sync 可复现该断言。"""
    payload = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    scripts = payload.get("scripts") or {}
    assert scripts.get("test:sync") == "node scripts/check-ui-sync.mjs", (
        f"frontend/package.json 缺少 test:sync 脚本：{scripts.get('test:sync')!r}"
    )

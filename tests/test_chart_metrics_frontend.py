"""BUG-CHART-01 前端图表修复的 pytest 桥接测试。

把 ``frontend/scripts/check-chart-metrics.mjs``（纯 Node ESM 断言脚本）作为子进程跑一遍，
再补一组静态断言确认修复真的落在 ``frontend/src/js/inspector.js`` 里：

  ① 按 agent 分段的 ``series`` + 每条折线带 ``data-agent``；
  ② ``clipPath`` 裁剪与 ``clampPct`` 数值收敛；
  ③ spanMarkers 排序；
  ④ 四色分桶归一化（buckets 为 {} / 全 0 时回落默认权重）。

本机没有 node 时 pytest 会 skip，不会让 CI 变红。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "frontend" / "scripts" / "check-chart-metrics.mjs"
INSPECTOR_JS = REPO_ROOT / "frontend" / "src" / "js" / "inspector.js"
INSPECTOR_METRICS_JS = REPO_ROOT / "frontend" / "src" / "js" / "inspector_metrics.js"
INSPECTOR_CHART_JS = REPO_ROOT / "frontend" / "src" / "js" / "inspector_chart.js"


@pytest.fixture(scope="module")
def inspector_source() -> str:
    parts = [p for p in (INSPECTOR_METRICS_JS, INSPECTOR_CHART_JS, INSPECTOR_JS) if p.is_file()]
    assert INSPECTOR_JS.is_file(), f"未找到 {INSPECTOR_JS}"
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in parts)


def test_node_script_exists() -> None:
    assert SCRIPT.is_file(), f"未找到前端图表断言脚本：{SCRIPT}"


def test_chart_metrics_node_script_passes() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("本机未安装 node，跳过前端图表断言脚本")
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
        f"check-chart-metrics.mjs 退出码 {proc.returncode}\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "chart metrics ok" in proc.stdout, f"缺少成功标记，stdout={proc.stdout!r}"


def test_inspector_js_has_chart_fix_markers(inspector_source: str) -> None:
    # ① 多代理分段：series 字段 + 每条折线带 data-agent
    assert "series," in inspector_source, "computeTrajectoryMetrics 未返回 series 字段"
    assert 'data-agent="${escapeHtml(agentId)}"' in inspector_source, "折线缺少 data-agent 标记"
    assert "seriesCoords" in inspector_source, "renderContextCacheSvg 未按 series 分段绘制折线"

    # ② SVG 边界：clipPath 裁剪 + clampPct 数值收敛
    assert "clipPath" in inspector_source, "renderContextCacheSvg 未插入 clipPath 裁剪"
    assert 'clip-path="url(#' in inspector_source, "未把折线/柱状放进 clip-path 分组"
    assert "function clampPct" in inspector_source, "缺少 clampPct 百分比收敛函数"
    assert "clampPct(metrics.peakCtxPct)" in inspector_source, "peakCtxPct 未经过 clampPct"
    assert "const padT = 18" in inspector_source, "viewBox 顶部余量 padT 应 ≥ 16"

    # ③ spanMarkers 按位置升序
    assert "atIdx" in inspector_source and "spanMarkers.sort(" in inspector_source, (
        "spanMarkers 未按目标点位置升序排序"
    )

    # ④ 四色分桶归一化（{} / 全 0 回落默认权重，Tools 不再吞掉整根柱子）
    assert "function normalizeBuckets" in inspector_source, "缺少 buckets 归一化函数"
    assert "DEFAULT_BUCKET_SHARES" in inspector_source, "缺少 buckets 缺省权重"
    assert "normalizeBuckets(d.buckets)" in inspector_source, "点位分桶未走归一化"


def test_legend_tooltip_documents_tools_bucket(inspector_source: str) -> None:
    """四色图例的 Tools tooltip 必须与 telemetry.py 口径一致。"""
    assert "工具定义 schema" in inspector_source, "Tools 图例未说明「工具定义 schema」"
    assert "tool_call 参数" in inspector_source, "Tools 图例未说明「tool_call 参数」"
    assert "工具结果" in inspector_source, "Tools 图例未说明「工具结果」"

    telemetry = REPO_ROOT / "src" / "multijagent" / "subagents" / "telemetry.py"
    if not telemetry.is_file():
        pytest.skip("未找到 telemetry.py，跳过前后端口径对照")

    # 口径对照走**行为断言**而不是源码字面量匹配（实现可以重构，口径不能变）：
    # assistant 文本 → history 桶；tool 结果与 tool_calls 参数 → tools 桶。
    from multijagent.subagents.telemetry import _estimate_context_buckets

    messages = [
        {"role": "system", "content": "S" * 400},
        {"role": "user", "content": "U" * 400},
        {"role": "assistant", "content": "A" * 400},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": "{\"path\":\"a.py\"}"}}],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "R" * 400},
    ]
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
    buckets = _estimate_context_buckets(messages, tools)

    assert set(buckets) == {"system", "user", "history", "tools"}, f"四桶键集不符：{sorted(buckets)}"
    assert buckets["history"] > 0, "assistant 文本未计入 history 桶"

    # 钉死「tool_call 参数只进 tools、不进 history」：去掉带 tool_calls 的消息后，
    # tools 桶必须下降、history 桶必须纹丝不动。
    without_tool_calls = [m for m in messages if not m.get("tool_calls")]
    reduced = _estimate_context_buckets(without_tool_calls, tools)
    assert buckets["tools"] - reduced["tools"] > 0, "tool_call 参数未计入 tools 桶"
    assert reduced["history"] == buckets["history"], "tool_call 参数被误计入了 history 桶"
    # tool 结果只进 tools（去掉 role=tool 消息后 tools 桶必须下降）
    without_tool_results = [m for m in messages if m["role"] != "tool"]
    assert buckets["tools"] - _estimate_context_buckets(without_tool_results, tools)["tools"] > 0, (
        "role=tool 的工具结果未计入 tools 桶"
    )
    assert buckets["tools"] > buckets["history"], "工具流量（结果+参数+schema）未计入 tools 桶"
    # 只保留 assistant 文本、去掉工具相关消息后，tools 桶必须显著下降（证明工具流量只进 tools）
    no_tools = [m for m in messages if m["role"] != "tool" and not m.get("tool_calls")]
    assert _estimate_context_buckets(no_tools, [])["tools"] == 0, "无工具时 tools 桶应为 0"

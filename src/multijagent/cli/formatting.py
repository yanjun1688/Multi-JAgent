"""Command line entry point: run, followup, observe, resume and serve the dashboard."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Settings, load_settings
from ..service import RunService

STATUS_LABEL = {
    "queued": "排队中",
    "running": "运行中",
    "completed": "已完成",
    "failed": "失败",
    "interrupted": "已中断",
    "cancelled": "已取消",
    "pending": "待执行",
    "blocked": "阻塞",
}


def _local_time(value: str | None) -> str:
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value


# ---------------------------------------------------------------------------
# 事件流渲染（`run --stream` 与 `chat` REPL 共用的可测试纯函数）
# ---------------------------------------------------------------------------
# 明确不打印的事件类型：token 增量、心跳、流式分片等高频噪声。
_STREAM_SILENT_TYPES = frozenset(
    {
        "llm_delta",
        "llm_stream",
        "token_delta",
        "stream_chunk",
        "shell_chunk",
        "tool_output_chunk",
        "heartbeat",
        "heartbeat_ping",
        "keepalive",
        "ping",
    }
)

# 生命周期 / 编排类事件的固定标签。
_STREAM_LABELS = {
    "run_created": "创建运行",
    "run_started": "运行",
    "run_resumed": "运行恢复",
    "run_followup_queued": "追问排队",
    "run_followup_started": "追问",
    "main_agent_started": "主 Agent 启动",
    "run_completed": "完成",
    "run_failed": "失败",
    "run_cancelled": "已取消",
    "subagent_defined": "定义子代理",
    "subagent_spawned": "子代理派发",
    "subagent_message_sent": "追问子代理",
    "subagent_replied": "子代理回复",
    "subagent_failed": "子代理异常",
    "subagent_cancelled": "子代理取消",
    "context_compacted": "上下文压缩",
    "plan_submitted": "计划",
    "plan_approved": "计划批准",
}


def _clip(text: Any, limit: int = 120) -> str:
    """折叠空白并截断，避免单条事件刷屏。"""
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)] + "…"


def _event_clock(event: dict[str, Any]) -> str:
    """事件时间戳 → 本地 HH:MM:SS（缺失或非法时退回当前时间）。"""
    raw = str(event.get("ts") or "").strip()
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")
        except ValueError:
            pass
    return datetime.now().strftime("%H:%M:%S")


def _summarize_args(args: Any, limit: int = 120) -> str:
    """工具参数摘要（k=v 形式，整体截断）。"""
    if not isinstance(args, dict) or not args:
        return ""
    parts: list[str] = []
    for key, value in args.items():
        rendered = json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else str(value)
        parts.append(f"{key}={_clip(rendered, 60)}")
    return _clip(" ".join(parts), limit)


def _format_stream_event(event: dict[str, Any]) -> str | None:
    """把单个事件渲染成终端文本；返回 ``None`` 表示该事件不打印（如 token 增量/心跳）。

    纯函数：只依赖 event 字典，便于用真值表做单测。
    """
    if not isinstance(event, dict):
        return None
    event_type = str(event.get("type") or "").strip()
    if not event_type or event_type in _STREAM_SILENT_TYPES:
        return None
    clock = _event_clock(event)
    message = _clip(event.get("message") or "", 300)
    data = event.get("data") if isinstance(event.get("data"), dict) else {}

    if event_type == "tool_call":
        tool = str(data.get("tool") or "").strip()
        ok = data.get("ok")
        mark = "✓" if ok else ("✗" if ok is False else "…")
        body = message or (f"调用 {tool}" if tool else "调用工具")
        line = f"[{clock}] [工具{mark}] {body}"
        args_text = _summarize_args(data.get("args"))
        if args_text:
            line += f" · {args_text}"
        return line

    if event_type == "llm_call":
        model = str(data.get("model") or "").strip()
        tokens = data.get("total_tokens")
        detail = " · ".join(part for part in (model, f"{tokens} tokens" if tokens else "") if part)
        return f"[{clock}] [模型调用] {message}" + (f" · {detail}" if detail else "")

    if event_type == "approval_required":
        approval_id = str(data.get("approval_id") or "").strip()
        run_id = str(event.get("run_id") or "").strip()
        head = f"[{clock}] ⚠ 需要人工审批" + (f"（#{approval_id}）" if approval_id else "") + f"：{message}"
        endpoint = f"POST /api/runs/{run_id or '<run_id>'}/approvals/{approval_id or '{approval_id}'}"
        hint = (
            f"          处理方式：在 Web 控制台「审批」面板批准/拒绝，或调用 {endpoint}；"
            "当前进程会阻塞等待审批结果。"
        )
        return head + "\n" + hint

    if event_type == "provider_fallback":
        return f"[{clock}] [模型回退] {message}"

    if event_type == "memory_injected":
        count = data.get("count")
        extra = f"（索引 {count} 条）" if count is not None else ""
        return f"[{clock}] [记忆注入] {message}{extra}"

    if event_type == "memory_used":
        memory_id = str(data.get("memory_id") or "").strip()
        extra = f"（{memory_id}）" if memory_id else ""
        return f"[{clock}] [记忆使用] {message}{extra}"

    if event_type == "context_compacted":
        phase = str(data.get("phase") or "").strip()
        extra = f"（阶段 {phase}）" if phase else ""
        return f"[{clock}] [上下文压缩] {message}{extra}"

    label = _STREAM_LABELS.get(event_type)
    if label:
        return f"[{clock}] [{label}] {message}"

    # 未知事件兜底：给一行摘要（截断），避免静默丢事件，也不至于刷屏。
    return f"[{clock}] [{event_type}] {message or '（无描述）'}"


def _stream_sink(write: Callable[[str], Any] = print) -> Callable[[dict[str, Any]], None]:
    """把事件实时渲染并写出的 sink（`chat` REPL 可注入 write 捕获输出）。"""

    def sink(event: dict[str, Any]) -> None:
        line = _format_stream_event(event)
        if line:
            write(line)

    return sink


def _settings_from_args(args: argparse.Namespace) -> Settings:
    settings = load_settings()
    overrides: dict[str, Any] = {}
    if getattr(args, "provider", None):
        overrides["provider"] = args.provider
    if getattr(args, "command", "") in {"run", "agent", "followup", "chat"}:
        if getattr(args, "allow_shell", False):
            overrides["allow_shell"] = True
        if getattr(args, "max_subagents", None) is not None:
            overrides["max_subagents_per_run"] = max(1, int(args.max_subagents))
        if getattr(args, "max_concurrency", None) is not None:
            overrides["max_concurrent_subagents"] = max(1, int(args.max_concurrency))
    if getattr(args, "port", None) is not None and getattr(args, "command", "") in {"run", "agent"}:
        overrides["deploy_port"] = args.port
    if getattr(args, "host", None):
        overrides["host"] = args.host
    if getattr(args, "command", "") == "dashboard" and getattr(args, "port", None) is not None:
        overrides["port"] = args.port
    return settings.with_overrides(**overrides) if overrides else settings


def _event_printer(verbose: bool = False, stream: bool = False):
    if stream:
        # 流式模式：走 _format_stream_event 的统一格式（逐条实时打印）。
        def stream_sink(event: dict[str, Any]) -> None:
            line = _format_stream_event(event)
            if line:
                print(line, flush=True)

        return stream_sink

    def sink(event: dict[str, Any]) -> None:
        event_type = event.get("type", "")
        message = event.get("message", "")
        if event_type == "main_agent_started":
            print(f"\n[主 Agent] {message}", flush=True)
        elif event_type == "run_followup_started":
            print(f"\n[追问] {message}", flush=True)
        elif event_type == "subagent_defined":
            print(f"[定义子代理] {message}", flush=True)
        elif event_type == "subagent_spawned":
            print(f"  [派发子代理] {message}", flush=True)
        elif event_type == "subagent_message_sent":
            print(f"  [追问子代理] {message}", flush=True)
        elif event_type == "subagent_replied":
            print(f"  [子代理回复] {message}", flush=True)
        elif event_type in {"subagent_failed", "subagent_cancelled"}:
            print(f"  [子代理异常] {message}", flush=True)
        elif event_type in {"run_started", "run_resumed", "run_failed", "run_completed", "run_cancelled"}:
            prefix = {
                "run_completed": "完成",
                "run_failed": "失败",
                "run_cancelled": "已取消",
            }.get(event_type, "运行")
            print(f"[{prefix}] {message}", flush=True)
        elif event_type == "tool_call" and verbose:
            ok = (event.get("data") or {}).get("ok")
            print(f"    · {message} {'✓' if ok else '✗'}", flush=True)

    return sink


def _print_run_summary(run: dict[str, Any], service: RunService, *, write: Callable[[str], Any] = print) -> None:
    write("\n" + "=" * 72)
    write(f"运行  {run['id']}")
    write(f"标题  {run['title']}")
    write(f"状态  {STATUS_LABEL.get(run['status'], run['status'])}    Provider  {run['provider']} / {run['model']}")
    write(f"时间  {_local_time(run.get('started_at'))} → {_local_time(run.get('finished_at'))}")
    total_tok = int(run.get("input_tokens") or 0) + int(run.get("output_tokens") or 0)
    write(f"证据  {len(run.get('artifacts', []))} 个产物 · {run.get('event_count', 0)} 条事件 · {total_tok} tokens")
    write("-" * 72)
    subagents = run.get("subagents", [])
    if not subagents:
        write("（本次运行未创建子代理）")
    for sa in subagents:
        label = STATUS_LABEL.get(sa["status"], sa["status"])
        summary = (sa.get("summary") or sa.get("reply") or "").replace("\n", " ")
        if len(summary) > 54:
            summary = summary[:51] + "…"
        tokens = int(sa.get("input_tokens") or 0) + int(sa.get("output_tokens") or 0)
        write(f"{sa['id']:<14}  {sa['role']:<12}  {sa['agent_type']:<10}  {label:<5}  {sa.get('turns', 0)}轮/{tokens}tok  {summary}")
    if run.get("final_response"):
        write("-" * 72)
        write("主 Agent 最终回复：")
        write(run["final_response"])
    if run.get("error"):
        write("-" * 72)
        write(f"错误  {run['error']}")
    write("-" * 72)
    write(f"工作区  {run.get('workspace_path')}")
    write(f"运行目录  {(Path(service.settings.runs_dir) / run['id']).resolve()}")
    write("=" * 72)



"""Command line entry point: run, followup, observe, resume and serve the dashboard."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import webbrowser
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .config import Settings, load_settings
from .export import build_run_export
from .models import TaskBrief
from .service import STARTER_GOALS, RunService, ServiceError
from .subagents import BUILTIN_PROFILES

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


def _cmd_run(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    raw_goal = (getattr(args, "goal", None) or getattr(args, "task", None) or "").strip()
    try:
        if raw_goal:
            title = (args.title or raw_goal.splitlines()[0][:60]).strip()
            if len(title) < 2:
                title = "SubAgent 任务"
            if len(raw_goal) < 10:
                raw_goal = raw_goal + "（请完成任务目标并给出可验证结果）"
            brief = TaskBrief(title=title, description=raw_goal)
        else:
            brief = TaskBrief.model_validate(STARTER_GOALS[0]["brief"])
        if not args.json:
            print(f"Multi-JAgent · {service.provider_name} / {service.model_label}")
            print(f"目标：{brief.title}")
            if getattr(args, "workspace", None):
                print(f"目标工作区：{Path(args.workspace).expanduser().resolve()}")
        stream = bool(getattr(args, "stream", False))
        if args.json:
            sink = None
        elif stream:
            print("流式模式：实时打印事件流（--stream），结束后输出完整摘要。", flush=True)
            sink = _event_printer(args.verbose, stream=True)
        else:
            sink = _event_printer(args.verbose)
        run = service.start_run(
            brief,
            workspace_path=getattr(args, "workspace", None),
            permission_mode=getattr(args, "permission", "workspace_write"),
            background=False,
            event_sink=sink,
        )
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(run, ensure_ascii=False, indent=2))
    else:
        _print_run_summary(run, service)
    return 0 if run["status"] == "completed" else 1


def _cmd_followup(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        sink = None if args.json else _event_printer(args.verbose)
        run = service.followup_run(
            args.run_id,
            args.message,
            permission_mode=getattr(args, "permission", None),
            background=False,
            event_sink=sink,
        )
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(run, ensure_ascii=False, indent=2))
    else:
        _print_run_summary(run, service)
    return 0 if run["status"] == "completed" else 1


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def dashboard_binding_error(settings: Any) -> str | None:
    """Return a blocking message when the API would be exposed without authentication."""
    host = str(getattr(settings, "host", "") or "").strip().lower()
    if not host or host in _LOOPBACK_HOSTS:
        return None
    if str(getattr(settings, "access_token", "") or "").strip():
        return None
    escape = str(os.environ.get("MULTIJ_ALLOW_INSECURE_NO_AUTH", "")).strip().lower()
    if escape in {"1", "true", "yes", "on"}:
        return None
    return (
        f"拒绝启动：监听非回环地址 {host} 且未设置 MULTIJ_ACCESS_TOKEN，"
        "任何远端都可无鉴权访问管理 API。请设置 MULTIJ_ACCESS_TOKEN，"
        "或改用 127.0.0.1 监听，或显式设置 MULTIJ_ALLOW_INSECURE_NO_AUTH=1 承担风险。"
    )


def _cmd_dashboard(args: argparse.Namespace) -> int:
    from .web.app import create_app

    settings = _settings_from_args(args)
    binding_error = dashboard_binding_error(settings)
    if binding_error:
        print(binding_error, file=sys.stderr)
        return 2
    app = create_app(settings)
    display_host = "127.0.0.1" if settings.host in {"0.0.0.0", "::"} else settings.host
    url = f"http://{display_host}:{settings.port}"
    frontend_url = os.environ.get("MULTIJ_FRONTEND_URL", "http://127.0.0.1:4173").strip() or "http://127.0.0.1:4173"
    print(f"Multi-JAgent API service → {url}（仅 /api/* 与 /openapi.json）")
    print(f"Frontend console → {frontend_url}（请单独启动 frontend/，此进程只提供 API）")
    print(f"Provider: {settings.public_dict()['provider']} · {settings.public_dict()['model']}")
    print("按 Ctrl+C 停止控制台。")
    if args.open:
        webbrowser.open(frontend_url)
    import uvicorn

    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", access_log=False)
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        if args.run_id:
            run = service.get_run(args.run_id)
            if args.json:
                print(json.dumps(run, ensure_ascii=False, indent=2))
            else:
                _print_run_summary(run, service)
        else:
            runs = service.list_runs(limit=args.limit)
            if args.json:
                print(json.dumps(runs, ensure_ascii=False, indent=2))
            else:
                if not runs:
                    print('还没有运行记录。试试：multijagent run --goal "实现一个工具模块并附带测试"')
                for run in runs:
                    print(
                        f"{run['id']}  {STATUS_LABEL.get(run['status'], run['status']):<4}  "
                        f"{run.get('completed_subagents', 0)}/{run.get('subagent_count', 0)} 子代理  "
                        f"{run['artifact_count']:>2} 产物  {_local_time(run['updated_at'])}  {run['title']}"
                    )
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_resume(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        sink = None if args.json else _event_printer(args.verbose)
        run = service.resume_run(args.run_id, background=False, event_sink=sink, note=args.note)
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(run, ensure_ascii=False, indent=2))
    else:
        _print_run_summary(run, service)
    return 0 if run["status"] == "completed" else 1


def _cmd_stop(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        record = service.stop_run(args.run_id)
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(f"已停止运行 {args.run_id} 的本地实例：{record.get('url')}（pid {record.get('pid')}）")
    return 0


def _cmd_cancel(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        run = service.cancel_run(args.run_id)
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if run["status"] == "cancelled":
        print(f"运行 {args.run_id} 已取消。")
    else:
        print(f"取消请求已发送给运行 {args.run_id}；它会在当前模型调用或工具执行结束后安全停止。")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        data, filename = build_run_export(service.db, settings.runs_dir, args.run_id)
    except (KeyError, FileNotFoundError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.output:
        target = Path(args.output).expanduser().resolve()
    else:
        target = (settings.root / "exports" / filename).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(f"交付包已导出：{target}（{len(data) / 1024:.1f} KB）")
    return 0


def _cmd_agents(_args: argparse.Namespace) -> int:
    print("Multi-JAgent 内置 SubAgent 能力矩阵（支持运行中通过 define_subagent 动态扩展）")
    print("-" * 78)
    for profile in BUILTIN_PROFILES.values():
        scope = "只读" if not profile.default_write_scope else ", ".join(profile.default_write_scope)
        print(f"{profile.name:<12}  {profile.display_name:<10}  写权限: {scope}")
        print(f"    职责：{profile.description}")
        print(f"    工具：{', '.join(profile.tools)}")
    return 0


def _port_available(host: str, port: int) -> bool:
    bind_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((bind_host, port))
            return True
    except OSError:
        return False


def _cmd_doctor(args: argparse.Namespace) -> int:
    ok = True
    print("Multi-JAgent doctor")
    print(f"[PASS] Python {sys.version.split()[0]} ({sys.executable})")
    try:
        settings = load_settings()
    except ValueError as exc:
        print(f"[FAIL] 配置错误：{exc}")
        return 1
    print(f"[PASS] 根目录 {settings.root}")
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        probe = settings.data_dir / ".doctor-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        print(f"[PASS] 数据目录可写：{settings.data_dir}")
        print(f"[PASS] 运行目录可用：{settings.runs_dir}")
    except OSError as exc:
        print(f"[FAIL] 目录不可写：{exc}")
        return 1
    try:
        service = RunService(settings)
        all_runs = service.list_runs(limit=500)
        print(f"[PASS] SQLite 可访问：{settings.db_path}（已有 {len(all_runs)} 条运行）")
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] SQLite 初始化失败：{type(exc).__name__}: {exc}")
        ok = False
    public = settings.public_dict()
    if settings.provider == "demo":
        print("[PASS] Provider: demo（离线 SubAgent 回放引擎，无需密钥）")
    elif settings.api_key:
        print(f"[PASS] Provider: openai 兼容 · {settings.base_url} · {settings.model} · API key 已配置")
    else:
        print(f"[WARN] Provider: openai 兼容 · {settings.base_url} · {settings.model} · 未配置 API key")
    print(
        f"[INFO] 编排配置：max_subagent_depth={settings.max_subagent_depth} · "
        f"max_concurrent={settings.max_concurrent_subagents} · max_subagents={settings.max_subagents_per_run} · "
        f"allow_shell={settings.allow_shell} · max_total_tokens={settings.max_total_tokens or '不限额'}"
    )
    if args.live:
        if settings.provider == "demo":
            print("[INFO] --live 跳过：demo provider 不访问网络")
        else:
            live_code = _live_provider_probe(settings)
            if live_code != 0:
                ok = False
    for label, host, port in (
        ("Dashboard", settings.host, settings.port),
        ("部署", settings.deploy_host, settings.deploy_port),
    ):
        if port <= 0:
            print(f"[PASS] {label}：自动选择空闲端口")
        elif _port_available(host, port):
            print(f"[PASS] {label} 端口 {port} 可用")
        else:
            print(f"[WARN] {label} 端口 {port} 被占用")
    docker = shutil.which("docker")
    if docker:
        try:
            probe_run = subprocess.run(
                [docker, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if probe_run.returncode == 0:
                print(f"[PASS] Docker daemon 可用：{probe_run.stdout.strip()}")
            else:
                print("[INFO] Docker daemon 未运行（不影响本地运行）")
        except (OSError, subprocess.TimeoutExpired):
            print("[INFO] Docker 探测超时（不影响本地运行）")
    print(f"[INFO] 配置摘要：{json.dumps(public, ensure_ascii=False)}")
    return 0 if ok else 1


def _live_provider_probe(settings: Settings) -> int:
    """Read-only gateway check: GET /models; never prints credentials."""
    import httpx

    base = settings.base_url.rstrip("/")
    endpoint = base[: -len("/chat/completions")] if base.endswith("/chat/completions") else base
    headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
    try:
        with httpx.Client(timeout=15.0, trust_env=False) as client:
            response = client.get(endpoint + "/models", headers=headers)
        if response.status_code != 200:
            print(f"[FAIL] 模型网关 /models 返回 HTTP {response.status_code}；请检查 LLM_BASE_URL 与 LLM_API_KEY")
            return 1
        try:
            payload = response.json()
            models = [
                str(item.get("id"))
                for item in payload.get("data", [])
                if isinstance(item, dict) and item.get("id")
            ]
        except ValueError:
            print("[WARN] 模型网关已响应，但 /models 返回不是标准 JSON；无法列出模型")
            return 0
        if models and settings.model not in models:
            print(f"[WARN] 网关可用，但模型列表未包含 {settings.model}；可用模型：{', '.join(models[:12])}")
            return 0
        print(f"[PASS] 模型网关 /models 可用；模型 {settings.model} 已列出")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 无法连接模型网关：{type(exc).__name__}: {exc}")
        return 1


def _cmd_eval(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    report = service.run_eval_suite(suite=args.suite)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"Eval Suite [{report['suite']}]: {report['passed_cases']}/{report['total_cases']} passed "
            f"({report['pass_rate'] * 100:.1f}%) · avg {report['avg_duration_ms']}ms"
        )
        for case in report["cases"]:
            mark = "PASS" if case["passed"] else "FAIL"
            print(f"  [{mark}] {case['id']} ({case['category']}): {case['detail']}")
    return 0 if report["passed_cases"] == report["total_cases"] else 1


CHAT_PROMPT = "你 > "
CHAT_REPLY_PREVIEW_LINES = 8


def _chat_banner(service: RunService, run_id: str | None, workspace: str | None) -> str:
    workspace_label = workspace or "隔离沙盒（<runs_dir>/<run_id>/workspace）"
    run_label = run_id or "将在你输入第一条需求时创建"
    return "\n".join(
        [
            f"Multi-JAgent 交互终端 · v{__version__}",
            f"模型    {service.provider_name} / {service.model_label}",
            f"工作区  {workspace_label}",
            f"运行    {run_label}",
            "提示    输入 /help 查看斜杠命令；/exit 或 Ctrl+C 退出。",
        ]
    )


def _task_counts(service: RunService | None, run_id: str | None) -> tuple[list[dict[str, Any]], int]:
    """读取任务账本：返回（任务列表，已完成数）。失败时不抛异常。"""
    if service is None or not run_id:
        return [], 0
    try:
        tasks = service.db.list_tasks(run_id)
    except Exception:  # noqa: BLE001 - 账本读取失败不得中断会话
        return [], 0
    done = sum(1 for task in tasks if str(task.get("status") or "") == "done")
    return tasks, done


def _handle_slash_command(
    command: str,
    service: RunService | None = None,
    run_id: str | None = None,
) -> tuple[bool, str]:
    """处理斜杠命令，返回（是否继续对话，要打印的文本）。

    纯函数：不发任何后端请求（不会触发 followup），便于精确断言。
    """
    raw = (command or "").strip()
    name = raw.split()[0].lower() if raw else ""

    if name == "/help":
        return True, "\n".join(
            [
                "可用斜杠命令：",
                "  /help    显示本帮助",
                "  /status  查看当前 run 的 id、状态、模型、tokens、成本与任务计数",
                "  /tasks   查看任务账本（[状态] 标题）与完成度",
                "  /exit    退出交互终端并打印 run_id（别名 /quit）",
                "其他任何输入都会作为消息发给主 Agent（同一个 run 内多轮追问）。",
            ]
        )

    if name in {"/exit", "/quit"}:
        if run_id:
            return False, (
                f"已退出交互终端。run_id：{run_id}\n"
                f'后续可继续：multijagent followup {run_id} "你的追问" 或 multijagent chat --run-id {run_id}'
            )
        return False, "已退出交互终端（本次会话未创建运行）。"

    if name == "/status":
        if service is None or not run_id:
            return True, "会话尚未开始：输入第一条需求后才会创建 run。"
        try:
            run = service.get_run(run_id)
        except ServiceError as exc:
            return True, f"无法读取运行状态：{exc}"
        in_tok = int(run.get("input_tokens") or 0)
        out_tok = int(run.get("output_tokens") or 0)
        tasks, done = _task_counts(service, run_id)
        cost_text = ""
        try:
            cost = float(service.db.get_run_cost_usd(run_id) or 0.0)
            if cost > 0:
                cost_text = f" · 成本 ${cost:.4f}"
        except Exception:  # noqa: BLE001 - 成本不可得时略过该字段
            cost_text = ""
        return True, "\n".join(
            [
                f"运行 ID  {run['id']}",
                f"标题     {run['title']}",
                f"状态     {STATUS_LABEL.get(run['status'], run['status'])}（{run['status']}）",
                f"模型     {run['provider']} / {run['model']}",
                f"用量     {in_tok + out_tok} tokens（入 {in_tok} / 出 {out_tok}）{cost_text}",
                f"证据     {len(run.get('artifacts') or [])} 个产物 · {run.get('event_count', 0)} 条事件 · 子代理 {len(run.get('subagents') or [])} 个",
                f"任务     {done}/{len(tasks)} 已完成",
            ]
        )

    if name == "/tasks":
        if service is None or not run_id:
            return True, "会话尚未开始：输入第一条需求后才会创建任务账本。"
        tasks, done = _task_counts(service, run_id)
        if not tasks:
            return True, f"任务账本为空（0/0）。run_id：{run_id}"
        lines = [f"任务账本（{done}/{len(tasks)} 已完成）："]
        for task in tasks:
            status = str(task.get("status") or "pending")
            line = f"  [{status}] {task.get('title') or '（无标题）'}"
            reason = str(task.get("blocked_reason") or "").strip()
            if status == "blocked" and reason:
                line += f" — 阻塞：{reason}"
            lines.append(line)
        return True, "\n".join(lines)

    return True, f"未知命令：{name or raw}。输入 /help 查看可用命令。"


def _chat_brief(message: str, title: str | None = None) -> TaskBrief:
    """把首条消息变成创建 run 的 TaskBrief（满足 TaskBrief 字段长度约束）。"""
    first_line = (message.splitlines() or [""])[0][:60].strip()
    brief_title = (title or first_line).strip()[:120]
    if len(brief_title) < 2:
        brief_title = "交互式会话"
    description = message.strip()
    if len(description) < 10:
        description = f"{description}（请完成任务目标并给出可验证结果）"
    return TaskBrief(title=brief_title, description=description[:6000])


def _turn_summary(
    run: dict[str, Any],
    service: RunService,
    *,
    preview_lines: int = CHAT_REPLY_PREVIEW_LINES,
) -> str:
    """轮末简洁摘要：状态 / tokens / 产物与任务计数 / 最终回复前 N 行。"""
    in_tok = int(run.get("input_tokens") or 0)
    out_tok = int(run.get("output_tokens") or 0)
    tasks, done = _task_counts(service, run.get("id"))
    lines = [
        f"—— 状态 {STATUS_LABEL.get(run['status'], run['status'])} · {in_tok + out_tok} tokens · "
        f"产物 {len(run.get('artifacts') or [])} · 任务 {done}/{len(tasks)} · 子代理 {len(run.get('subagents') or [])}"
    ]
    if run.get("error"):
        lines.append(f"错误：{run['error']}")
    reply = str(run.get("final_response") or "").strip()
    if reply:
        reply_lines = reply.splitlines()
        lines.extend(reply_lines[:preview_lines])
        if len(reply_lines) > preview_lines:
            lines.append(f"…（最终回复共 {len(reply_lines)} 行，仅展示前 {preview_lines} 行）")
    return "\n".join(lines)


def chat_repl(
    service: RunService,
    run_id: str | None = None,
    *,
    read_line: Callable[[str], str] | None = None,
    write: Callable[[str], Any] = print,
    settings: Settings | None = None,
    title: str | None = None,
    workspace: str | None = None,
    permission_mode: str = "workspace_write",
    show_banner: bool = True,
) -> int:
    """交互式多轮终端（REPL）：同一个 run_id 内持续追问，绝不新建 run。

    ``read_line`` / ``write`` 可注入，测试无需真实终端。返回码：/exit、EOF 为 0，Ctrl+C 中断为 130。
    """
    _ = settings  # 保留参数位：调用方（_cmd_chat）已把 settings 注入到 service
    reader = read_line or _read_line
    sink = _stream_sink(write)
    session_run_id = run_id
    exit_code = 0
    if show_banner:
        write(_chat_banner(service, session_run_id, workspace))
    while True:
        try:
            raw = reader(CHAT_PROMPT)
        except EOFError:
            write("输入结束（EOF），安全退出交互终端。")
            break
        except KeyboardInterrupt:
            write("已接收 Ctrl+C，安全退出交互终端。")
            exit_code = 130
            break
        message = (raw or "").strip()
        if not message:
            continue
        if message.startswith("/"):
            keep_going, text = _handle_slash_command(message, service, session_run_id)
            if text:
                write(text)
            if not keep_going:
                break
            continue
        try:
            if session_run_id is None:
                run = service.start_run(
                    _chat_brief(message, title),
                    workspace_path=workspace,
                    permission_mode=permission_mode,  # type: ignore[arg-type]
                    background=False,
                    event_sink=sink,
                )
                session_run_id = run["id"]
                write(f"已创建运行 {session_run_id}（后续追问复用同一个 run）。")
            else:
                run = service.followup_run(
                    session_run_id,
                    message,
                    background=False,
                    event_sink=sink,
                )
        except ServiceError as exc:
            write(f"错误：{exc}")
            continue
        except KeyboardInterrupt:
            write("已中断当前轮次（Ctrl+C），安全退出交互终端。")
            exit_code = 130
            break
        write(_turn_summary(run, service))
    if session_run_id:
        final_run: dict[str, Any] | None = None
        try:
            final_run = service.get_run(session_run_id)
        except ServiceError:
            final_run = None
        if final_run is not None:
            write("")
            _print_run_summary(final_run, service, write=write)
        write(f"run_id：{session_run_id}")
        write(f"继续对话：multijagent chat --run-id {session_run_id}")
    else:
        write("本次会话未创建运行。")
    return exit_code


def _cmd_chat(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    run_id = getattr(args, "run_id", None)
    if run_id:
        try:
            service.get_run(run_id)
        except ServiceError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2
    return chat_repl(
        service,
        run_id,
        settings=settings,
        title=getattr(args, "title", None),
        workspace=getattr(args, "workspace", None),
        permission_mode=getattr(args, "permission", "workspace_write"),
        show_banner=not getattr(args, "no_banner", False),
    )


def _add_execution_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--title", default=None, help="可选任务标题")
    parser.add_argument("--workspace", default=None, help="可选：直接指定本地工作区目录（默认新建隔离目录）")
    parser.add_argument(
        "--permission",
        choices=["read_only", "workspace_write", "full_access"],
        default="workspace_write",
        help="工作区权限模式：read_only（仅可查看）/ workspace_write（工作区内修改）/ full_access（完全权限）",
    )
    parser.add_argument("--provider", choices=["demo", "openai"], default=None, help="覆盖 MULTIJ_PROVIDER")
    parser.add_argument("--allow-shell", action="store_true", help="允许代理调用 run_command")
    parser.add_argument("--max-subagents", type=int, default=None, help="单次运行最多创建的子代理数量")
    parser.add_argument("--max-concurrency", type=int, default=None, help="最大并发子代理数")
    parser.add_argument("--port", type=int, default=None, help="本地部署首选端口")
    parser.add_argument("--json", action="store_true", help="只输出最终运行的 JSON")
    parser.add_argument("--verbose", action="store_true", help="额外打印每次工具调用")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="multijagent",
        description="Multi-JAgent — 主 Agent + 动态 SubAgent 协同编程与交付平台",
    )
    parser.add_argument("--version", action="version", version=f"Multi-JAgent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="以主 Agent + SubAgent 模式执行任务目标")
    group = run_parser.add_mutually_exclusive_group()
    group.add_argument("--goal", metavar="GOAL", help="用户输入给主 Agent 的任务目标")
    group.add_argument("--task", metavar="DESCRIPTION", help="--goal 的兼容别名")
    _add_execution_flags(run_parser)
    run_parser.add_argument(
        "--stream",
        action="store_true",
        help="实时打印事件流（模型调用、工具调用、子代理、审批、记忆与上下文压缩）",
    )
    run_parser.set_defaults(func=_cmd_run)

    agent_parser = sub.add_parser("agent", help="run 的快捷别名：直接向主 Agent 下达任务目标")
    agent_parser.add_argument("--goal", required=True, metavar="GOAL", help="用户输入给主 Agent 的任务目标")
    _add_execution_flags(agent_parser)
    agent_parser.set_defaults(func=_cmd_run)

    chat_parser = sub.add_parser("chat", help="交互式多轮终端（REPL）：在同一个运行内连续对话")
    chat_parser.add_argument("--run-id", default=None, help="可选：接管已有运行继续对话")
    chat_parser.add_argument("--no-banner", action="store_true", help="可选：不打印启动 banner")
    _add_execution_flags(chat_parser)
    chat_parser.set_defaults(func=_cmd_chat)

    followup_parser = sub.add_parser("followup", help="在已有运行上下文中继续追问或追加新指令")
    followup_parser.add_argument("run_id", help="目标运行 ID")
    followup_parser.add_argument("message", help="追问或追加要求")
    followup_parser.add_argument(
        "--permission",
        choices=["read_only", "workspace_write", "full_access"],
        default=None,
        help="可选：追问前切换权限模式",
    )
    followup_parser.add_argument("--provider", choices=["demo", "openai"], default=None)
    followup_parser.add_argument("--allow-shell", action="store_true")
    followup_parser.add_argument("--json", action="store_true")
    followup_parser.add_argument("--verbose", action="store_true")
    followup_parser.set_defaults(func=_cmd_followup)

    dash_parser = sub.add_parser("dashboard", help="启动 Web 控制台")
    dash_parser.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1）")
    dash_parser.add_argument("--port", type=int, default=None, help="监听端口（默认 8787）")
    dash_parser.add_argument(
        "--open",
        action="store_true",
        help="打开前端控制台（MULTIJ_FRONTEND_URL，默认 http://127.0.0.1:4173）；后端 8787 只提供 API",
    )
    dash_parser.set_defaults(func=_cmd_dashboard)

    status_parser = sub.add_parser("status", help="查看运行历史或单次运行")
    status_parser.add_argument("run_id", nargs="?", default=None)
    status_parser.add_argument("--json", action="store_true")
    status_parser.add_argument("--limit", type=int, default=20)
    status_parser.set_defaults(func=_cmd_status)

    resume_parser = sub.add_parser("resume", help="恢复中断/失败/取消的任务")
    resume_parser.add_argument("run_id")
    resume_parser.add_argument("--json", action="store_true")
    resume_parser.add_argument("--verbose", action="store_true")
    resume_parser.add_argument("--note", default=None, help="给主 Agent 的恢复说明（≤4000 字符）")
    resume_parser.set_defaults(func=_cmd_resume)

    stop_parser = sub.add_parser("stop", help="停止某次运行托管的本地实例")
    stop_parser.add_argument("run_id")
    stop_parser.set_defaults(func=_cmd_stop)

    cancel_parser = sub.add_parser("cancel", help="请求取消排队中或运行中的任务")
    cancel_parser.add_argument("run_id")
    cancel_parser.set_defaults(func=_cmd_cancel)

    export_parser = sub.add_parser("export", help="把运行摘要、产物与工作区导出为 zip")
    export_parser.add_argument("run_id")
    export_parser.add_argument("-o", "--output", default=None, help="输出文件（默认 exports/<run_id>-delivery.zip）")
    export_parser.set_defaults(func=_cmd_export)

    agents_parser = sub.add_parser("agents", help="列出内置 SubAgent 类型、职责与工具")
    agents_parser.set_defaults(func=_cmd_agents)

    doctor_parser = sub.add_parser("doctor", help="自检 Python、目录、SQLite、Provider 与端口")
    doctor_parser.add_argument("--live", action="store_true", help="只读探测模型网关的 /models")
    doctor_parser.set_defaults(func=_cmd_doctor)

    eval_parser = sub.add_parser("eval", help="运行自动化端到端评测集（Eval Harness）")
    eval_parser.add_argument("--suite", default="default", help="评测集名称")
    eval_parser.add_argument("--json", action="store_true", help="输出 JSON 评测报告")
    eval_parser.set_defaults(func=_cmd_eval)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def _read_line(prompt: str) -> str:
    """读取一行用户输入（独立函数，方便测试 monkeypatch 或直接注入）。"""
    return input(prompt)

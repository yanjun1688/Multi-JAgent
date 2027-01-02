"""CLI subcommand handlers (run, followup, dashboard, status, doctor, eval)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

from ..config import Settings, load_settings
from ..export import build_run_export
from ..models import TaskBrief
from ..service import STARTER_GOALS, RunService, ServiceError
from ..subagents import BUILTIN_PROFILES
from .formatting import (
    STATUS_LABEL,
    _event_printer,
    _local_time,
    _print_run_summary,
    _settings_from_args,
)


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
    from ..web.app import create_app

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






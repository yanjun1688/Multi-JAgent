"""Command line entry point: run, observe, resume and serve the dashboard."""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .config import Settings, load_settings
from .models import TaskBrief
from .pipeline import STAGES
from .service import RunService, ServiceError

STATUS_LABEL = {
    "queued": "排队中",
    "running": "运行中",
    "completed": "已完成",
    "failed": "失败",
    "interrupted": "已中断",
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


def _settings_from_args(args: argparse.Namespace) -> Settings:
    settings = load_settings()
    overrides: dict[str, Any] = {}
    if getattr(args, "provider", None):
        overrides["provider"] = args.provider
    if getattr(args, "port", None) is not None and getattr(args, "command", "") == "run":
        overrides["deploy_port"] = args.port
    if getattr(args, "host", None):
        overrides["host"] = args.host
    if getattr(args, "command", "") == "dashboard" and getattr(args, "port", None) is not None:
        overrides["port"] = args.port
    return settings.with_overrides(**overrides) if overrides else settings


def _event_printer(verbose: bool = False):
    stage_names = {stage.id: stage.name for stage in STAGES}

    def sink(event: dict[str, Any]) -> None:
        event_type = event.get("type", "")
        message = event.get("message", "")
        stage = stage_names.get(event.get("stage_id") or "", "")
        if event_type == "stage_started":
            attempt = (event.get("data") or {}).get("attempt")
            print(f"\n[阶段] {message}" if attempt is None else f"\n[阶段] {message}", flush=True)
        elif event_type == "stage_completed":
            print(f"[通过] {stage} · {message}", flush=True)
        elif event_type == "stage_failed":
            print(f"[未通过] {stage} · {message}", flush=True)
        elif event_type == "rework_requested":
            print(f"[返工] {message}", flush=True)
        elif event_type in {"run_started", "run_resumed", "run_failed", "run_completed"}:
            prefix = "完成" if event_type == "run_completed" else "失败" if event_type == "run_failed" else "运行"
            print(f"[{prefix}] {message}", flush=True)
        elif event_type == "tool_call" and verbose:
            result = (event.get("data") or {}).get("ok")
            print(f"    · {message} {'✓' if result else '✗'}", flush=True)

    return sink


def _deployment_summary(run: dict[str, Any], service: RunService) -> dict[str, Any] | None:
    for artifact in run.get("artifacts", []):
        if artifact.get("stage_id") == "devops" and artifact.get("name") == "deployment.json":
            try:
                record = service.get_artifact(int(artifact["id"]))
                return json.loads(record["content"])
            except (ServiceError, ValueError, TypeError, KeyError):
                return None
    return None


def _print_run_summary(run: dict[str, Any], service: RunService) -> None:
    deployment = _deployment_summary(run, service) if run.get("status") == "completed" else None
    print("\n" + "=" * 72)
    print(f"运行  {run['id']}")
    print(f"标题  {run['title']}")
    print(f"状态  {STATUS_LABEL.get(run['status'], run['status'])}    Provider  {run['provider']} / {run['model']}")
    print(f"时间  {_local_time(run.get('started_at'))} → {_local_time(run.get('finished_at'))}")
    print(f"证据  {len(run.get('artifacts', []))} 个产物 · {run.get('event_count', 0)} 条事件")
    print("-" * 72)
    for stage in run.get("stages", []):
        spec = STAGES[stage["position"]]
        label = STATUS_LABEL.get(stage["status"], stage["status"])
        summary = (stage.get("summary") or "").replace("\n", " ")
        if len(summary) > 60:
            summary = summary[:57] + "…"
        print(f"{spec.order:02d}  {spec.name:<6}  {label:<5}  第 {stage.get('attempt', 0)} 次  {summary}")
    print("-" * 72)
    if run.get("error"):
        print(f"错误  {run['error']}")
    if deployment:
        print(f"部署  {deployment.get('url')}  ({deployment.get('status')}, port {deployment.get('port')}, pid {deployment.get('pid')})")
        checks = deployment.get("checks") or []
        passed = sum(1 for check in checks if check.get("passed"))
        print(f"冒烟  {passed}/{len(checks)} 项通过")
    print(f"工作区  {run.get('workspace_path')}")
    print(f"运行目录  {(Path(service.settings.runs_dir) / run['id']).resolve()}")
    print("=" * 72)


def _cmd_run(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    service = RunService(settings)
    try:
        if args.task:
            brief = TaskBrief(title=args.title or "自定义交付任务", description=args.task)
        else:
            brief = service.demo_brief()
        if not args.json:
            print(f"Multi-JAgent · {service.provider_name} / {service.model_label}")
            print(f"任务：{brief.title}")
            print(f"工作根目录：{settings.root}")
        sink = None if args.json else _event_printer(args.verbose)
        run = service.start_run(brief, background=False, event_sink=sink)
    except ServiceError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(run, ensure_ascii=False, indent=2))
    else:
        _print_run_summary(run, service)
    return 0 if run["status"] == "completed" else 1


def _cmd_dashboard(args: argparse.Namespace) -> int:
    from .web.app import create_app

    settings = _settings_from_args(args)
    app = create_app(settings)
    display_host = "127.0.0.1" if settings.host in {"0.0.0.0", "::"} else settings.host
    url = f"http://{display_host}:{settings.port}"
    print(f"Multi-JAgent dashboard → {url}")
    print(f"Provider: {settings.public_dict()['provider']} · {settings.public_dict()['model']}")
    print("按 Ctrl+C 停止控制台（不会停止已部署的示例应用）。")
    if args.open:
        webbrowser.open(url)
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
                    print("还没有运行记录。试试：multijagent run --demo")
                for run in runs:
                    print(
                        f"{run['id']}  {STATUS_LABEL.get(run['status'], run['status']):<4}  "
                        f"{run['completed_stages']}/{run['stage_count']} 阶段  "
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
        run = service.resume_run(args.run_id, background=False, event_sink=sink)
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


def _cmd_agents(_args: argparse.Namespace) -> int:
    print("Multi-JAgent 标准交付流水线")
    print("-" * 78)
    for stage in STAGES:
        print(f"{stage.order:02d}  {stage.name:<6} {stage.monogram:<2} {stage.agent_name:<7}  {stage.mission}")
        print(f"    工具：{', '.join(stage.tools)}")
    return 0


def _port_available(host: str, port: int) -> bool:
    bind_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((bind_host, port))
            return True
    except OSError:
        return False


def _cmd_doctor(_args: argparse.Namespace) -> int:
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
        runs = service.list_runs(limit=1)
        print(f"[PASS] SQLite 可访问：{settings.db_path}（已有 {len(runs)} 条最近运行）")
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] SQLite 初始化失败：{type(exc).__name__}: {exc}")
        ok = False
    public = settings.public_dict()
    if settings.provider == "demo":
        print("[PASS] Provider: demo（内置 DeskFlow 场景回放，无需密钥）")
    elif settings.api_key:
        print(f"[PASS] Provider: openai 兼容 · {settings.base_url} · {settings.model} · API key 已配置")
    else:
        print(f"[WARN] Provider: openai 兼容 · {settings.base_url} · {settings.model} · 未配置 MULTIJ_API_KEY（本地免密服务可忽略）")
    for label, host, port in (
        ("Dashboard", settings.host, settings.port),
        ("示例应用部署", settings.deploy_host, settings.deploy_port),
    ):
        if port <= 0:
            print(f"[PASS] {label} 端口：自动选择空闲端口")
        elif _port_available(host, port):
            print(f"[PASS] {label} 端口 {port} 可用")
        elif label == "示例应用部署" and settings.provider == "demo":
            print(f"[WARN] {label} 端口 {port} 被占用；部署时会自动选择相邻空闲端口")
        else:
            print(f"[WARN] {label} 端口 {port} 被占用；启动前请释放或改端口")
    docker = shutil.which("docker")
    if not docker:
        print("[WARN] 未检测到 Docker CLI（本地 Python 运行不受影响）")
    else:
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
                print("[WARN] Docker daemon 未运行（CLI 存在；本地 Python 运行不受影响）")
        except (OSError, subprocess.TimeoutExpired):
            print("[WARN] Docker 探测超时或失败（本地 Python 运行不受影响）")
    print(f"[INFO] 配置摘要：{json.dumps(public, ensure_ascii=False)}")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="multijagent",
        description="Multi-JAgent — 从需求到本地部署的可审计多 Agent 交付流水线",
    )
    parser.add_argument("--version", action="version", version=f"Multi-JAgent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="运行完整的 7 阶段交付流水线（默认内置示例）")
    group = run_parser.add_mutually_exclusive_group()
    group.add_argument("--demo", action="store_true", help="显式运行内置 DeskFlow 示例")
    group.add_argument("--task", metavar="DESCRIPTION", help="自定义需求描述（需要真实的 openai 兼容 Provider）")
    run_parser.add_argument("--title", default=None, help="自定义任务标题（配合 --task）")
    run_parser.add_argument("--provider", choices=["demo", "openai"], default=None, help="覆盖 MULTIJ_PROVIDER")
    run_parser.add_argument("--port", type=int, default=None, help="示例应用的首选端口（默认 8765）")
    run_parser.add_argument("--json", action="store_true", help="只输出最终运行的 JSON")
    run_parser.add_argument("--verbose", action="store_true", help="额外打印每次工具调用")
    run_parser.set_defaults(func=_cmd_run)

    dash_parser = sub.add_parser("dashboard", help="启动 Web 交付控制台")
    dash_parser.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1）")
    dash_parser.add_argument("--port", type=int, default=None, help="监听端口（默认 8787）")
    dash_parser.add_argument("--open", action="store_true", help="启动后打开浏览器")
    dash_parser.set_defaults(func=_cmd_dashboard)

    status_parser = sub.add_parser("status", help="查看运行历史或单次运行")
    status_parser.add_argument("run_id", nargs="?", default=None)
    status_parser.add_argument("--json", action="store_true")
    status_parser.add_argument("--limit", type=int, default=20)
    status_parser.set_defaults(func=_cmd_status)

    resume_parser = sub.add_parser("resume", help="从最早的未完成阶段恢复运行")
    resume_parser.add_argument("run_id")
    resume_parser.add_argument("--json", action="store_true")
    resume_parser.add_argument("--verbose", action="store_true")
    resume_parser.set_defaults(func=_cmd_resume)

    stop_parser = sub.add_parser("stop", help="停止某次运行托管的本地示例实例")
    stop_parser.add_argument("run_id")
    stop_parser.set_defaults(func=_cmd_stop)

    agents_parser = sub.add_parser("agents", help="列出自研的 7 个角色、职责与工具")
    agents_parser.set_defaults(func=_cmd_agents)

    doctor_parser = sub.add_parser("doctor", help="自检 Python、目录、SQLite、Provider 与端口")
    doctor_parser.set_defaults(func=_cmd_doctor)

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

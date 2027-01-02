"""CLI argument parser and entrypoint."""

from __future__ import annotations

import argparse
import sys

from .. import __version__
from .chat_repl import _cmd_chat
from .commands import (
    _cmd_agents,
    _cmd_cancel,
    _cmd_dashboard,
    _cmd_doctor,
    _cmd_eval,
    _cmd_export,
    _cmd_followup,
    _cmd_resume,
    _cmd_run,
    _cmd_status,
    _cmd_stop,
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



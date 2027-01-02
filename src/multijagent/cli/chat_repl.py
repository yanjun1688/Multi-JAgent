"""Interactive multi-turn REPL (`multijagent chat`) and slash commands."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import Any

from .. import __version__
from ..config import Settings
from ..models import TaskBrief
from ..service import RunService, ServiceError
from .formatting import (
    STATUS_LABEL,
    _print_run_summary,
    _settings_from_args,
    _stream_sink,
)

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




def _read_line(prompt: str) -> str:
    """读取一行用户输入（独立函数，方便测试 monkeypatch 或直接注入）。"""
    return input(prompt)

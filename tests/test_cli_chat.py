"""INT-01：`multijagent chat` 交互终端 与 `multijagent run --stream` 的单元/集成测试。

全部离线（demo provider），不访问网络。
"""

from __future__ import annotations

import re

import pytest

from multijagent import cli
from multijagent.cli import (
    _format_stream_event,
    _handle_slash_command,
    build_parser,
    chat_repl,
)
from multijagent.service import RunService

GOAL = "写一个 hello.txt 到当前工作区并说明结果"
TS = "2027-01-02T03:04:05+00:00"


def _event(event_type: str, message: str = "", **data) -> dict:
    return {
        "id": 1,
        "run_id": "run-test-0001",
        "ts": TS,
        "type": event_type,
        "stage_id": "main-agent",
        "agent": "main-agent",
        "message": message,
        "data": data,
    }


def _run_cli(monkeypatch, tmp_path, argv: list[str]) -> int:
    monkeypatch.setenv("MULTIJ_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MULTIJ_PROVIDER", "demo")
    monkeypatch.delenv("MULTIJ_API_KEY", raising=False)
    return cli.main(argv)


# --------------------------------------------------------------------- 1. parser


def test_parser_parses_chat_and_run_stream_flag() -> None:
    parser = build_parser()

    default_run = parser.parse_args(["run", "--goal", GOAL])
    assert default_run.command == "run"
    assert default_run.stream is False  # 默认不流式，保持原行为
    assert default_run.func is cli._cmd_run

    streamed = parser.parse_args(
        [
            "run",
            "--goal",
            GOAL,
            "--stream",
            "--title",
            "流式标题",
            "--workspace",
            "/tmp/ws",
            "--permission",
            "read_only",
            "--provider",
            "demo",
            "--max-subagents",
            "3",
            "--max-concurrency",
            "2",
            "--allow-shell",
        ]
    )
    assert streamed.stream is True
    assert streamed.workspace == "/tmp/ws"
    assert streamed.permission == "read_only"
    assert streamed.max_subagents == 3 and streamed.max_concurrency == 2
    assert streamed.allow_shell is True

    chat = parser.parse_args(
        [
            "chat",
            "--title",
            "交互会话",
            "--workspace",
            "/tmp/ws",
            "--permission",
            "full_access",
            "--provider",
            "demo",
            "--run-id",
            "run-x",
            "--no-banner",
        ]
    )
    assert chat.command == "chat"
    assert chat.func is cli._cmd_chat
    assert chat.run_id == "run-x"
    assert chat.no_banner is True
    assert chat.permission == "full_access"
    assert chat.workspace == "/tmp/ws"
    assert chat.title == "交互会话"

    plain_chat = parser.parse_args(["chat"])
    assert plain_chat.run_id is None
    assert plain_chat.no_banner is False
    assert plain_chat.permission == "workspace_write"


# --------------------------------------------------- 2. _format_stream_event 真值表


def test_format_stream_event_prints_expected_events() -> None:
    llm = _format_stream_event(_event("llm_call", "主 Agent 第 1 轮 · 第 1 步模型调用", model="scripted-subagent-v1", total_tokens=360))
    assert llm and "[模型调用]" in llm and "360 tokens" in llm
    # 时间戳为本地时区的 HH:MM:SS（与运行机器时区无关，只断言格式）
    assert re.match(r"^\[\d{2}:\d{2}:\d{2}\] ", llm)

    tool = _format_stream_event(_event("tool_call", "主 Agent 调用 write_file", tool="write_file", ok=True, args={"path": "hello.txt"}))
    assert tool and "[工具✓]" in tool and "write_file" in tool and "path=hello.txt" in tool

    tool_fail = _format_stream_event(_event("tool_call", "主 Agent 调用 run_command", tool="run_command", ok=False, args={}))
    assert tool_fail and "[工具✗]" in tool_fail and "run_command" in tool_fail

    spawned = _format_stream_event(_event("subagent_spawned", "派发子代理 sa-01-architect"))
    assert spawned and "子代理派发" in spawned and "sa-01-architect" in spawned

    replied = _format_stream_event(_event("subagent_replied", "子代理 sa-02-coder 已回复"))
    assert replied and "子代理回复" in replied and "sa-02-coder" in replied

    failed = _format_stream_event(_event("subagent_failed", "子代理 sa-03-reviewer 失败：超时"))
    assert failed and "子代理异常" in failed and "超时" in failed

    approval = _format_stream_event(
        _event("approval_required", "主 Agent 请求高危操作审批：删除文件（del a.txt）", approval_id="apr-1234", tool="run_command")
    )
    assert approval is not None
    assert "需要人工审批" in approval and "apr-1234" in approval
    assert "处理方式" in approval and "/api/runs/run-test-0001/approvals/apr-1234" in approval

    fallback = _format_stream_event(_event("provider_fallback", "主模型 A 调用失败，已自动切换到备用模型 B"))
    assert fallback and "模型回退" in fallback and "备用模型 B" in fallback

    injected = _format_stream_event(_event("memory_injected", "已注入持久化记忆索引：3 条 / 2 类", count=3))
    assert injected and "记忆注入" in injected and "3" in injected

    used = _format_stream_event(_event("memory_used", "读取记忆 mem-1（第 2 次使用，共 120 字）", memory_id="mem-1"))
    assert used and "记忆使用" in used and "mem-1" in used

    compacted = _format_stream_event(_event("context_compacted", "主 Agent 上下文摘要压缩：9000 → 3000 tokens", phase="summary"))
    assert compacted and "上下文压缩" in compacted and "9000 → 3000" in compacted

    run_failed = _format_stream_event(_event("run_failed", "运行失败：达到最大步数"))
    assert run_failed and "失败" in run_failed and "达到最大步数" in run_failed

    for event in (llm, tool, tool_fail, spawned, replied, failed, approval, fallback, injected, used, compacted, run_failed):
        assert event.strip()


def test_format_stream_event_silences_noise_and_falls_back_for_unknown() -> None:
    # token 增量 / 心跳等高频噪声不打印（返回 None）
    for noisy in ("llm_delta", "heartbeat", "heartbeat_ping", "token_delta", "stream_chunk", "keepalive"):
        assert _format_stream_event(_event(noisy, "……")) is None
    # 没有类型的事件也不打印
    assert _format_stream_event({"message": "空事件"}) is None
    assert _format_stream_event({}) is None

    # 未知类型有兜底：返回一行摘要（含类型名与截断后的消息）
    unknown = _format_stream_event(_event("weird_custom_event", "某个未注册事件 " + "长" * 500))
    assert unknown is not None
    assert "[weird_custom_event]" in unknown
    assert "某个未注册事件" in unknown
    assert len(unknown) < 400


# --------------------------------------------------------------- 3. run --stream


def test_run_stream_prints_event_stream_and_summary(monkeypatch, tmp_path, capsys) -> None:
    code = _run_cli(
        monkeypatch,
        tmp_path,
        [
            "run",
            "--stream",
            "--goal",
            GOAL,
            "--title",
            "CLI 流式测试",
            "--provider",
            "demo",
            "--workspace",
            str(tmp_path / "ws_stream"),
        ],
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "流式模式" in out
    # 事件流：至少有工具调用与子代理事件（demo provider 会派发 3 个子代理）
    assert "[工具" in out
    assert "[子代理" in out or "[模型调用]" in out
    # 结束后仍有完整摘要
    assert "=" * 72 in out
    assert "主 Agent 最终回复" in out
    assert "tokens" in out


def test_run_without_stream_keeps_legacy_output(monkeypatch, tmp_path, capsys) -> None:
    code = _run_cli(
        monkeypatch,
        tmp_path,
        [
            "run",
            "--goal",
            GOAL,
            "--title",
            "CLI 默认输出测试",
            "--provider",
            "demo",
            "--workspace",
            str(tmp_path / "ws_plain"),
        ],
    )
    out = capsys.readouterr().out
    assert code == 0
    # 默认行为未被 --stream 改动：没有流式头、没有 [工具…] 事件流行
    assert "流式模式" not in out
    assert "[工具" not in out
    assert "[模型调用]" not in out
    # 既有事件打印与摘要仍在
    assert "[主 Agent]" in out
    assert "主 Agent 最终回复" in out
    assert "=" * 72 in out


# --------------------------------------------------------------- 4. chat REPL


def _chat_service(settings) -> RunService:
    return RunService(settings)


def test_chat_repl_reuses_single_run_and_handles_slash_commands(settings, tmp_path, monkeypatch) -> None:
    service = _chat_service(settings)
    lines = iter(["第一条需求", "/status", "/tasks", "/help", "追问一句", "/exit"])
    outputs: list[str] = []

    followup_calls: list[tuple[str, str]] = []
    original_followup = service.followup_run

    def spy_followup(run_id, message, **kwargs):
        followup_calls.append((run_id, message))
        return original_followup(run_id, message, **kwargs)

    monkeypatch.setattr(service, "followup_run", spy_followup)

    code = chat_repl(
        service,
        None,
        read_line=lambda prompt: next(lines),
        write=outputs.append,
        settings=settings,
        workspace=str(tmp_path / "ws_chat"),
        show_banner=True,
    )
    text = "\n".join(outputs)

    # 返回码固定：/exit → 0
    assert code == 0

    # 全程只有 1 个 run，两轮消息都落在同一个 run_id 上
    runs = service.db.list_runs()
    assert len(runs) == 1
    run_id = runs[0]["id"]
    assert len(followup_calls) == 1
    assert followup_calls[0][0] == run_id
    assert "追问一句" in followup_calls[0][1]
    assert f"run_id：{run_id}" in text

    # banner 与关键斜杠命令输出
    assert "Multi-JAgent 交互终端" in text
    assert "可用斜杠命令" in text and "/status" in text and "/tasks" in text and "/exit" in text
    assert f"运行 ID  {run_id}" in text
    assert "tokens" in text
    assert "任务账本" in text
    assert "已退出交互终端" in text

    # 斜杠命令没有触发 followup（followup 只被 "追问一句" 调用过一次）
    assert [message for _rid, message in followup_calls] == ["追问一句"]
    # 轮末摘要 + 退出时的完整运行摘要都在
    assert "—— 状态" in text
    assert "主 Agent 最终回复" in text


def test_chat_repl_slash_commands_are_pure_and_do_not_create_runs(settings, tmp_path) -> None:
    service = _chat_service(settings)
    lines = iter(["/status", "/tasks", "/help", "/exit"])
    outputs: list[str] = []
    code = chat_repl(
        service,
        None,
        read_line=lambda prompt: next(lines),
        write=outputs.append,
        settings=settings,
        show_banner=False,
    )
    text = "\n".join(outputs)
    assert code == 0
    assert service.db.list_runs() == []
    assert "会话尚未开始" in text
    assert "可用斜杠命令" in text
    assert "本次会话未创建运行" in text
    # 没有进入过任何轮次
    assert "—— 状态" not in text


def test_handle_slash_command_truth_table(settings) -> None:
    service = _chat_service(settings)

    keep, text = _handle_slash_command("/help", service, None)
    assert keep is True
    assert "/help" in text and "/status" in text and "/tasks" in text and "/exit" in text

    keep, text = _handle_slash_command("/exit", service, "run-abc")
    assert keep is False and "run-abc" in text

    keep, text = _handle_slash_command("/quit", service, "run-abc")
    assert keep is False and "run-abc" in text

    keep, text = _handle_slash_command("/status", service, None)
    assert keep is True and "会话尚未开始" in text

    keep, text = _handle_slash_command("/tasks", service, None)
    assert keep is True and "会话尚未开始" in text

    keep, text = _handle_slash_command("/unknown", service, "run-abc")
    assert keep is True
    assert "未知命令" in text and "/help" in text

    keep, text = _handle_slash_command("/", service, "run-abc")
    assert keep is True and "未知命令" in text


def test_chat_repl_unknown_slash_command_does_not_exit(settings, tmp_path) -> None:
    service = _chat_service(settings)
    lines = iter(["/nope", "/exit"])
    outputs: list[str] = []
    code = chat_repl(
        service,
        None,
        read_line=lambda prompt: next(lines),
        write=outputs.append,
        settings=settings,
        show_banner=False,
    )
    text = "\n".join(outputs)
    assert code == 0
    assert "未知命令" in text
    # 循环没有因未知命令退出：后续的 /exit 被正常处理
    assert "已退出交互终端" in text
    assert service.db.list_runs() == []


# ------------------------------------------- 5. EOF / KeyboardInterrupt / 空行


def test_chat_repl_exits_cleanly_on_eof(settings) -> None:
    service = _chat_service(settings)
    outputs: list[str] = []

    def fake_read(prompt: str) -> str:
        raise EOFError

    code = chat_repl(service, None, read_line=fake_read, write=outputs.append, settings=settings, show_banner=False)
    text = "\n".join(outputs)
    assert code == 0
    assert "EOF" in text
    assert service.db.list_runs() == []


def test_chat_repl_exits_cleanly_on_keyboard_interrupt(settings) -> None:
    service = _chat_service(settings)
    outputs: list[str] = []

    def fake_read(prompt: str) -> str:
        raise KeyboardInterrupt

    code = chat_repl(service, None, read_line=fake_read, write=outputs.append, settings=settings, show_banner=False)
    text = "\n".join(outputs)
    assert code == 130
    assert "Ctrl+C" in text
    assert service.db.list_runs() == []


def test_chat_repl_ignores_blank_lines(settings, monkeypatch) -> None:
    service = _chat_service(settings)
    calls: list[str] = []
    monkeypatch.setattr(service, "followup_run", lambda *a, **k: calls.append("followup"))
    monkeypatch.setattr(service, "start_run", lambda *a, **k: calls.append("start_run"))

    lines = iter(["", "   ", "\t", "/exit"])
    outputs: list[str] = []
    code = chat_repl(service, None, read_line=lambda prompt: next(lines), write=outputs.append, settings=settings, show_banner=False)
    assert code == 0
    assert calls == []  # 空行既不新建 run 也不触发 followup
    assert service.db.list_runs() == []
    assert "本次会话未创建运行" in "\n".join(outputs)


def test_chat_repl_takes_over_existing_run(settings, tmp_path, monkeypatch) -> None:
    service = _chat_service(settings)
    created = service.start_run(
        cli._chat_brief("初始化一次可以接管的历史运行", "接管测试"),
        workspace_path=str(tmp_path / "ws_takeover"),
        background=False,
    )
    run_id = created["id"]
    followups: list[str] = []
    original_followup = service.followup_run

    def spy(run_id_arg, message, **kwargs):
        followups.append(run_id_arg)
        return original_followup(run_id_arg, message, **kwargs)

    monkeypatch.setattr(service, "followup_run", spy)
    lines = iter(["/status", "/exit"])
    outputs: list[str] = []
    code = chat_repl(service, run_id, read_line=lambda prompt: next(lines), write=outputs.append, settings=settings, show_banner=True)
    text = "\n".join(outputs)
    assert code == 0
    assert run_id in text  # banner 与 /status 都显示接管的 run_id
    assert "已完成" in text
    assert followups == []  # 仅斜杠命令，没有触发追问
    assert len(service.db.list_runs()) == 1


def test_cli_read_line_is_injectable(monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt="": "来自 input 的输入")
    assert cli._read_line("你 > ") == "来自 input 的输入"


@pytest.mark.parametrize("cmd", ["/help", "/status", "/tasks", "/exit"])
def test_slash_commands_never_start_a_run(settings, cmd) -> None:
    service = _chat_service(settings)
    keep, text = _handle_slash_command(cmd, service, None)
    assert isinstance(keep, bool) and isinstance(text, str)
    assert service.db.list_runs() == []

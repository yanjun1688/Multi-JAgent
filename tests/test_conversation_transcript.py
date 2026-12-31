"""Regression tests for the visible conversation transcript.

The public ``conversation`` is a transcript, not the rolling prompt context in
``runs.messages_json``: context compaction rewrites the latter and used to make
old questions/replies vanish or jump below the newest reply.
"""

from __future__ import annotations

import json

from multijagent.db import Database
from multijagent.models import TaskBrief
from multijagent.service import RunService


def _brief(title: str = "会话历史回归") -> TaskBrief:
    return TaskBrief(title=title, description="验证多轮对话记录在上下文压缩后仍保持正确顺序。")


def test_transcript_keeps_order_after_prompt_window_is_compacted(tmp_path) -> None:
    db = Database(tmp_path / "conv.db")
    try:
        run = db.create_run(
            run_id="run-transcript-1",
            brief=_brief(),
            provider="demo",
            model="m",
            workspace_path=str(tmp_path),
        )
        rid = run["id"]

        # What runtime.run() does when the first round starts.
        db.seed_conversation_turns(rid, db.get_run(rid)["conversation"])
        db.append_conversation_turn(rid, role="assistant", kind="reply", content="第一轮答复")
        db.append_conversation_turn(
            rid, role="user", kind="followup", content="第二轮提问", ts="2026-01-01T00:00:01Z"
        )

        # Simulate compact_history() dropping the earlier question and reply from
        # the prompt window: only the latest finish_task call remains in messages.
        db.save_run_messages(
            rid,
            [
                {"role": "system", "content": "[context-compaction] 较早的消息已省略"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "finish-2",
                            "type": "function",
                            "function": {
                                "name": "finish_task",
                                "arguments": json.dumps({"final_response": "第二轮答复"}, ensure_ascii=False),
                            },
                        }
                    ],
                },
            ],
        )
        db.append_conversation_turn(rid, role="assistant", kind="reply", content="第二轮答复")

        conv = db.get_run(rid)["conversation"]
        assert [(t["role"], t["kind"], t["content"]) for t in conv] == [
            ("user", "initial", _brief().description),
            ("assistant", "reply", "第一轮答复"),
            ("user", "followup", "第二轮提问"),
            ("assistant", "reply", "第二轮答复"),
        ]
        assert conv[2]["ts"] == "2026-01-01T00:00:01Z"
    finally:
        db.close()


def test_run_service_appends_followup_and_reply_to_transcript(settings) -> None:
    service = RunService(settings)
    run = service.start_run(_brief(), background=False)

    first = run["conversation"]
    assert [t["role"] for t in first] == ["user", "assistant"]
    assert first[0]["content"] == _brief().description
    assert first[1]["content"] == run["final_response"]

    followup_text = "再补充一条边界条件"
    after = service.followup_run(run["id"], followup_text, background=False)
    conv = after["conversation"]
    assert [t["role"] for t in conv] == ["user", "assistant", "user", "assistant"]
    assert conv[2]["kind"] == "followup"
    assert conv[2]["content"] == followup_text
    assert conv[3]["content"] == after["final_response"]


def test_conversation_transcripts_are_isolated_between_runs(tmp_path) -> None:
    db = Database(tmp_path / "conv.db")
    try:
        for i in (1, 2):
            rid = f"run-isolated-{i}"
            db.create_run(
                run_id=rid,
                brief=_brief(f"会话{i}"),
                provider="demo",
                model="m",
                workspace_path=str(tmp_path),
            )
            db.seed_conversation_turns(rid, db.get_run(rid)["conversation"])
            db.append_conversation_turn(rid, role="assistant", kind="reply", content=f"会话{i}的答复")

        one = db.list_conversation_turns("run-isolated-1")
        two = db.list_conversation_turns("run-isolated-2")
        assert [t["content"] for t in one] == [_brief("会话1").description, "会话1的答复"]
        assert [t["content"] for t in two] == [_brief("会话2").description, "会话2的答复"]
        assert db.get_run("run-isolated-1")["conversation"] == one
        assert db.get_run("run-isolated-2")["conversation"] == two
    finally:
        db.close()

"""Unit tests for the context-bucket chart telemetry helpers (BUG-CHART-01, backend side).

Pure Python – no frontend / no provider / no DB dependency.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from multijagent.subagents.telemetry import (
    _SCHEMA_TO_TEXT_RATIO_CAP,
    _estimate_context_buckets,
    _estimate_tokens,
    _scale_buckets_to_prompt,
)

BUCKET_KEYS = {"system", "user", "history", "tools"}


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _spaced(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _sample_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a text file from the workspace.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Workspace relative path"},
                        "start_line": {"type": "integer", "description": "First line (1-based)"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_command",
                "description": "Run a shell command in the workspace root.",
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string", "description": "Command line"}},
                    "required": ["command"],
                },
            },
        },
    ]


def _fake_tool(index: int) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": f"tool_{index:03d}",
            "description": (
                f"Tool number {index} that performs a very verbose operation on the workspace, "
                "with a long human readable description used to bloat the schema on purpose."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "alpha": {"type": "string", "description": "first argument of this tool"},
                    "beta": {"type": "string", "description": "second argument of this tool"},
                },
                "required": ["alpha"],
            },
        },
    }


def _assert_non_negative_ints(buckets: dict[str, int]) -> None:
    for key, value in buckets.items():
        assert isinstance(value, int), f"{key} is not an int: {value!r}"
        assert not isinstance(value, bool), f"{key} is a bool: {value!r}"
        assert value >= 0, f"{key} is negative: {value}"


# --------------------------------------------------------------------------- #
# bucket semantics (four colours stay separated)
# --------------------------------------------------------------------------- #


def test_empty_surface_returns_four_zero_buckets() -> None:
    buckets = _estimate_context_buckets([], [])
    assert set(buckets) == BUCKET_KEYS
    assert buckets == {"system": 0, "user": 0, "history": 0, "tools": 0}


def test_each_content_kind_only_feeds_its_own_bucket() -> None:
    system_msg = {"role": "system", "content": "You are a careful engineer." * 4}
    user_msg = {"role": "user", "content": "Please fix the failing unit test." * 4}
    assistant_text = {"role": "assistant", "content": "Here is my analysis of the failure." * 4}
    assistant_calls = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path":"src/app.py","start_line":1}'},
            }
        ],
    }
    tool_result = {"role": "tool", "tool_call_id": "call_1", "content": "def main():\n    return 1\n" * 8}

    base = _estimate_context_buckets([], [])
    assert base == {"system": 0, "user": 0, "history": 0, "tools": 0}

    step1 = _estimate_context_buckets([system_msg], [])
    assert step1["system"] > 0
    assert step1["user"] == step1["history"] == step1["tools"] == 0

    step2 = _estimate_context_buckets([system_msg, user_msg], [])
    assert step2["user"] > 0
    assert step2["system"] == step1["system"]
    assert step2["history"] == step2["tools"] == 0

    step3 = _estimate_context_buckets([system_msg, user_msg, assistant_text], [])
    assert step3["history"] > 0
    assert step3["system"] == step2["system"] and step3["user"] == step2["user"]
    assert step3["tools"] == 0

    # assistant tool_calls feed only the tools bucket (content is None -> no history).
    step4 = _estimate_context_buckets([system_msg, user_msg, assistant_text, assistant_calls], [])
    assert step4["tools"] > 0
    assert step4["history"] == step3["history"]
    assert step4["system"] == step3["system"] and step4["user"] == step3["user"]

    # tool results feed only the tools bucket.
    step5 = _estimate_context_buckets(
        [system_msg, user_msg, assistant_text, assistant_calls, tool_result], []
    )
    assert step5["tools"] == step4["tools"] + _estimate_tokens(tool_result["content"])
    assert step5["history"] == step4["history"]
    assert step5["system"] == step4["system"] and step5["user"] == step4["user"]
    _assert_non_negative_ints(step5)


def test_tool_schema_feeds_only_tools_bucket() -> None:
    tools = _sample_tools()
    messages = [{"role": "user", "content": "hello there"}]
    without_schema = _estimate_context_buckets(messages, [])
    with_schema = _estimate_context_buckets(messages, tools)
    for key in ("system", "user", "history"):
        assert with_schema[key] == without_schema[key]
    assert with_schema["tools"] > 0
    assert set(with_schema) == BUCKET_KEYS


# --------------------------------------------------------------------------- #
# compact JSON (no whitespace inflation)
# --------------------------------------------------------------------------- #


def test_tools_schema_uses_compact_json() -> None:
    tools = _sample_tools()
    buckets = _estimate_context_buckets([], tools)
    # No text buckets -> no schema clamp applies, so the raw compact estimate shows through.
    assert buckets["tools"] == _estimate_tokens(_compact(tools))
    assert buckets["tools"] <= _estimate_tokens(_spaced(tools))
    # Default json.dumps separators really do inflate this schema.
    assert _estimate_tokens(_compact(tools)) < _estimate_tokens(_spaced(tools))


def test_tool_calls_arguments_use_compact_json() -> None:
    tool_calls = [
        {
            "id": "c1",
            "type": "function",
            "function": {
                "name": "edit_file",
                "arguments": json.dumps({"path": "src/a.py", "old_text": "x = 1", "new_text": "x = 2"}),
            },
        },
        {"id": "c2", "type": "function", "function": {"name": "grep_search", "arguments": '{"pattern":"foo"}'}},
    ]
    msg = {"role": "assistant", "content": None, "tool_calls": tool_calls}
    buckets = _estimate_context_buckets([msg], [])
    assert buckets["tools"] == _estimate_tokens(_compact(tool_calls))
    assert buckets["tools"] < _estimate_tokens(_spaced(tool_calls))
    assert buckets["history"] == 0
    _assert_non_negative_ints(buckets)


def test_empty_tools_list_costs_nothing() -> None:
    messages = [{"role": "user", "content": "hi"}]
    assert _estimate_context_buckets(messages, [])["tools"] == 0
    # 对照：同一批消息挂上 tools schema 后 tools 桶必须严格 > 0，
    # 证明「空列表得 0」不是巧合（旧实现会为 "[]" 白送 2 个字符）。
    schema = [
        {
            "type": "function",
            "function": {"name": "noop", "parameters": {"type": "object", "properties": {}}},
        }
    ]
    with_schema = _estimate_context_buckets(messages, schema)
    assert with_schema["tools"] > 0
    assert _estimate_context_buckets([], [])["tools"] == 0


# --------------------------------------------------------------------------- #
# schema cap protection
# --------------------------------------------------------------------------- #


def test_huge_schema_does_not_dominate_short_conversation() -> None:
    tools = [_fake_tool(i) for i in range(200)]
    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
    raw_schema = _estimate_tokens(_compact(tools))
    buckets = _estimate_context_buckets(messages, tools)
    text_total = buckets["system"] + buckets["user"] + buckets["history"]
    assert raw_schema > _SCHEMA_TO_TEXT_RATIO_CAP * text_total, "fixture must actually be schema-heavy"
    assert text_total > 0
    # clamp: schema contribution <= 2x the other three buckets, no tool traffic here.
    assert buckets["tools"] <= _SCHEMA_TO_TEXT_RATIO_CAP * text_total
    assert buckets["tools"] == int(_SCHEMA_TO_TEXT_RATIO_CAP * text_total)
    assert buckets["tools"] < raw_schema
    # the chart is no longer dominated by a single colour
    assert buckets["tools"] / sum(buckets.values()) <= 2 / 3


def test_schema_cap_does_not_shrink_real_tool_traffic() -> None:
    tools = [_fake_tool(i) for i in range(200)]
    big_result = "x" * 8000
    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "hi"},
        {"role": "tool", "content": big_result},
    ]
    buckets = _estimate_context_buckets(messages, tools)
    text_total = buckets["system"] + buckets["user"] + buckets["history"]
    assert buckets["tools"] >= _estimate_tokens(big_result)
    # schema part alone is still bounded: total tools = capped schema + runtime traffic
    assert buckets["tools"] <= int(_SCHEMA_TO_TEXT_RATIO_CAP * text_total) + _estimate_tokens(big_result)


def test_schema_cap_not_applied_when_text_buckets_empty() -> None:
    tools = _sample_tools()
    buckets = _estimate_context_buckets([], tools)
    assert buckets["tools"] == _estimate_tokens(_compact(tools))
    assert buckets["system"] == buckets["user"] == buckets["history"] == 0


# --------------------------------------------------------------------------- #
# scaling to provider prompt_tokens
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("prompt_tokens", [1, 2, 3, 7, 13, 64, 512, 999, 4096, 128000, 1_000_000])
def test_scaled_buckets_sum_exactly_to_prompt_tokens(prompt_tokens: int) -> None:
    raw = _estimate_context_buckets(
        [
            {"role": "system", "content": "system prompt " * 30},
            {"role": "user", "content": "user request " * 20},
            {"role": "assistant", "content": "assistant text " * 15},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "grep", "arguments": "{}"}}],
            },
            {"role": "tool", "content": "tool output " * 40},
        ],
        _sample_tools(),
    )
    scaled = _scale_buckets_to_prompt(raw, prompt_tokens)
    assert sum(scaled.values()) == prompt_tokens
    _assert_non_negative_ints(scaled)
    assert set(scaled) == BUCKET_KEYS
    assert list(scaled) == list(raw)


def test_scaling_search_preserves_exact_total_and_signs() -> None:
    shapes = [
        {"system": 1, "user": 1, "history": 1, "tools": 1},
        {"system": 3, "user": 3, "history": 3, "tools": 3},
        {"system": 5, "user": 5, "history": 5, "tools": 5},
        {"system": 100, "user": 1, "history": 1, "tools": 1},
        {"system": 0, "user": 0, "history": 0, "tools": 17},
        {"system": 7, "user": 0, "history": 3, "tools": 0},
        {"system": 123456, "user": 7, "history": 0, "tools": 999},
    ]
    prompts = [1, 2, 5, 7, 100, 999, 4096, 128000]
    for shape in shapes:
        for prompt in prompts:
            scaled = _scale_buckets_to_prompt(shape, prompt)
            assert sum(scaled.values()) == prompt, (shape, prompt, scaled)
            _assert_non_negative_ints(scaled)
            assert set(scaled) == set(shape)


def test_negative_rounding_diff_is_taken_from_largest_buckets() -> None:
    # 2/3 scaling rounds every bucket up (0.667 -> 1), so the diff is negative.
    buckets = {"system": 1, "user": 1, "history": 1, "tools": 0}
    scaled = _scale_buckets_to_prompt(buckets, 2)
    assert sum(scaled.values()) == 2
    _assert_non_negative_ints(scaled)
    assert scaled["system"] == 0  # largest (tie -> first key) absorbed the deduction


def test_positive_rounding_diff_goes_to_largest_bucket() -> None:
    buckets = {"system": 1, "user": 1, "history": 1, "tools": 1}
    scaled = _scale_buckets_to_prompt(buckets, 5)
    assert sum(scaled.values()) == 5
    assert scaled["system"] == 2
    assert scaled["user"] == scaled["history"] == scaled["tools"] == 1


def test_prompt_tokens_zero_returns_input_unchanged() -> None:
    buckets = {"system": 10, "user": 5, "history": 3, "tools": 2}
    for prompt in (0, -1, -1000):
        scaled = _scale_buckets_to_prompt(buckets, prompt)
        assert scaled == buckets
        assert set(scaled) == BUCKET_KEYS


def test_all_zero_estimate_with_positive_prompt_uses_default_weights() -> None:
    zero = {"system": 0, "user": 0, "history": 0, "tools": 0}
    scaled = _scale_buckets_to_prompt(zero, 1000)
    assert scaled == {"system": 300, "user": 300, "history": 200, "tools": 200}
    assert sum(scaled.values()) == 1000
    assert all(value > 0 for value in scaled.values())

    for prompt in (1, 7, 999, 128000):
        scaled = _scale_buckets_to_prompt(zero, prompt)
        assert sum(scaled.values()) == prompt
        assert sum(scaled.values()) > 0, "must never degenerate to an all-zero bar"
        _assert_non_negative_ints(scaled)
        assert set(scaled) == BUCKET_KEYS

    # 1 token: remainder is added to the largest (tie -> first key).
    assert _scale_buckets_to_prompt(zero, 1) == {"system": 1, "user": 0, "history": 0, "tools": 0}


def test_empty_estimate_from_empty_surface_falls_back_to_default_weights() -> None:
    raw = _estimate_context_buckets([], [])
    assert sum(raw.values()) == 0
    scaled = _scale_buckets_to_prompt(raw, 750)
    assert sum(scaled.values()) == 750
    assert scaled == {"system": 225, "user": 225, "history": 150, "tools": 150}


def test_scale_preserves_key_set_for_partial_bucket_dicts() -> None:
    buckets = {"system": 4, "user": 2}
    scaled = _scale_buckets_to_prompt(buckets, 9)
    assert set(scaled) == {"system", "user"}
    assert sum(scaled.values()) == 9
    _assert_non_negative_ints(scaled)


def test_scale_handles_empty_bucket_dict() -> None:
    scaled = _scale_buckets_to_prompt({}, 50)
    assert set(scaled) == BUCKET_KEYS
    assert sum(scaled.values()) == 50
    _assert_non_negative_ints(scaled)


def test_scale_coerces_non_int_and_negative_inputs() -> None:
    buckets: dict[str, Any] = {"system": -5, "user": "x", "history": 10.7, "tools": None}
    scaled = _scale_buckets_to_prompt(buckets, 100)  # type: ignore[arg-type]
    assert sum(scaled.values()) == 100
    _assert_non_negative_ints(scaled)


# --------------------------------------------------------------------------- #
# robustness / boundaries
# --------------------------------------------------------------------------- #


def test_empty_messages_and_empty_tools_do_not_raise() -> None:
    assert _estimate_context_buckets([], []) == {"system": 0, "user": 0, "history": 0, "tools": 0}


def test_content_none_and_non_string_content_do_not_raise() -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": None},
        {"role": "user", "content": None},
        {"role": "assistant", "content": None, "tool_calls": None},
        {"role": "tool", "content": None},
        {"role": "user", "content": 12345},
        {"role": "user", "content": {"nested": "object"}},
        {"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 20_000}}]},
    ]
    buckets = _estimate_context_buckets(messages, [])
    _assert_non_negative_ints(buckets)
    assert set(buckets) == BUCKET_KEYS
    # multimodal list: only the text part + [image] placeholder, not the base64 blob
    assert buckets["user"] < 100


def test_unknown_role_is_attributed_to_user_and_not_dropped() -> None:
    text = "legacy function payload " * 20
    expected = _estimate_tokens(text)
    for role in ("function", "developer", "weird_custom_role", "", "   ", None):
        msg: dict[str, Any] = {"content": text}
        if role is not None:
            msg["role"] = role
        buckets = _estimate_context_buckets([msg], [])
        assert buckets["user"] == expected, f"role={role!r} dropped volume"
        assert buckets["system"] == buckets["history"] == buckets["tools"] == 0


def test_role_case_and_whitespace_are_normalised() -> None:
    buckets = _estimate_context_buckets(
        [
            {"role": " SYSTEM ", "content": "abc"},
            {"role": "Assistant", "content": "def"},
            {"role": "TOOL", "content": "ghi"},
        ],
        [],
    )
    assert buckets["system"] == _estimate_tokens("abc")
    assert buckets["history"] == _estimate_tokens("def")
    assert buckets["tools"] == _estimate_tokens("ghi")
    assert buckets["user"] == 0


def test_non_dict_message_is_counted_as_user_text() -> None:
    buckets = _estimate_context_buckets(["plain text message" * 3], [])  # type: ignore[list-item]
    assert buckets["user"] == _estimate_tokens("plain text message" * 3)
    assert set(buckets) == BUCKET_KEYS


def test_estimate_is_idempotent_and_does_not_mutate_input() -> None:
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
        {"role": "assistant", "content": "hist", "tool_calls": [{"id": "1", "function": {"name": "f"}}]},
        {"role": "tool", "content": "res"},
    ]
    tools = _sample_tools()
    snapshot = json.dumps([messages, tools], ensure_ascii=False, sort_keys=True)

    first = _estimate_context_buckets(messages, tools)
    second = _estimate_context_buckets(messages, tools)
    assert first == second
    assert json.dumps([messages, tools], ensure_ascii=False, sort_keys=True) == snapshot

    scaled_first = _scale_buckets_to_prompt(first, 4096)
    scaled_second = _scale_buckets_to_prompt(second, 4096)
    assert scaled_first == scaled_second
    assert first == second, "_scale_buckets_to_prompt must not mutate its input"


def test_end_to_end_surface_produces_usable_chart_shares() -> None:
    raw = _estimate_context_buckets(
        [
            {"role": "system", "content": "You are the coding agent." * 5},
            {"role": "user", "content": "Fix the chart bug." * 5},
            {"role": "assistant", "content": "Looking into it." * 5},
            {"role": "tool", "content": "file contents " * 20},
        ],
        _sample_tools(),
    )
    scaled = _scale_buckets_to_prompt(raw, 128000)
    assert sum(scaled.values()) == 128000
    total = sum(scaled.values())
    for key in BUCKET_KEYS:
        assert scaled[key] >= 0
        assert 0.0 <= scaled[key] / total <= 1.0
    assert scaled["tools"] > 0 and scaled["system"] > 0 and scaled["user"] > 0 and scaled["history"] > 0

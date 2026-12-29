"""Opt-in smoke test against the configured real model gateway (costs a few tokens).

Run with:
    $env:MULTIJ_LIVE_TEST = "1"; python -m pytest tests/test_live_gateway.py -q
"""

from __future__ import annotations

import os

import pytest

from multijagent.config import load_settings
from multijagent.providers import create_provider


@pytest.mark.live
def test_configured_gateway_supports_real_tool_calling() -> None:
    if os.getenv("MULTIJ_LIVE_TEST") != "1":
        pytest.skip("set MULTIJ_LIVE_TEST=1 to run the opt-in real-model smoke test")
    settings = load_settings()
    if settings.provider != "openai":
        pytest.skip("MULTIJ_PROVIDER is not openai")
    tools = [
        {
            "type": "function",
            "function": {
                "name": "finish_stage",
                "description": "Finish a stage with a summary.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["completed"]},
                        "summary": {"type": "string"},
                    },
                    "required": ["status", "summary"],
                    "additionalProperties": False,
                },
            },
        }
    ]
    provider = create_provider(settings)
    try:
        response = provider.chat(
            [
                {"role": "system", "content": "你是交付流水线测试代理。必须调用 finish_stage 工具结束，不要只回复文字。"},
                {"role": "user", "content": "确认模型与工具调用链路可用，请调用 finish_stage(status=completed)，summary 用一句中文。"},
            ],
            tools,
        )
    finally:
        provider.close()
    names = [call.name for call in response.tool_calls]
    assert "finish_stage" in names, f"model did not call finish_stage; content={response.content[:200]!r}"
    call = next(call for call in response.tool_calls if call.name == "finish_stage")
    assert call.arguments.get("status") == "completed"
    assert response.usage.get("total_tokens", 0) > 0

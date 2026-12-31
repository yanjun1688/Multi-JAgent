"""Streaming delta coalescing and multimodal user-content helpers for SubAgent runtime."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from ..providers import LLMProvider, LLMResponse


def _stream_with_sink(
    provider: LLMProvider,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    live_sink: Callable[[dict[str, Any]], None],
    agent_id: str,
    agent_label: str,
    is_cancelled: Callable[[], bool] | None = None,
) -> LLMResponse:
    pending_buf: dict[str, str] = {"content": "", "reasoning": ""}
    last_flush = [time.monotonic()]

    def _flush(force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - last_flush[0]) < 0.06:
            return
        for kind_key in ("reasoning", "content"):
            chunk_txt = pending_buf[kind_key]
            if chunk_txt:
                pending_buf[kind_key] = ""
                live_sink(
                    {
                        "type": "llm_delta",
                        "agent_id": agent_id,
                        "agent_label": agent_label,
                        "kind": kind_key,
                        "text": chunk_txt,
                    }
                )
        last_flush[0] = now

    def _on_delta(delta: dict[str, Any]) -> None:
        k = delta.get("kind")
        if k in ("content", "reasoning"):
            pending_buf[k] += str(delta.get("text") or "")
            _flush(False)

    response = provider.chat_stream(messages, tools, on_delta=_on_delta, is_cancelled=is_cancelled)
    _flush(True)
    live_sink({"type": "llm_turn_done", "agent_id": agent_id})
    return response


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return cleaned[:24] or "worker"


def _content_to_text(content: Any) -> str:
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text") or ""))
                elif item.get("type") == "image_url":
                    parts.append("[image]")
        return "\n".join(p for p in parts if p)
    return str(content or "")


def _build_user_content(text: str, images: list[dict[str, str]] | None, provider_name: str) -> str | list[dict[str, Any]]:
    if images and provider_name == "openai":
        blocks: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for img in images:
            blocks.append({"type": "image_url", "image_url": {"url": img["data_url"]}})
        return blocks
    return text

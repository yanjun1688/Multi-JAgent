"""Argument parsing, redaction, and idempotency key helpers."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _compact_args(args: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key, value in args.items():
        if key in {"content", "old_text", "new_text", "final_response", "reply"} and isinstance(value, str):
            compact[key] = f"<{len(value)} chars>"
        elif isinstance(value, str):
            compact[key] = value if len(value) <= 160 else value[:157] + "..."
        elif isinstance(value, list):
            compact[key] = f"<{len(value)} items>"
        else:
            compact[key] = value
    return compact


def _require_str(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise ValueError(f"参数 {key} 必须是字符串")
    return value


def _canonical_args_json(args: dict[str, Any]) -> str:
    """参数的规范 JSON（键序无关、无多余空白），用于幂等键与参数指纹。"""
    return json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _idempotency_key(run_id: str, tool: str, args: dict[str, Any]) -> str:
    """PLAT-01 幂等键：``sha256(run_id|tool|canonical_json(args))``。

    同一 run 内同工具同参数（与 dict 键序无关）必然得到同一个键；不同 run 互不干扰，
    这样断点重试 / 重复工具调用只会真正执行一次副作用。
    """
    payload = f"{run_id}|{tool}|{_canonical_args_json(args)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _clamp_max_chars(value: Any, *, default: int = 2000, low: int = 1, high: int = 4000) -> int:
    """把可选的字符上限参数夹到 ``[low, high]``。

    ``None`` / 布尔 / 非数字 / ``<= 0`` 一律视为非法输入，安全回落 ``default``（默认 2000）。
    """
    if value is None or isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < low:
        return default
    return min(number, high)


def _content_arg(args: dict[str, Any]) -> str:
    if "content" not in args and args.get("content_omitted"):
        raise ValueError(
            "参数 content 已因上下文压缩从历史中省略，不能直接复用该参数；请先用 read_file 读取当前文件，或提供完整内容。"
        )
    return _require_str(args, "content")


def _optional_str(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"参数 {key} 必须是字符串")
    return value

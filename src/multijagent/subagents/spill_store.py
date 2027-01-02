"""Spill Store for oversized tool outputs with head+tail preview and paginated slice reads."""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SPILL_THRESHOLD_CHARS = 32_000
DEFAULT_SPILL_HEAD_CHARS = 4_000
DEFAULT_SPILL_TAIL_CHARS = 2_000

_SPILL_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{3,80}$")


@dataclass(frozen=True, slots=True)
class SpillResult:
    spilled: bool
    text: str
    spill_id: str | None = None
    path: str | None = None
    original_chars: int = 0


class SpillStore:
    """Persists oversized tool outputs outside the model prompt and serves offset/limit slices."""

    def __init__(
        self,
        root_dir: Path,
        *,
        threshold_chars: int = DEFAULT_SPILL_THRESHOLD_CHARS,
        head_chars: int = DEFAULT_SPILL_HEAD_CHARS,
        tail_chars: int = DEFAULT_SPILL_TAIL_CHARS,
    ) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.threshold_chars = max(1, int(threshold_chars))
        self.head_chars = max(0, int(head_chars))
        self.tail_chars = max(0, int(tail_chars))
        self._lock = threading.Lock()
        self._seq = 0

    def maybe_spill(
        self,
        raw_text: str,
        *,
        tool_name: str,
        tool_call_id: str = "",
        threshold_chars: int | None = None,
    ) -> SpillResult:
        eff_threshold = int(threshold_chars) if threshold_chars is not None else self.threshold_chars
        total = len(raw_text)
        if total <= eff_threshold:
            return SpillResult(spilled=False, text=raw_text, original_chars=total)

        digest = hashlib.sha256(f"{tool_name}:{tool_call_id}:{total}:{raw_text[:256]}".encode("utf-8", errors="replace")).hexdigest()[:8]
        with self._lock:
            self._seq += 1
            seq = self._seq
        spill_id = f"spill-{seq:04d}-{digest}"
        target = self.root_dir / f"{spill_id}.txt"
        tmp = self.root_dir / f".{spill_id}.tmp"
        tmp.write_text(raw_text, encoding="utf-8")
        tmp.replace(target)

        head = raw_text[: self.head_chars] if self.head_chars else ""
        tail = raw_text[-self.tail_chars :] if self.tail_chars else ""
        marker = (
            f"\n\n[... 工具 `{tool_name}` 输出共 {total} 字符，已溢出落盘到 SpillStore（spill_id={spill_id}）。"
            f"如需查看中间内容，请调用 `read_spilled_output(spill_id=\"{spill_id}\", offset={self.head_chars}, limit=8000)` ...]\n\n"
        )
        preview = f"{head}{marker}{tail}"
        return SpillResult(
            spilled=True,
            text=preview,
            spill_id=spill_id,
            path=str(target),
            original_chars=total,
        )

    def read(self, spill_id: str, *, offset: int = 0, limit: int = 8_000) -> dict[str, Any]:
        clean_id = str(spill_id or "").strip()
        if not _SPILL_ID_RE.match(clean_id):
            raise ValueError(f"非法 spill_id: {spill_id!r}")
        target = (self.root_dir / f"{clean_id}.txt").resolve()
        if target.parent != self.root_dir.resolve():
            raise ValueError(f"非法 spill_id 路径: {spill_id!r}")
        if not target.exists():
            return {"ok": False, "error": f"找不到溢出输出: {clean_id}"}

        full_text = target.read_text(encoding="utf-8")
        total = len(full_text)
        start = max(0, int(offset))
        capped_limit = max(1, min(int(limit), 32_000))
        chunk = full_text[start : start + capped_limit]
        return {
            "ok": True,
            "spill_id": clean_id,
            "offset": start,
            "limit": capped_limit,
            "total_chars": total,
            "has_more": (start + len(chunk)) < total,
            "content": chunk,
        }

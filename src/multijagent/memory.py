"""Project rules discovery (AGENTS.md / .multijagent/rules) and memory prompt formatting."""

from __future__ import annotations

from pathlib import Path
from typing import Any

_RULE_FILES: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md", ".cursorrules")


def load_project_rules(workspace_root: str | Path, *, max_chars: int = 8000) -> dict[str, Any]:
    """Discover and concatenate workspace rule files deterministically for KV-cache stability."""
    root = Path(workspace_root).resolve()
    sources: list[str] = []
    sections: list[str] = []
    used = 0

    candidates: list[tuple[str, Path]] = []
    for name in _RULE_FILES:
        p = root / name
        if p.is_file():
            candidates.append((name, p))

    rules_dir = root / ".multijagent" / "rules"
    if rules_dir.is_dir():
        for md in sorted(rules_dir.glob("*.md"), key=lambda x: x.name.lower()):
            if md.is_file():
                candidates.append((f".multijagent/rules/{md.name}", md))

    for label, file_path in candidates:
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not text:
            continue
        remaining = max_chars - used
        if remaining <= 120:
            break
        snippet = text if len(text) <= remaining else text[:remaining] + "\n... (rules truncated)"
        sources.append(label)
        sections.append(f"### [{label}]\n{snippet}")
        used += len(snippet)

    return {
        "sources": sources,
        "content": "\n\n".join(sections),
    }


def format_memory_block(memories: list[dict[str, Any]], *, max_chars: int = 2400) -> str:
    """Format persistent memories into a concise deterministic prompt block."""
    if not memories:
        return ""
    lines: list[str] = []
    used = 0
    for mem in memories:
        scope_label = "全局" if mem.get("scope") == "global" else "工作区"
        cat = str(mem.get("category") or "general")
        content = str(mem.get("content") or "").strip().replace("\n", " ")
        if not content:
            continue
        line = f"- [{scope_label}/{cat}] ({mem.get('id')}) {content[:260]}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)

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
    """把记忆**正文**直接拼成提示词块（旧的「正文直塞」形态）。

    保留仅为向后兼容（既有调用方与测试仍在使用）。新代码请使用
    :func:`build_memory_index`：只注入轻量索引（id / 分类 / 日期 / 摘要），正文由
    ``read_memory(id)`` 按需读取，检索由 ``search_memory`` 完成，这样系统提示词的
    前缀才能长期保持稳定（不击穿 KV-cache）。
    """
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


# --------------------------------------------------------------------------- #
# MEM-01/02/03：结构化 Wiki 轻量索引（SQLite 为单一事实源）
# --------------------------------------------------------------------------- #
_SUMMARY_MAX_CHARS = 80
_INDEX_INDENT_MAX = 24


def _memory_entries(memories: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把 db 记录规范成索引条目；对缺字段 / None / 非 dict 全部兜底。"""
    entries: list[dict[str, Any]] = []
    for mem in memories or []:
        if not isinstance(mem, dict):
            continue
        content = str(mem.get("content") or "").strip()
        if not content:
            continue
        first_line = next((ln for ln in content.splitlines() if ln.strip()), "")
        summary = " ".join(first_line.split())
        if len(summary) > _SUMMARY_MAX_CHARS:
            summary = summary[: _SUMMARY_MAX_CHARS - 1] + "…"
        try:
            use_count = int(mem.get("use_count") or 0)
        except (TypeError, ValueError):
            use_count = 0
        updated_at = str(mem.get("updated_at") or "").strip()
        category = str(mem.get("category") or "general").strip() or "general"
        entries.append(
            {
                "id": str(mem.get("id") or "?").strip() or "?",
                "category": category,
                "updated_at": updated_at,
                "date": updated_at[:10],
                "use_count": max(use_count, 0),
                "summary": summary,
            }
        )
    return entries


def _entry_line(entry: dict[str, Any]) -> str:
    parts: list[str] = [entry["id"]]
    if entry["date"]:
        parts.append(entry["date"])
    if entry["use_count"] > 0:
        parts.append(f"用×{entry['use_count']}")
    if entry["summary"]:
        parts.append(entry["summary"])
    return " · ".join(parts)


def _group_entries(entries: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """按 category 字典序升序分组；组内按 (updated_at desc, id asc) 确定性排序。"""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        buckets.setdefault(entry["category"], []).append(entry)
    groups: list[tuple[str, list[dict[str, Any]]]] = []
    for category in sorted(buckets):
        items = sorted(buckets[category], key=lambda e: e["id"])  # 先 id 升序
        items = sorted(items, key=lambda e: e["updated_at"], reverse=True)  # 稳定排序：updated_at 降序
        groups.append((category, items))
    return groups


def build_memory_index(
    memories: list[dict[str, Any]],
    *,
    max_chars: int = 1800,
    per_category: int = 5,
) -> str:
    """把记忆记录渲染成**轻量、确定性、有预算**的索引文本（供系统提示词注入）。

    设计要点（ARCH-MEM-DECISION）：

    * SQLite 是唯一事实源，这里只给「id / 分类 / 日期 / 使用次数 / ≤80 字摘要」；
      正文永不进提示词，需要全文时调用 ``read_memory(id)``，需要检索时调用
      ``search_memory``——因此提示词前缀对同一份记忆集合逐字节稳定，KV-cache 不失效。
    * 确定性：分类按 ``category`` 升序，组内按 ``(updated_at desc, id asc)``，
      同样的输入必然产出逐字节相同的字符串。
    * 预算：总长度严格 ≤ ``max_chars``；超预算时先砍每类条目数、再砍类别数，
      并追加 ``…（索引已按预算截断，共 N 条）``。
    * 空输入（或无有效正文）返回空字符串。

    与 :func:`format_memory_block` 的关系：后者是旧的「正文直塞」实现，仅因向后
    兼容而保留；新代码一律使用本函数。
    """
    entries = _memory_entries(memories)
    if not entries:
        return ""

    total = len(entries)
    groups = _group_entries(entries)
    header = (
        f"记忆索引（共 {total} 条 / {len(groups)} 类；"
        "正文请用 read_memory(id)，检索请用 search_memory）："
    )
    footer = f"…（索引已按预算截断，共 {total} 条）"
    budget = max(1, int(max_chars))
    per_cat_limit = max(1, int(per_category))

    def render(pc: int, cat_limit: int, truncated: bool) -> str:
        lines: list[str] = [header]
        for category, items in groups[:cat_limit]:
            chosen = items[:pc]
            hidden = len(items) - len(chosen)
            prefix = f"- [{category}] {len(items)} 条："
            indent = " " * min(len(prefix), _INDEX_INDENT_MAX)
            lines.append(prefix + _entry_line(chosen[0]))
            for extra in chosen[1:]:
                lines.append(indent + _entry_line(extra))
            if hidden > 0:
                lines.append(indent + f"… 其余 {hidden} 条：用 search_memory 按关键词查找")
        dropped_groups = groups[cat_limit:]
        if dropped_groups:
            dropped_count = sum(len(items) for _, items in dropped_groups)
            lines.append(
                f"… 其余 {len(dropped_groups)} 类共 {dropped_count} 条未列出：用 search_memory 按关键词查找"
            )
        if truncated:
            lines.append(footer)
        return "\n".join(lines)

    # 先砍每类条目（保持全部类别），再砍类别（每类保留 1 条）。
    attempts: list[tuple[int, int]] = [(pc, len(groups)) for pc in range(per_cat_limit, 0, -1)]
    attempts.extend((1, cat_limit) for cat_limit in range(len(groups) - 1, 0, -1))
    for pc, cat_limit in attempts:
        lossy = pc < per_cat_limit or cat_limit < len(groups)
        text = render(pc, cat_limit, lossy)
        if len(text) <= budget:
            return text

    # 极端预算：即使 1 类 1 条也放不下，硬截断并保留 footer，保证总长 ≤ max_chars。
    text = render(1, 1, True)
    if len(text) <= budget:
        return text
    if budget <= len(footer):
        return footer[:budget]
    head = text[: budget - len(footer) - 1].rstrip()
    return f"{head}\n{footer}"

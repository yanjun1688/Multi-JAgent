"""Progressive-disclosure local & workspace Skills discovery and on-demand loader.

Design (2-stage progressive disclosure to avoid blowing up LLM context):
1. Discovery (`discover_skills` + `format_skills_index`):
   Scans workspace and user skill roots for `<skill-dir>/SKILL.md`, reads only the
   frontmatter (`name`, `description`) from the first 4 KB, and formats a tiny
   one-line-per-skill index for the system prompt.
2. On-demand loading (`load_skill_content`):
   Reads the full `SKILL.md` body (or a specific `references/` / `scripts/` file
   inside the skill directory) only when the agent explicitly calls `load_skill`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_MAX_FRONTMATTER_BYTES = 4096
_MAX_REFERENCES_PER_SKILL = 20
_REFERENCE_SUBDIRS = ("references", "scripts")


@dataclass(frozen=True)
class SkillEntry:
    """Metadata for a discovered skill without holding its full markdown body."""

    name: str
    description: str
    skill_file: Path
    root_dir: Path
    source: str  # "workspace" | "custom" | "global"
    references: tuple[str, ...] = ()

    def to_summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "description": self.description,
            "skill_dir": str(self.root_dir),
            "references": list(self.references),
        }


def default_skill_roots(workspace_root: Path | None = None) -> list[tuple[str, Path]]:
    """Return ordered (source, directory) skill roots from highest to lowest priority."""
    roots: list[tuple[str, Path]] = []
    if workspace_root is not None:
        ws = workspace_root.resolve()
        for rel in (".agents/skills", ".claude/skills", ".codex/skills", ".multijagent/skills"):
            roots.append(("workspace", ws / rel))

    env_dirs = os.getenv("MULTIJ_SKILLS_DIRS", "").strip()
    if env_dirs:
        for raw in env_dirs.split(os.pathsep):
            cleaned = raw.strip()
            if cleaned:
                roots.append(("custom", Path(cleaned).expanduser()))

    home = Path.home()
    for rel in (
        ".gemini/config/skills",
        ".codex/skills",
        ".claude/skills",
        ".agents/skills",
        ".multijagent/skills",
    ):
        roots.append(("global", home / rel))
    return roots


def _strip_quotes(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        return text[1:-1].strip()
    return text


def _parse_frontmatter(skill_file: Path) -> tuple[str, str]:
    """Read only the first 4 KB of SKILL.md to extract (name, description)."""
    try:
        with skill_file.open("rb") as fh:
            raw = fh.read(_MAX_FRONTMATTER_BYTES)
    except OSError:
        return skill_file.parent.name, ""

    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    name = ""
    description = ""

    if lines and lines[0].strip() == "---":
        fm_lines: list[str] = []
        for line in lines[1:]:
            if line.strip() == "---":
                break
            fm_lines.append(line)

        idx = 0
        while idx < len(fm_lines):
            raw_line = fm_lines[idx]
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or ":" not in raw_line:
                idx += 1
                continue
            key, val = raw_line.split(":", 1)
            key = key.strip().lower()
            val = val.strip()
            if key == "name" and not name:
                name = _strip_quotes(val)
                idx += 1
            elif key == "description" and not description:
                if val in {"|", ">", "|-", ">-"} or not val:
                    folded: list[str] = []
                    idx += 1
                    while idx < len(fm_lines):
                        nxt = fm_lines[idx]
                        if nxt and not nxt[0].isspace():
                            break
                        if nxt.strip():
                            folded.append(nxt.strip())
                        idx += 1
                    description = " ".join(folded)
                else:
                    description = _strip_quotes(val)
                    idx += 1
            else:
                idx += 1

    if not description:
        body_start = 0
        if lines and lines[0].strip() == "---":
            for i, line in enumerate(lines[1:], start=1):
                if line.strip() == "---":
                    body_start = i + 1
                    break
        for line in lines[body_start:]:
            s = line.strip()
            if s and not s.startswith("#") and not s.startswith("```"):
                description = s
                break

    return (name or skill_file.parent.name), description


def _find_skill_file(skill_dir: Path) -> Path | None:
    for candidate in ("SKILL.md", "skill.md"):
        path = skill_dir / candidate
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _collect_references(skill_dir: Path) -> tuple[str, ...]:
    refs: list[str] = []
    for sub in _REFERENCE_SUBDIRS:
        sub_dir = skill_dir / sub
        try:
            if not sub_dir.is_dir():
                continue
        except OSError:
            continue
        for dirpath, dirnames, filenames in os.walk(
            sub_dir,
            topdown=True,
            onerror=lambda _err: None,
            followlinks=False,
        ):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                fpath = Path(dirpath) / fname
                try:
                    if not fpath.is_file():
                        continue
                    rel = fpath.relative_to(skill_dir).as_posix()
                except (OSError, ValueError):
                    continue
                refs.append(rel)
                if len(refs) >= _MAX_REFERENCES_PER_SKILL:
                    return tuple(refs)
    return tuple(refs)


def discover_skills(
    workspace_root: Path | None = None,
    *,
    roots: list[tuple[str, Path]] | None = None,
) -> list[SkillEntry]:
    """Discover local and workspace skills without loading full SKILL.md bodies."""
    target_roots = roots if roots is not None else default_skill_roots(workspace_root)
    seen_names: set[str] = set()
    entries: list[SkillEntry] = []

    for source, root_dir in target_roots:
        try:
            if not root_dir.is_dir():
                continue
            children = sorted(root_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue

        for child in children:
            if child.name.startswith("."):
                continue
            try:
                if not child.is_dir():
                    continue
            except OSError:
                continue
            skill_file = _find_skill_file(child)
            if skill_file is None:
                continue
            name, description = _parse_frontmatter(skill_file)
            key = name.strip().lower()
            if not key or key in seen_names:
                continue
            seen_names.add(key)
            entries.append(
                SkillEntry(
                    name=name.strip(),
                    description=description.strip(),
                    skill_file=skill_file,
                    root_dir=child,
                    source=source,
                    references=_collect_references(child),
                )
            )

    entries.sort(key=lambda s: s.name.lower())
    return entries


def format_skills_index(
    skills: list[SkillEntry],
    *,
    index_threshold: int = 15,
    max_desc_chars: int = 140,
) -> str:
    """Format a hybrid adaptive catalog: compact index when <= threshold, pure search hint when > threshold."""
    if not skills:
        return ""
    if len(skills) > index_threshold:
        return (
            f"本机与工作区共发现 {len(skills)} 个可用 Skills（超过 {index_threshold} 个，已自动切换为按需检索模式以节省上下文）。\n"
            "当任务涉及本机浏览器、外部软件、特定领域或工作流时，请先调用 `list_skills(query=...)` 搜索匹配技能，"
            "再调用 `load_skill(name=...)` 加载完整指南。"
        )
    lines = [
        "仅列出技能名称与简介以节省上下文；当任务涉及某项本机工具、浏览器或领域能力时，"
        "必须先调用 `load_skill(name=...)` 按需加载其完整说明后再执行。",
    ]
    for skill in skills:
        desc = " ".join(skill.description.split())
        if len(desc) > max_desc_chars:
            desc = desc[: max_desc_chars - 1].rstrip() + "…"
        if desc:
            lines.append(f"- `{skill.name}` [{skill.source}]: {desc}")
        else:
            lines.append(f"- `{skill.name}` [{skill.source}]")
    return "\n".join(lines)


def load_skill_content(
    skills: list[SkillEntry],
    name: str,
    *,
    reference: str = "",
    max_chars: int = 24_000,
) -> dict[str, Any]:
    """Lazily read a skill's SKILL.md or one of its reference files."""
    target = name.strip().lower()
    if not target:
        return {"ok": False, "error": "技能名称 name 不能为空"}

    matched: SkillEntry | None = None
    for skill in skills:
        if skill.name.lower() == target:
            matched = skill
            break
    if matched is None:
        return {
            "ok": False,
            "error": f"未找到技能: {name}",
            "available_skills": [s.name for s in skills[:30]],
        }

    ref_clean = reference.strip().replace("\\", "/")
    while ref_clean.startswith("./"):
        ref_clean = ref_clean[2:]
    if ref_clean:
        root_resolved = matched.root_dir.resolve()
        target_file = (matched.root_dir / ref_clean).resolve()
        if not target_file.is_relative_to(root_resolved):
            return {"ok": False, "error": f"非法引用路径（越出技能目录）: {reference}"}
        if not target_file.is_file():
            return {
                "ok": False,
                "error": f"技能 `{matched.name}` 中不存在参考文件: {ref_clean}",
                "references": list(matched.references),
            }
        rel_path = ref_clean
    else:
        target_file = matched.skill_file
        rel_path = matched.skill_file.name

    try:
        raw = target_file.read_bytes()
    except OSError as exc:
        return {"ok": False, "error": f"读取技能文件失败: {exc}"}

    text = raw.decode("utf-8", errors="replace")
    limit = max(500, min(int(max_chars), 50_000))
    truncated = len(text) > limit
    return {
        "ok": True,
        "name": matched.name,
        "source": matched.source,
        "skill_dir": str(matched.root_dir),
        "path": rel_path,
        "content": text[:limit],
        "truncated": truncated,
        "references": list(matched.references),
    }

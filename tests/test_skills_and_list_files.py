"""Tests for depth-aware Workspace scanning and hybrid adaptive local Skills."""

from __future__ import annotations

import subprocess
from pathlib import Path

from multijagent.checkpoints import ApprovalManager, CheckpointManager, detect_high_risk
from multijagent.config import Settings
from multijagent.skills import (
    SkillEntry,
    discover_skills,
    format_skills_index,
    load_skill_content,
)
from multijagent.storage import Workspace
from multijagent.subagents.compaction import IMAGE_EQUIVALENT_CHARS, compact_history, history_size
from multijagent.subagents.profiles import SubAgentRegistry, build_main_agent_system_prompt
from multijagent.subagents.tools import AgentToolExecutor


def test_list_entries_is_strictly_depth_one_dirs_first(tmp_path: Path) -> None:
    (tmp_path / "src" / "nested").mkdir(parents=True)
    (tmp_path / "src" / "nested" / "deep.py").write_text("x", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text("hi", encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)

    ws = Workspace(tmp_path)
    entries = ws.list_entries(limit=40)
    assert entries == [
        {"path": "docs/", "type": "dir", "size": 0},
        {"path": "src/", "type": "dir", "size": 0},
        {"path": "README.md", "type": "file", "size": 2},
    ]


def test_list_files_respects_max_depth_and_survives_broken_symlink(tmp_path: Path, monkeypatch) -> None:
    import os as _os

    (tmp_path / "top.txt").write_text("1", encoding="utf-8")
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    (tmp_path / "a" / "l2.txt").write_text("2", encoding="utf-8")
    (tmp_path / "a" / "b" / "l3.txt").write_text("3", encoding="utf-8")
    (tmp_path / "a" / "b" / "c" / "l4.txt").write_text("4", encoding="utf-8")

    ws = Workspace(tmp_path)
    assert [i["path"] for i in ws.list_files(max_depth=1)] == ["top.txt"]
    assert sorted(i["path"] for i in ws.list_files(max_depth=2)) == ["a/l2.txt", "top.txt"]

    (tmp_path / "broken_link").write_text("temp", encoding="utf-8")
    orig_scandir = _os.scandir

    class _BrokenEntry:
        def __init__(self, inner):
            self._inner = inner
            self.name = inner.name
            self.path = inner.path

        def is_dir(self, follow_symlinks: bool = False) -> bool:
            return self._inner.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, follow_symlinks: bool = False) -> bool:
            return self._inner.is_file(follow_symlinks=follow_symlinks)

        def stat(self, follow_symlinks: bool = False):
            if self.name == "broken_link":
                raise FileNotFoundError(2, "No such file or directory", self.path)
            return self._inner.stat(follow_symlinks=follow_symlinks)

    class _ScandirCtx:
        def __init__(self, ctx):
            self._ctx = ctx

        def __enter__(self):
            entries = self._ctx.__enter__()
            return [_BrokenEntry(e) for e in entries]

        def __exit__(self, *args):
            return self._ctx.__exit__(*args)

    monkeypatch.setattr(_os, "scandir", lambda p: _ScandirCtx(orig_scandir(p)))
    assert [i["path"] for i in ws.list_files(max_depth=1)] == ["top.txt"]


def test_list_files_respects_gitignore_in_git_repo(tmp_path: Path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / ".gitignore").write_text("my_huge_random_dump/\n*.log\n", encoding="utf-8")
    (tmp_path / "my_huge_random_dump").mkdir()
    (tmp_path / "my_huge_random_dump" / "big.bin").write_text("ignored", encoding="utf-8")
    (tmp_path / "debug.log").write_text("ignored", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")

    ws = Workspace(tmp_path)
    paths = [i["path"] for i in ws.list_files()]
    assert "app.py" in paths
    assert "my_huge_random_dump/big.bin" not in paths
    assert "debug.log" not in paths


def test_discover_skills_progressive_disclosure_and_precedence(tmp_path: Path) -> None:
    ws_root = tmp_path / "repo"
    global_root = tmp_path / "global_skills"

    ws_ego = ws_root / ".agents" / "skills" / "ego-browser"
    (ws_ego / "references").mkdir(parents=True)
    (ws_ego / "SKILL.md").write_text(
        "---\nname: ego-browser\ndescription: Workspace browser override\n---\n\n# Body\nSECRET_BODY_SHOULD_NOT_BE_IN_INDEX\n",
        encoding="utf-8",
    )
    (ws_ego / "references" / "mcp.md").write_text("# MCP Fallback\nDetails here.", encoding="utf-8")

    g_ego = global_root / "ego-browser"
    g_ego.mkdir(parents=True)
    (g_ego / "SKILL.md").write_text(
        "---\nname: ego-browser\ndescription: Global browser\n---\n\nGlobal body",
        encoding="utf-8",
    )

    g_other = global_root / "pdf-helper"
    g_other.mkdir(parents=True)
    (g_other / "SKILL.md").write_text(
        "---\nname: pdf-helper\ndescription: >\n  Extract text and tables\n  from PDF files.\n---\n\nPDF_BODY_TEXT",
        encoding="utf-8",
    )

    skills = discover_skills(
        roots=[
            ("workspace", ws_root / ".agents" / "skills"),
            ("global", global_root),
        ]
    )
    assert [s.name for s in skills] == ["ego-browser", "pdf-helper"]
    assert skills[0].source == "workspace"
    assert skills[0].description == "Workspace browser override"
    assert skills[0].references == ("references/mcp.md",)
    assert skills[1].description == "Extract text and tables from PDF files."

    index = format_skills_index(skills)
    assert "ego-browser" in index
    assert "pdf-helper" in index
    assert "SECRET_BODY_SHOULD_NOT_BE_IN_INDEX" not in index
    assert "PDF_BODY_TEXT" not in index

    loaded = load_skill_content(skills, "ego-browser")
    assert loaded["ok"] is True
    assert "SECRET_BODY_SHOULD_NOT_BE_IN_INDEX" in loaded["content"]

    ref_loaded = load_skill_content(skills, "ego-browser", reference="references/mcp.md")
    assert ref_loaded["ok"] is True
    assert "MCP Fallback" in ref_loaded["content"]

    traversal = load_skill_content(skills, "ego-browser", reference="../../global_skills/pdf-helper/SKILL.md")
    assert traversal["ok"] is False
    assert "越出" in traversal["error"]


def test_format_skills_index_switches_to_search_mode_above_threshold(tmp_path: Path) -> None:
    many = [
        SkillEntry(
            name=f"skill-{i:02d}",
            description=f"Desc {i}",
            skill_file=tmp_path / f"skill-{i:02d}" / "SKILL.md",
            root_dir=tmp_path / f"skill-{i:02d}",
            source="global",
        )
        for i in range(16)
    ]
    catalog = format_skills_index(many, index_threshold=15)
    assert "16 个可用 Skills" in catalog
    assert "list_skills" in catalog
    assert "skill-00" not in catalog
    assert "skill-15" not in catalog


def test_tool_executor_list_and_load_skill_and_prompt_injection(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws"
    skill_dir = ws_root / ".multijagent" / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo skill summary\n---\n\nFULL_STEP_BY_STEP_GUIDE\n",
        encoding="utf-8",
    )

    skills = discover_skills(ws_root, roots=[("workspace", ws_root / ".multijagent" / "skills")])
    catalog = format_skills_index(skills)
    settings = Settings(root=ws_root, data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")

    prompt = build_main_agent_system_prompt(
        SubAgentRegistry(),
        settings,
        workspace_root=str(ws_root),
        skills_catalog=catalog,
    )
    assert "demo-skill" in prompt
    assert "Demo skill summary" in prompt
    assert "FULL_STEP_BY_STEP_GUIDE" not in prompt

    class _DummyRuntime:
        def __init__(self, sk):
            self.skills = sk

    executor = AgentToolExecutor(
        settings=settings,
        run_id="run-test",
        agent_id="main-agent",
        agent_label="主 Agent",
        allowed_tools=("list_skills", "load_skill"),
        write_scope=(),
        artifacts=None,  # type: ignore[arg-type]
        workspace=Workspace(ws_root),
        test_runner=None,  # type: ignore[arg-type]
        deployment_manager=None,  # type: ignore[arg-type]
        runtime=_DummyRuntime(skills),  # type: ignore[arg-type]
        depth=0,
        permission_mode="read_only",
        emit=lambda *_args: None,
        checkpoints=CheckpointManager(tmp_path / "cp"),
        approvals=ApprovalManager(enabled=False, emit=lambda *_a: None, is_cancelled=lambda: False),
    )

    assert executor.allowed("list_skills")
    assert executor.allowed("load_skill")

    listed, term1 = executor.call("list_skills", {"query": "demo"})
    assert term1 is None
    assert listed["ok"] is True
    assert listed["count"] == 1
    assert listed["skills"][0]["name"] == "demo-skill"

    loaded, term2 = executor.call("load_skill", {"name": "demo-skill"})
    assert term2 is None
    assert loaded["ok"] is True
    assert "FULL_STEP_BY_STEP_GUIDE" in loaded["content"]


def test_history_size_does_not_count_image_base64_and_avoids_amnesia_compaction() -> None:
    huge_b64 = "data:image/png;base64," + ("A" * 400_000)
    messages = [
        {"role": "system", "content": "system prompt"},
        {"role": "user", "content": "create repo"},
        {"role": "assistant", "content": "repo created at https://github.com/u/r"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "check CI screenshot"},
                {"type": "image_url", "image_url": {"url": huge_b64}},
            ],
        },
    ]
    sz = history_size(messages)
    assert sz < IMAGE_EQUIVALENT_CHARS + 500

    did_compact, before_c, after_c = compact_history(messages, 120_000)
    assert did_compact is False
    assert before_c == after_c
    assert len(messages) == 4


def test_detect_high_risk_allows_code_formatters_and_blocks_disk_format(tmp_path: Path) -> None:
    assert detect_high_risk("run_command", {"command": "uv run ruff format --check src tests"}, tmp_path) is None
    assert detect_high_risk("run_command", {"command": "git format-patch -1 HEAD"}, tmp_path) is None
    assert detect_high_risk("run_command", {"command": "clang-format -i main.cpp"}, tmp_path) is None

    risk_disk = detect_high_risk("run_command", {"command": "format C: /FS:NTFS"}, tmp_path)
    assert risk_disk is not None and risk_disk[0] == "destructive_command"

    risk_shut = detect_high_risk("run_command", {"command": "shutdown /s /t 0"}, tmp_path)
    assert risk_shut is not None and risk_shut[0] == "destructive_command"

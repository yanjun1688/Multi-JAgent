"""Tests for depth-aware Workspace scanning and hybrid adaptive local Skills."""

from __future__ import annotations

import subprocess
from pathlib import Path

from multijagent.checkpoints import ApprovalManager, CheckpointManager
from multijagent.config import Settings
from multijagent.skills import (
    SkillEntry,
    discover_skills,
    format_skills_index,
    load_skill_content,
)
from multijagent.storage import Workspace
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
    (tmp_path / "top.txt").write_text("1", encoding="utf-8")
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    (tmp_path / "a" / "l2.txt").write_text("2", encoding="utf-8")
    (tmp_path / "a" / "b" / "l3.txt").write_text("3", encoding="utf-8")
    (tmp_path / "a" / "b" / "c" / "l4.txt").write_text("4", encoding="utf-8")

    ws = Workspace(tmp_path)
    assert [i["path"] for i in ws.list_files(max_depth=1)] == ["top.txt"]
    assert sorted(i["path"] for i in ws.list_files(max_depth=2)) == ["a/l2.txt", "top.txt"]

    (tmp_path / "broken_link").write_text("temp", encoding="utf-8")
    orig_stat = Path.stat

    def flaky_stat(self: Path, *args, **kwargs):
        if self.name == "broken_link":
            raise FileNotFoundError(2, "No such file or directory", str(self))
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)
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

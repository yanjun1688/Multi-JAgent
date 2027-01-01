"""Regression tests for plain-Q&A task routing and misleading inherited git status."""

from __future__ import annotations

import subprocess
from pathlib import Path

from multijagent.models import TaskBrief
from multijagent.service import RunService
from multijagent.storage import Workspace
from multijagent.subagents.profiles import SubAgentRegistry, build_main_agent_system_prompt
from multijagent.subagents.prompt_layers import PromptSection, compose_prompt_sections
from multijagent.subagents.runtime import SubAgentOrchestrator
from multijagent.tools.git_ops import git_status_and_diff


def test_plain_qa_prompt_does_not_force_files_or_subagents(make_settings, tmp_path: Path) -> None:
    settings = make_settings()
    prompt = build_main_agent_system_prompt(SubAgentRegistry(), settings)
    assert "信息型请求" in prompt
    assert "直接把完整回答写在 `finish_task` 的 `final_response` 中" in prompt
    assert "不要派生子代理，不要调用 write_file / edit_file / write_artifact" in prompt
    assert "工作区、子代理和测试是可用能力，不是强制流程" in prompt
    assert "主 Agent 单轮最大步数" in prompt
    assert "交付型请求" in prompt

    ws_dir = tmp_path / "qa-ws"
    ws_dir.mkdir()
    user_prompt = SubAgentOrchestrator._build_main_user_prompt(
        {
            "title": "为我介绍一下某本小说",
            "brief": {"title": "为我介绍一下某本小说", "description": "为我介绍一下某本小说"},
        },
        Workspace(ws_dir),
        resume=False,
        resume_note="",
    )
    assert "先判断任务类型" in user_prompt
    assert "不要为了使用工具而创建文件" in user_prompt
    assert "只有确实需要交付文件" in user_prompt


def test_prompt_layers_are_ordered_and_removable() -> None:
    rendered = compose_prompt_sections(
        [
            PromptSection("delivery", 30, "DELIVERY"),
            PromptSection("identity", 0, "IDENTITY"),
            PromptSection("empty-rule", 10, "   "),
            PromptSection("task-routing", 20, "ROUTING"),
        ]
    )
    assert rendered == "IDENTITY\n\nROUTING\n\nDELIVERY"


def test_default_run_workspace_does_not_inherit_control_repo_git_status(make_settings, tmp_path: Path) -> None:
    repo = tmp_path / "control_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    settings = make_settings(root=repo, data_dir=repo / "data", runs_dir=repo / "runs")
    service = RunService(settings)
    run = service.create_run(TaskBrief(title="普通问答", description="介绍一本书，不需要写文件或操作 Git。"))

    # The run's default workspace is nested in the control repo, but it is an
    # isolated, gitignored directory; it must not appear to the user as a Git task.
    assert Path(run["workspace_path"]).resolve().is_relative_to((repo / "runs").resolve())
    assert git_status_and_diff(repo)["is_git_repo"] is True
    git_info = service.get_run_git_info(run["id"])
    assert git_info["is_git_repo"] is False
    assert git_info["changed_files"] == []
    assert git_info["diff"] == ""


def test_explicit_repository_workspace_still_gets_git_status(make_settings, tmp_path: Path) -> None:
    repo = tmp_path / "real_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    settings = make_settings(root=tmp_path, data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    service = RunService(settings)
    run = service.create_run(
        TaskBrief(title="仓库任务", description="这是明确指向 Git 仓库的工作区任务。"),
        workspace_path=str(repo),
    )
    assert service.get_run_git_info(run["id"])["is_git_repo"] is True

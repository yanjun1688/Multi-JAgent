"""Offline DemoProvider: replay the bundled DeskFlow scenario through real tools.

This is deliberately a provider, not a shortcut around the pipeline. The demo
still executes every agent turn, tool permission check, artifact write, gate,
real pytest subprocess, local uvicorn deployment and health check. Only the
"model decisions" are pre-authored, which makes the workflow deterministic and
usable without an API key.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

from ..models import TaskBrief
from ..pipeline import STAGE_IDS
from .base import LLMProvider, LLMResponse, ProviderError, ToolCall

DEMO_PRESET = "deskflow"
DEMO_MODEL = "scripted-deskflow-v1"

_FRONTEND_FILES = ("app/static/index.html", "app/static/styles.css", "app/static/app.js")
_BACKEND_FILES = ("app/__init__.py", "app/main.py", "requirements.txt")
_QA_FILES = ("tests/test_api.py", "tests/test_ui.py", "tests/test_acceptance.py")
_DEVOPS_FILES = (
    "Dockerfile",
    "docker-compose.yml",
    ".dockerignore",
    ".github/workflows/ci.yml",
    "deploy/runbook.md",
    "deploy/smoke_test.py",
    "README.md",
)

_ARTIFACTS: dict[str, tuple[str, ...]] = {
    "requirements": ("requirements.md", "requirements.json"),
    "product": ("product.md", "backlog.json", "contracts.md"),
    "ui_design": ("design-system.json", "ui-spec.md", "wireframe.html"),
    "qa": ("test-plan.md",),
}

_FINISH: dict[str, dict[str, str]] = {
    "requirements": {
        "summary": "已将业务诉求结构化为 3 类用户画像、8 条需求、8 条验收标准、6 条非功能要求，并登记范围外事项、假设与 4 项风险。",
        "handoff": "产品阶段请确保 backlog 覆盖 REQ-001 至 REQ-008，并锁定实体、状态机、API 与可访问性契约。",
    },
    "product": {
        "summary": "已收敛 MVP：5 个 Epic、12 个用户故事、35 点估算，覆盖全部 8 条需求与验收标准，并形成 6 项产品决策与发布标准。",
        "handoff": "UI 请依据需求与契约输出设计系统、规范与线框图；前后端共同遵循 contracts.md 中的实体、API、排序、状态机与安全约定。",
    },
    "ui_design": {
        "summary": "已定义品牌令牌、字体/间距/动效体系、四个界面的信息架构与状态规范、响应式断点与 WCAG 2.1 AA 清单，并输出低保真线框图。",
        "handoff": "前端请用系统字体与内联 SVG 落地令牌，保留 contracts.md 中的 id、data-action 与 aria 标记；QA 请静态检查可访问性、响应式与离线自包含。",
    },
    "frontend": {
        "summary": "已交付无依赖单页前端：总览、工单列表/我的请求、新建工单弹窗、详情抽屉，覆盖筛选搜索、评论、状态操作与加载/空/错误态，并转义全部动态文本。",
        "handoff": "后端请实现 contracts.md 的 API、校验、排序与静态托管，不要覆盖 app/static；QA 请重点验证筛选组合、对话框语义与离线资源。",
    },
    "backend": {
        "summary": "已交付 FastAPI + SQLite 服务：10 张种子工单、组合筛选与转义搜索、创建校验、详情/转交、状态机、评论、SLA 统计、健康检查与前端同源托管。",
        "handoff": "QA 请直接运行 pytest 验证全部验收标准；失败时按契约区分责任阶段。运维请以 app.main:app 启动、设置 DESKFLOW_DB 并执行部署冒烟。",
    },
    "qa": {
        "summary": "已编写 API 契约、前端静态契约与验收场景测试，并通过平台 run_tests 在子进程中真实执行 pytest；通过数、耗时与明细以平台生成的 test-results.json 与 test-report.md 为准。",
        "handoff": "测试证据已生成；请运维阶段基于通过结果完成本地部署，确认 /api/health、首页、OpenAPI 与核心 API 可用，并保留 deployment.json。",
    },
    "devops": {
        "summary": "已交付 Dockerfile、docker-compose、.dockerignore、CI 工作流、运行手册、冒烟脚本与 README，并完成本地健康部署及首页、OpenAPI、核心 API 冒烟检查。",
        "handoff": "交付完成：使用 deployment.json 中的 URL 访问应用；容器化、监控、备份与回滚步骤见 deploy/runbook.md。",
    },
}


def _scenario_file(*parts: str) -> Any:
    return resources.files("multijagent.demo_scenario").joinpath(*parts)


@lru_cache(maxsize=1)
def load_demo_brief() -> TaskBrief:
    raw = _scenario_file("scenario.json").read_text(encoding="utf-8")
    payload = json.loads(raw)
    return TaskBrief(
        title=payload["title"],
        description=payload["description"],
        target_users=list(payload.get("target_users", [])),
        constraints=list(payload.get("constraints", [])),
        preset=payload.get("preset", DEMO_PRESET),
    )


def is_demo_brief(brief: TaskBrief) -> bool:
    expected = load_demo_brief()
    return (
        brief.preset == DEMO_PRESET
        and brief.title == expected.title
        and brief.description == expected.description
        and brief.target_users == expected.target_users
        and brief.constraints == expected.constraints
    )


def demo_workspace_files() -> tuple[str, ...]:
    return _FRONTEND_FILES + _BACKEND_FILES + _QA_FILES + _DEVOPS_FILES


def _read_artifact(name: str) -> str:
    return _scenario_file("artifacts", name).read_text(encoding="utf-8")


def _read_workspace_file(relative_path: str) -> str:
    *parents, filename = relative_path.split("/")
    return _scenario_file("files", *parents, filename).read_text(encoding="utf-8")


class DemoProvider(LLMProvider):
    name = "demo"
    model = DEMO_MODEL

    def __init__(self) -> None:
        self._stage = ""
        self._turn = 0
        self._call_seq = 0

    def begin_stage(self, stage_id: str) -> None:
        if stage_id not in STAGE_IDS:
            raise ProviderError(f"DemoProvider 收到未知阶段: {stage_id}")
        self._stage = stage_id
        self._turn = 0
        self._call_seq = 0

    def _call(self, name: str, arguments: dict[str, Any]) -> ToolCall:
        self._call_seq += 1
        return ToolCall(id=f"demo_{self._stage}_{self._call_seq}", name=name, arguments=arguments)

    def _finish_call(self) -> ToolCall:
        payload = _FINISH[self._stage]
        return self._call(
            "finish_stage",
            {
                "status": "completed",
                "summary": payload["summary"],
                "handoff": payload["handoff"],
                "defects": [],
            },
        )

    def _artifact_calls(self, stage_id: str) -> list[ToolCall]:
        calls: list[ToolCall] = []
        for name in _ARTIFACTS.get(stage_id, ()):
            calls.append(self._call("write_artifact", {"name": name, "content": _read_artifact(name)}))
        return calls

    def _file_calls(self, paths: tuple[str, ...]) -> list[ToolCall]:
        return [
            self._call("write_file", {"path": path, "content": _read_workspace_file(path)})
            for path in paths
        ]

    def _steps(self) -> list[list[ToolCall]]:
        stage = self._stage
        if stage == "requirements":
            return [self._artifact_calls(stage), [self._finish_call()]]
        if stage == "product":
            return [self._artifact_calls(stage), [self._finish_call()]]
        if stage == "ui_design":
            return [self._artifact_calls(stage), [self._finish_call()]]
        if stage == "frontend":
            return [self._file_calls(_FRONTEND_FILES), [self._finish_call()]]
        if stage == "backend":
            return [self._file_calls(_BACKEND_FILES), [self._finish_call()]]
        if stage == "qa":
            first_turn = self._artifact_calls("qa") + self._file_calls(_QA_FILES)
            return [first_turn, [self._call("run_tests", {})], [self._finish_call()]]
        if stage == "devops":
            return [
                self._file_calls(_DEVOPS_FILES),
                [self._call("deploy_local", {})],
                [self._finish_call()],
            ]
        raise ProviderError(f"DemoProvider 不支持阶段: {stage}")

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:  # noqa: ARG002
        if not self._stage:
            raise ProviderError("DemoProvider 尚未通过 begin_stage 指定阶段")
        try:
            steps = self._steps()
        except FileNotFoundError as exc:
            raise ProviderError(f"演示场景夹具缺失: {exc}") from exc
        if self._turn >= len(steps):
            return LLMResponse(content="演示脚本已经执行完毕，没有更多工具调用。", tool_calls=[])
        calls = steps[self._turn]
        self._turn += 1
        return LLMResponse(content="", tool_calls=calls, usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})

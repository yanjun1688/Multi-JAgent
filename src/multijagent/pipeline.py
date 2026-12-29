"""The delivery pipeline as declarative data: roles, order, tools and outputs.

Both the runtime (agent tool policies, gates) and the dashboard read from these
definitions, so the published workflow cannot drift away from the real one.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class StageSpec:
    id: str
    order: int
    name: str
    english_name: str
    agent_name: str
    monogram: str
    mission: str
    required_artifacts: tuple[str, ...] = ()
    required_files: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    accent: str = "#1f6f5c"


STAGES: tuple[StageSpec, ...] = (
    StageSpec(
        id="requirements",
        order=1,
        name="需求分析",
        english_name="Requirements",
        agent_name="需求分析师",
        monogram="RQ",
        mission="把一句话业务诉求拆成可验证的用户故事、验收标准、非功能约束与风险假设。",
        required_artifacts=("requirements.md", "requirements.json"),
        tools=("read_artifact", "write_artifact", "finish_stage"),
        accent="#2f6f5e",
    ),
    StageSpec(
        id="product",
        order=2,
        name="产品规划",
        english_name="Product",
        agent_name="产品经理",
        monogram="PM",
        mission="收敛 MVP 范围，排出带优先级的用户故事，定义功能契约、指标与发布标准。",
        required_artifacts=("product.md", "backlog.json", "contracts.md"),
        tools=("read_artifact", "write_artifact", "finish_stage"),
        accent="#c07b33",
    ),
    StageSpec(
        id="ui_design",
        order=3,
        name="UI 设计",
        english_name="UI Design",
        agent_name="UI 设计师",
        monogram="UX",
        mission="把产品范围翻译为设计令牌、页面信息架构、交互状态与可访问性规范，并给出线框图。",
        required_artifacts=("design-system.json", "ui-spec.md", "wireframe.html"),
        tools=("read_artifact", "write_artifact", "finish_stage"),
        accent="#8a5fa8",
    ),
    StageSpec(
        id="frontend",
        order=4,
        name="前端开发",
        english_name="Frontend",
        agent_name="前端工程师",
        monogram="FE",
        mission="按照设计令牌与功能契约实现可交互、可访问、能调用真实 API 的静态前端。",
        required_files=("app/static/index.html", "app/static/styles.css", "app/static/app.js"),
        tools=("read_artifact", "read_file", "list_files", "write_file", "finish_stage"),
        accent="#296f9c",
    ),
    StageSpec(
        id="backend",
        order=5,
        name="后端开发",
        english_name="Backend",
        agent_name="后端工程师",
        monogram="BE",
        mission="实现带校验与 SQLite 持久化的 FastAPI 服务，托管前端静态资源并满足前后端契约。",
        required_files=("app/__init__.py", "app/main.py", "requirements.txt"),
        tools=("read_artifact", "read_file", "list_files", "write_file", "finish_stage"),
        accent="#3c5f8f",
    ),
    StageSpec(
        id="qa",
        order=6,
        name="测试验证",
        english_name="Quality Assurance",
        agent_name="测试工程师",
        monogram="QA",
        mission="把验收标准转成自动化测试，实际运行并报告可信结果；发现缺陷时指明责任角色。",
        required_artifacts=("test-plan.md",),
        required_files=("tests/test_api.py", "tests/test_ui.py"),
        tools=("read_artifact", "read_file", "list_files", "write_file", "write_artifact", "run_tests", "finish_stage"),
        accent="#a8543f",
    ),
    StageSpec(
        id="devops",
        order=7,
        name="运维部署",
        english_name="DevOps",
        agent_name="运维工程师",
        monogram="OP",
        mission="补齐容器化、CI、运行手册，执行本地部署与健康检查，交付可访问的实例和证据。",
        required_artifacts=("deployment.json",),
        required_files=(
            "Dockerfile",
            "docker-compose.yml",
            ".dockerignore",
            ".github/workflows/ci.yml",
            "deploy/runbook.md",
        ),
        tools=("read_artifact", "read_file", "list_files", "write_file", "write_artifact", "deploy_local", "finish_stage"),
        accent="#1c6a73",
    ),
)

STAGES_BY_ID: dict[str, StageSpec] = {stage.id: stage for stage in STAGES}
STAGE_IDS: tuple[str, ...] = tuple(stage.id for stage in STAGES)
STAGE_INDEX: dict[str, int] = {stage.id: index for index, stage in enumerate(STAGES)}


def stage_spec(stage_id: str) -> StageSpec:
    try:
        return STAGES_BY_ID[stage_id]
    except KeyError as exc:  # pragma: no cover - defensive
        raise ValueError(f"未知阶段: {stage_id}") from exc


def stages_as_dicts() -> list[dict]:
    return [asdict(stage) for stage in STAGES]


def next_stage(stage_id: str) -> StageSpec | None:
    index = STAGE_INDEX[stage_id]
    return STAGES[index + 1] if index + 1 < len(STAGES) else None


def previous_stage(stage_id: str) -> StageSpec | None:
    index = STAGE_INDEX[stage_id]
    return STAGES[index - 1] if index > 0 else None

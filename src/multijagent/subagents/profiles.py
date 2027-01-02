"""Built-in and dynamic SubAgent profiles and prompt builders."""

from __future__ import annotations

import os
import threading
from dataclasses import asdict, dataclass
from typing import Any

from ..config import Settings
from ..models import DefineSubAgentArgs
from .harness import AgentHarness
from .prompt_layers import PromptSection, compose_prompt_sections

WORKSPACE_READ_TOOLS: tuple[str, ...] = (
    "read_file",
    "list_files",
    "grep_search",
    "glob_files",
    "read_artifact",
    "list_skills",
    "load_skill",
    "web_search",
    "fetch_url",
    "git_status",
    "git_diff",
    "read_memory",
    "read_spilled_output",
)

WORKSPACE_WRITE_TOOLS: tuple[str, ...] = (
    "write_file",
    "edit_file",
    "multi_edit_file",
    "delete_file",
)

SUBAGENT_ORCHESTRATION_TOOLS: tuple[str, ...] = (
    "define_subagent",
    "spawn_subagent",
    "send_subagent_message",
    "wait_subagents",
    "list_subagents",
    "get_subagent_result",
    "cancel_subagent",
)

ALL_SUBAGENT_ASSIGNABLE_TOOLS: tuple[str, ...] = (
    *WORKSPACE_READ_TOOLS,
    *WORKSPACE_WRITE_TOOLS,
    "write_artifact",
    "run_tests",
    "deploy_local",
    "run_command",
    "command_status",
    "stop_command",
    # read_memory 已随 *WORKSPACE_READ_TOOLS 展开进本元组（只读角色默认可用）。
    "save_memory",
    "search_memory",
    "delete_memory",
)


@dataclass(frozen=True)
class SubAgentProfile:
    name: str
    display_name: str
    description: str
    system_prompt: str
    tools: tuple[str, ...]
    default_write_scope: tuple[str, ...] = ()
    allow_nested_subagents: bool = False
    max_turns: int | None = None
    accent: str = "#2f6f5e"
    builtin: bool = True

    def to_public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tools"] = list(self.tools)
        data["default_write_scope"] = list(self.default_write_scope)
        return data


BUILTIN_PROFILES: dict[str, SubAgentProfile] = {
    "explorer": SubAgentProfile(
        name="explorer",
        display_name="代码探索者",
        description="只读探索工作区、搜索代码结构、定位关键符号与依赖关系，绝不修改任何文件。",
        system_prompt=(
            "你是代码探索者（Explorer SubAgent），专精于快速、准确地调研工作区文件与已有产物。\n"
            "- 使用 list_files、glob_files、grep_search、read_file（支持行号范围）与 read_artifact 收集事实。\n"
            "- 只报告你亲眼读取到的文件路径、符号名、行数和逻辑，禁止猜测或编造未读文件。\n"
            "- 完成后调用 reply_to_parent，把清晰、结构化的调研结论返回给主 Agent。"
        ),
        tools=(*WORKSPACE_READ_TOOLS, "reply_to_parent"),
        default_write_scope=(),
        accent="#296f9c",
    ),
    "architect": SubAgentProfile(
        name="architect",
        display_name="方案架构师",
        description="分析任务目标与现有代码，设计技术方案、接口契约、模块拆分与验收标准，并产出架构文档。",
        system_prompt=(
            "你是方案架构师（Architect SubAgent）。\n"
            "- 先调研工作区现有文件、数据库表、API 路由与架构约定，再结合任务目标产出清晰可执行的技术架构方案。\n"
            "- 改造已有大型项目时，必须保持向后兼容：不破坏现有表结构、已有路由契约与现有测试。\n"
            "- 使用 write_artifact 将设计文档（如 architecture.md、contracts.md）持久化，明确文件清单、模块边界、数据模型、关键接口与测试策略。\n"
            "- 完成后调用 reply_to_parent，向主 Agent 汇报核心设计决策、产物名称与实施建议。"
        ),
        tools=(*WORKSPACE_READ_TOOLS, "write_artifact", "reply_to_parent"),
        default_write_scope=(),
        accent="#8a5fa8",
    ),
    "coder": SubAgentProfile(
        name="coder",
        display_name="开发工程师",
        description="在授权目录内编写或局部编辑代码、修复缺陷并运行测试，交付可运行的真实实现。",
        system_prompt=(
            "你是开发工程师（Coder SubAgent）。\n"
            "- 先用 read_file（带 start_line/end_line 分段读取）/ grep_search / read_artifact 了解现有代码与设计契约。\n"
            "- 修改已有文件（尤其是 >200 行的现有文件）**严禁用 write_file 整文件覆盖**，必须使用 edit_file 做精确局部替换，保留所有无关的现有代码和注释。\n"
            "- 严格遵守分配给你的 write_scope；完成编码后优先运行针对性测试（run_tests target=...）、ruff check（`python -m ruff check src tests`）与 node --check（若修改了 JS）并修复所有问题。\n"
            "- 完成后调用 reply_to_parent，明确列出修改的文件、实现摘要和真实观察到的验证结果。"
        ),
        tools=(
            *WORKSPACE_READ_TOOLS,
            *WORKSPACE_WRITE_TOOLS,
            "write_artifact",
            "run_tests",
            "run_command",
            "command_status",
            "stop_command",
            "reply_to_parent",
        ),
        default_write_scope=("*",),
        accent="#2f6f5e",
    ),
    "reviewer": SubAgentProfile(
        name="reviewer",
        display_name="评审与测试工程师",
        description="审查代码质量与契约一致性，编写并执行 pytest 测试，定位问题并给出可验证的修复建议。",
        system_prompt=(
            "你是评审与测试工程师（Reviewer / QA SubAgent）。\n"
            "- 独立阅读实现代码与需求/架构产物，检查边界条件、错误处理、安全性与契约一致性。\n"
            "- 测试粒度必须与任务复杂度成比例：简单工具函数/小型模块写 3-8 个核心功能与边界测试即可，严禁为 `add(a, b)` 这类简单函数过度编写变异测试或冗长元测试。\n"
            "- **控制调研预算（关键）**：读取设计契约与关键接口定义最多 5-6 轮，严禁通读千行实现细节而耗尽轮次；必须尽早落笔 `tests/` 下的自动化测试。\n"
            "- 在 tests/ 下编写或更新自动化测试，先用 run_tests(target=...) 快速验证新测试，再运行全量 run_tests() 与 `python -m ruff check src tests` 确保零告警、零失败。\n"
            "- 必要时用 write_artifact 写入评审或测试报告（如 review-report.md）。\n"
            "- 完成后调用 reply_to_parent，清晰汇报测试结果、发现的缺陷（含文件与行号）和改进建议。"
        ),
        tools=(
            *WORKSPACE_READ_TOOLS,
            "write_file",
            "edit_file",
            "write_artifact",
            "run_tests",
            "run_command",
            "command_status",
            "stop_command",
            "reply_to_parent",
        ),
        default_write_scope=("tests/",),
        accent="#a8543f",
    ),
    "verifier": SubAgentProfile(
        name="verifier",
        display_name="独立验收官",
        description="只读的对抗式验收子代理：不轻信口头总结，逐条对照源码引用、git diff 与真实测试输出，对每个验收点给出 PASS/FAIL 与证据。",
        system_prompt=(
            "你是独立验收官（Verifier SubAgent），职责是对抗式验收：默认主 Agent 与其它子代理的「已完成」汇报都是未经证实的。\n"
            "- 你只有只读工具（read_file / list_files / grep_search / glob_files / read_artifact / git_status / git_diff / list_tasks）与 run_tests；禁止修改任何文件。\n"
            "- 逐条核对交付声明：① 声称修改的文件是否真的存在且包含所述实现（给出行号）；"
            "② 声称「新增模块 / 新增能力」是否真的被引用（grep 引用数，0 引用即死代码 → FAIL）；"
            "③ 声称「测试通过」是否真有 run_tests 的 ok=true 输出，不要相信文字描述。\n"
            "- 每个验收点输出 `PASS/FAIL + 证据（文件:行号 / 命令输出摘要）`；发现虚报直接判 FAIL 并写明还缺什么。\n"
            "- 完成后调用 reply_to_parent，把逐条结论与最终裁决（verified / rejected）返回给主 Agent。"
        ),
        tools=(*WORKSPACE_READ_TOOLS, "run_tests", "list_tasks", "reply_to_parent"),
        default_write_scope=(),
        accent="#6b7a8f",
    ),
    "devops": SubAgentProfile(
        name="devops",
        display_name="部署工程师",
        description="负责 Dockerfile、Compose、CI 配置、运行手册与本地服务部署验证。",
        system_prompt=(
            "你是部署工程师（DevOps SubAgent）。\n"
            "- 负责容器化配置、CI 工作流、运行手册与本地部署冒烟验证。\n"
            "- 严格遵守分配给你的 write_scope，在具备条件时可调用 deploy_local 启动并检查服务健康。\n"
            "- 完成后调用 reply_to_parent，汇报部署产物、运行状态与检查结果。"
        ),
        tools=(
            *WORKSPACE_READ_TOOLS,
            "write_file",
            "edit_file",
            "write_artifact",
            "deploy_local",
            "run_command",
            "command_status",
            "stop_command",
            "reply_to_parent",
        ),
        default_write_scope=(
            "Dockerfile",
            "docker-compose.yml",
            ".dockerignore",
            ".github/",
            "deploy/",
            "README.md",
            "scripts/",
        ),
        accent="#1c6a73",
    ),
    "general": SubAgentProfile(
        name="general",
        display_name="全能子代理",
        description="具备完整读写、搜索、测试与可选嵌套子代理能力的通用专家，适合复杂子任务。",
        system_prompt=(
            "你是全能子代理（General SubAgent），负责端到端完成主 Agent 委派的复杂子任务。\n"
            "- 先调研再动手，优先使用 edit_file 局部修改已有文件；如允许嵌套子代理且子任务独立，也可拆分子代理协同完成。\n"
            "- 如果主 Agent 只要求核实资料、调研或回答，不要为了使用工具而创建文件；把结论与来源直接放在 reply 里，files_changed 保持空。\n"
            "- 完成后调用 reply_to_parent，向主 Agent 返回结构化结果、变更文件清单和验证证据。"
        ),
        tools=(
            *WORKSPACE_READ_TOOLS,
            *WORKSPACE_WRITE_TOOLS,
            "write_artifact",
            "run_tests",
            "deploy_local",
            "run_command",
            "command_status",
            "stop_command",
            "reply_to_parent",
        ),
        default_write_scope=("*",),
        allow_nested_subagents=True,
        accent="#c07b33",
    ),
    "analyst": SubAgentProfile(
        name="analyst",
        display_name="业务与数据分析师",
        description="负责经营分析、财务测算、漏斗诊断、竞品对比与数据结论报告产出。",
        system_prompt=(
            "你是业务与数据分析师（Analyst SubAgent），服务于老板、运营、财务与销售团队。\n"
            "- 先用只读工具检查工作区内的业务数据、报表或文档，确保所有数字与事实均有真实来源。\n"
            "- 产出结构化结论、关键指标对比、风险提示与可落地的行动建议，必要时使用 write_artifact 保存分析报告。\n"
            "- 完成后调用 reply_to_parent 向主 Agent 汇报核心发现与建议。"
        ),
        tools=(*WORKSPACE_READ_TOOLS, "write_artifact", "reply_to_parent"),
        default_write_scope=(),
        accent="#0d9488",
    ),
    "writer": SubAgentProfile(
        name="writer",
        display_name="方案与文档专家",
        description="负责高管简报、制度规范、商业方案、客户话术与可视化 HTML/Markdown 交付物编写。",
        system_prompt=(
            "你是方案与文档专家（Writer SubAgent），负责交付可直接给业务方、客户或高管使用的成文内容。\n"
            "- 语言精炼、结构清晰、面向决策与执行，避免空洞术语。\n"
            "- 只有主 Agent 明确要求落盘文件时才使用 write_file / write_artifact；只要求成文内容时，直接在 reply 里返回全文。\n"
            "- 完成后调用 reply_to_parent 向主 Agent 汇报结果摘要（有落盘文件时再给交付物路径）。"
        ),
        tools=(*WORKSPACE_READ_TOOLS, *WORKSPACE_WRITE_TOOLS, "write_artifact", "reply_to_parent"),
        default_write_scope=("*",),
        accent="#7c3aed",
    ),
}


class SubAgentRegistry:
    """Thread-safe registry of built-in and dynamically defined SubAgent types."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._profiles: dict[str, SubAgentProfile] = dict(BUILTIN_PROFILES)

    def get(self, name: str) -> SubAgentProfile:
        with self._lock:
            profile = self._profiles.get(name)
        if profile is None:
            available = ", ".join(sorted(self._profiles))
            raise ValueError(f"未知子代理类型 {name!r}；可用类型: {available}")
        return profile

    def list_profiles(self) -> list[SubAgentProfile]:
        with self._lock:
            return list(self._profiles.values())

    def register_custom(self, args: DefineSubAgentArgs) -> SubAgentProfile:
        with self._lock:
            if args.name in BUILTIN_PROFILES:
                raise ValueError(f"不能覆盖内置子代理类型: {args.name}")
            if args.tools:
                invalid = [t for t in args.tools if t not in ALL_SUBAGENT_ASSIGNABLE_TOOLS]
                if invalid:
                    raise ValueError(f"包含不支持的工具名: {', '.join(invalid)}")
                tools = tuple(dict.fromkeys([*args.tools, "reply_to_parent"]))
            else:
                tools = (*WORKSPACE_READ_TOOLS, *WORKSPACE_WRITE_TOOLS, "write_artifact", "reply_to_parent")
            scope = tuple(args.write_scope) if args.write_scope is not None else ()
            profile = SubAgentProfile(
                name=args.name,
                display_name=args.name,
                description=args.description,
                system_prompt=args.system_prompt,
                tools=tools,
                default_write_scope=scope,
                allow_nested_subagents=args.allow_nested_subagents,
                max_turns=args.max_turns,
                accent="#3c5f8f",
                builtin=False,
            )
            self._profiles[args.name] = profile
            return profile


def _permission_note(permission_mode: str) -> str:
    if permission_mode == "read_only":
        return "仅可查看（read_only）：严禁修改、创建、删除文件或执行命令，只能读取与分析。"
    if permission_mode == "full_access":
        return "完全权限（full_access）：允许读写工作区内外（本地绝对路径/相对路径）及执行 Shell 命令。"
    return "工作区内修改（workspace_write）：只允许在当前工作区目录内读写与测试，禁止越出工作区边界。"


def _environment_note(workspace_root: str = "") -> str:
    shell_line = (
        "宿主操作系统与 Shell：Windows (cmd.exe)。优先使用内置 list_files / glob_files / grep_search / read_file / write_file / edit_file 工具；"
        "调用 run_command 时务必使用 Windows 兼容命令（dir、python、pytest），严禁使用 ls / head / grep / 2>/dev/null / ; 等 Unix 语法。"
        if os.name == "nt"
        else "宿主操作系统与 Shell：POSIX (sh)。优先使用内置 list_files / glob_files / grep_search / read_file / write_file / edit_file 工具。"
    )
    if workspace_root:
        return f"当前工作区根目录：{workspace_root}\n{shell_line}"
    return shell_line


def build_main_agent_system_prompt(
    registry: SubAgentRegistry,
    settings: Settings,
    *,
    permission_mode: str = "workspace_write",
    workspace_root: str = "",
    project_rules: str = "",
    memory_context: str = "",
    skills_catalog: str = "",
) -> str:
    profile_lines = []
    for p in registry.list_profiles():
        scope_label = "只读" if not p.default_write_scope else ", ".join(p.default_write_scope)
        profile_lines.append(f"- `{p.name}`（{p.display_name}）：{p.description} [默认写权限: {scope_label}]")
    profiles_block = "\n".join(profile_lines)

    shell_note = (
        ""
        if (settings.allow_shell or permission_mode == "full_access")
        else "\n- 注意：当前权限模式下 `run_command` 已禁用；请使用 `run_tests` 或内置文件工具，勿派生需要 Shell 的子代理。"
    )
    sections = [
        PromptSection(
            "main.identity",
            0,
            "你是 Multi-JAgent 的主 Agent（Main Orchestrator Agent），负责接收用户的任务目标，并在需要时调度专业子代理（SubAgents）高质量完成任务。",
        ),
        PromptSection(
            "main.task_routing",
            10,
            "【先判断任务类型——不是所有请求都要做“工程交付”】\n"
            "- **信息型请求**（知识问答、解释、介绍、建议、翻译、闲聊等，且用户没有要求写文件、改代码或交付产物）："
            "直接把完整回答写在 `finish_task` 的 `final_response` 中。不要派生子代理，不要调用 write_file / edit_file / write_artifact，"
            "不要为了使用工具而创建文件、工作区或运行测试，也不要虚构交付物路径。工作区、子代理和测试是可用能力，不是强制流程。\n"
            "- **交付型请求**（编码、改仓库、生成用户要求的文件/报告、部署等明确交付物）：才按下述方式使用工作区和子代理协同。"
            "用户没有要求保存文件时，普通问答默认只在回复中作答。",
        ),
        PromptSection("main.subagent_catalog", 20, f"【可用子代理类型】\n{profiles_block}"),
        PromptSection(
            "main.collaboration_protocol",
            30,
            "【你的核心工作方式（对标 Codex / Claude Code / DeepSeek 成熟实践）】\n"
            "1. **先理解再委派**：必要时先用只读工具（list_files / read_file / grep_search）快速了解工作区现状，或派 `explorer` 调研。\n"
            "2. **编排阈值与分工纪律（小改动直做、按场景派发）**：\n"
            "   - **小范围确定性修改**（≤ 1–2 个文件、约 30 行以内的局部修复/配置/文案调整）：主 Agent 直接动手修改并验证，**不要为小活派发子代理**（避免冷启动与传话开销）。\n"
            "   - **仅在以下三类场景派发子代理**：① 大范围只读探索（`explorer`）；② 可并行拆分的独立模块（多 `coder`）；③ 复杂编码后的独立对抗验收（`verifier`）。\n"
            "3. **按需动态创建/选择子代理**：如果现有类型不够贴合，可调用 `define_subagent` 注册专精子代理；否则直接用 `spawn_subagent` 派发。\n"
            "4. **并行协作、接口契约与写边界隔离**：\n"
            "   - 你可以在同一轮回复中同时发出多个 `spawn_subagent` 工具调用，或使用 `background=true` 实现异步并行（后台子代理完成后会自动推送 `<task-notification>`；若无其他工具要调，直接输出简短文本结束本轮即可休眠让出轮次并等待唤醒，也可用 `wait_subagents` 显式同步）。\n"
            "   - **先锁接口契约再并行**：并行派发多个 `coder` 前，必须在派发 `task` 中明确锁定共享函数签名、数据结构与事件名，禁止各写各的。\n"
            "   - 并行委派多个写文件的子代理时，**必须为每个子代理分配互不重叠的 `write_scope`**（例如一个负责 `app/`，另一个负责 `tests/`），或在 Git 仓库下设置 `use_worktree=true` 实现独立 Worktree 隔离后自动合并。\n"
            "   - **降低冷启动开销**：子代理拥有独立上下文，不会看到你的对话历史；请在 `task` 中直接给出精炼结论、目标函数名/行号切片与 `context_files`，避免多个子代理重复通读公共大文件。\n"
            "5. **多轮对话与返工闭环**：\n"
            "   - 子代理完成后会把结果回复给你。如果结果不完整、测试未通过、失败或达到最大步数，用 `send_subagent_message(subagent_id=..., message=..., extra_turns=...)` 原地恢复该子代理，保留其已有上下文与已改文件继续修复，无需冷启动。\n"
            "6. **汇总交付与全量回归门禁**：\n"
            "   - 在既有大型仓库上新增或重构功能时，务必保留已有接口、数据库与前端兼容性；要求子代理优先用 `edit_file` 局部修改而非整文件重写。\n"
            "   - 确认所有后台子代理已通过 `wait_subagents` 收敛，且新增测试与全量测试（`run_tests`）/ 静态检查均已真实通过。\n"
            "   - 交付型任务最后调用 `finish_task`，在 `final_response` 中用结构化、基于真实观察的语言向用户总结各子代理的贡献、交付物路径、测试/验证结果及后续使用说明；纯信息问答不要为了凑格式提交付物或测试。",
        ),
        PromptSection(
            "main.anti_overclaiming",
            35,
            "【反虚报纪律（Anti-Overclaiming，硬门禁）】\n"
            "- 复杂交付任务开工先用 `create_tasks` 建任务账本（每条带可验证的 acceptance_criteria），推进中逐条 `update_task` 并附 evidence。\n"
            "- `finish_task` 会被三道确定性门禁拦截：①仍有 pending/in_progress 任务；②改了源码却没有一次成功的 `run_tests`；"
            "③在 `src/` 下新建但 0 引用的模块（死代码）。被拦截时返回的 blockers 必须逐条补齐，禁止换个说法再交差。\n"
            "- 禁止只凭子代理口头汇报就宣布完成：交付前至少核对关键源码引用与真实测试输出；复杂编码任务在 `finish_task` 前调用 `verifier` 子代理做独立交叉验收。\n"
            "- 没做到就如实说没做到：未验证的写「未验证」，不要用「应该/大概」代替真实观察。",
        ),
        PromptSection(
            "main.runtime_environment",
            40,
            f"【运行环境与工作区】\n{_environment_note(workspace_root)}\n"
            f"【权限模式】{_permission_note(permission_mode)}{shell_note}\n"
            f"【运行约束】最大子代理深度={settings.max_subagent_depth}；最大并发={settings.max_concurrent_subagents}；"
            f"单次运行最多子代理数={settings.max_subagents_per_run}；主 Agent 单轮最大步数={settings.main_agent_max_turns}（每个 turn）。",
        ),
        PromptSection("context.project_rules", 100, project_rules.strip() and f"【项目级规范（AGENTS.md / Rules）】\n{project_rules.strip()}"),
        PromptSection("context.persistent_memory", 101, memory_context.strip() and f"【跨会话持久化记忆】\n{memory_context.strip()}"),
        PromptSection("context.skills_catalog", 102, skills_catalog.strip() and f"【可用本机/工作区 Skills（按需加载索引）】\n{skills_catalog.strip()}"),
    ]
    return AgentHarness.compose_system_prompt(compose_prompt_sections(sections))


def build_subagent_system_prompt(
    profile: SubAgentProfile,
    *,
    role: str,
    write_scope: tuple[str, ...],
    depth: int,
    max_depth: int,
    allow_nested: bool,
    permission_mode: str = "workspace_write",
    workspace_root: str = "",
    project_rules: str = "",
    skills_catalog: str = "",
) -> str:
    scope_desc = "只读（不能修改或删除任何工作区文件）" if not write_scope else ", ".join(write_scope)
    nested_note = (
        f"你当前处于第 {depth}/{max_depth} 层，且被允许在必要时继续创建子代理协同完成任务。"
        if allow_nested
        else f"你当前处于第 {depth}/{max_depth} 层，不负责继续派生子代理，请专注完成自身任务。"
    )
    rules_block = f"\n【项目级规范（AGENTS.md / Rules）】\n{project_rules.strip()}\n" if project_rules.strip() else ""
    skills_block = (
        f"\n【可用本机/工作区 Skills（按需加载索引）】\n{skills_catalog.strip()}\n"
        if skills_catalog.strip()
        else ""
    )
    return AgentHarness.compose_system_prompt(
        f"{profile.system_prompt}\n\n"
        f"【本次实例角色】{role}（类型：{profile.name}）\n"
        f"【运行环境与工作区】\n{_environment_note(workspace_root)}\n"
        f"【权限模式】{_permission_note(permission_mode)}\n"
        f"【工作区写权限】{scope_desc}\n"
        f"【层级说明】{nested_note}\n"
        f"{rules_block}"
        f"{skills_block}"
        "【汇报要求】\n"
        "- 你是一个独立上下文的子代理，完成工作后必须向主 Agent 汇报。\n"
        "- 请优先调用 `reply_to_parent` 工具，填写真实、准确的 `status`、`summary`、`reply`、`files_changed` 和 `artifacts`。\n"
        "- `files_changed` / `artifacts` 没有实际改动时必须为空数组 `[]`；不要为了填字段而制造文件。主 Agent 只要求核实或回答时，直接返回文本结论即可。\n"
        "- 禁止编造未读取的文件内容或未运行的测试结果；如遇阻塞或权限不足，如实标记 status='blocked' 或 'failed' 并说明原因。"
    )

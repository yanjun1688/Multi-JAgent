"""Deterministic, independent quality gates for every stage.

An agent's own summary is never accepted as proof. Gates inspect persisted
artifacts, real files, the real JUnit report, and the real deployment record.
"""

from __future__ import annotations

import ast
import json
from typing import Any

from .models import GateCheck, GateResult
from .pipeline import stage_spec
from .storage import ArtifactStore, Workspace

REQUIRED_COLOR_KEYS = (
    "brand",
    "canvas",
    "surface",
    "ink",
    "muted",
    "accent",
    "success",
    "warning",
    "danger",
    "border",
)


class _Gate:
    def __init__(self, stage_id: str, run_id: str, artifacts: ArtifactStore, workspace: Workspace) -> None:
        self.stage_id = stage_id
        self.run_id = run_id
        self.spec = stage_spec(stage_id)
        self.artifacts = artifacts
        self.workspace = workspace
        self.checks: list[GateCheck] = []

    def check(self, name: str, label: str, passed: bool, detail: str = "") -> bool:
        self.checks.append(GateCheck(name=name, label=label, passed=bool(passed), detail=detail))
        return bool(passed)

    def artifact_text(self, name: str, stage_id: str | None = None) -> str | None:
        return self.artifacts.read_latest(self.run_id, stage_id or self.stage_id, name)

    def require_artifacts(self, names: tuple[str, ...], *, label: str = "文档产物齐全") -> list[str | None]:
        texts = [self.artifact_text(name) for name in names]
        present = all(text is not None and bool(text.strip()) for text in texts)
        missing = [name for name, text in zip(names, texts, strict=True) if text is None or not text.strip()]
        self.check(
            "artifacts_present",
            label,
            present,
            "、".join(names) if present else "缺失或为空：" + "、".join(missing),
        )
        return texts

    def require_files(self, paths: tuple[str, ...], *, label: str = "工作区文件齐全") -> list[str | None]:
        texts = []
        missing: list[str] = []
        for path in paths:
            try:
                text = self.workspace.read_strict(path)
            except Exception:  # noqa: BLE001 - missing/bad path is a gate finding, not a crash
                text = None
            texts.append(text)
            if text is None or not text.strip():
                missing.append(path)
        self.check(
            "files_present",
            label,
            not missing,
            "、".join(paths) if not missing else "缺失或为空：" + "、".join(missing),
        )
        return texts

    def parse_json(self, name: str, text: str | None, *, label: str) -> dict[str, Any] | None:
        if text is None or not text.strip():
            self.check(f"{name}_json", label, False, "产物缺失或为空")
            return None
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            self.check(f"{name}_json", label, False, f"不是合法 JSON：{exc}")
            return None
        if not isinstance(data, dict):
            self.check(f"{name}_json", label, False, "JSON 顶层必须是对象")
            return None
        self.check(f"{name}_json", label, True, f"合法 JSON · {len(text)} 字符")
        return data

    def artifact_json(self, name: str, *, label: str) -> dict[str, Any] | None:
        filename = name if name.endswith(".json") else f"{name}.json"
        check_name = filename[:-5].replace("-", "_")
        return self.parse_json(check_name, self.artifact_text(filename), label=label)

    def result(self) -> GateResult:
        return GateResult(passed=all(check.passed for check in self.checks), checks=self.checks)


# --------------------------------------------------------------------------- gates
def _gate_requirements(g: _Gate) -> None:
    _, requirements_text = g.require_artifacts(("requirements.md", "requirements.json"))
    md = g.artifact_text("requirements.md") or ""
    g.check("requirements_md_substance", "需求规格说明书完整", len(md.strip()) >= 300, f"{len(md.strip())} 字符")
    data = g.parse_json("requirements", requirements_text, label="需求 JSON 契约合法")

    personas = data.get("personas") if data else None
    g.check(
        "personas",
        "用户画像 ≥ 2",
        isinstance(personas, list) and len(personas) >= 2,
        f"{len(personas) if isinstance(personas, list) else 0} 个画像",
    )

    requirements = data.get("requirements") if data else None
    valid_reqs = isinstance(requirements, list) and len(requirements) >= 3
    detail = "缺少 requirements 数组或少于 3 条"
    ac_ids: list[str] = []
    req_ids: list[str] = []
    if valid_reqs and isinstance(requirements, list):
        problems: list[str] = []
        for index, requirement in enumerate(requirements):
            if not isinstance(requirement, dict):
                problems.append(f"第 {index + 1} 条不是对象")
                continue
            req_id = requirement.get("id")
            if not isinstance(req_id, str) or not req_id:
                problems.append(f"第 {index + 1} 条缺少 id")
            else:
                req_ids.append(req_id)
            if not requirement.get("title") or not requirement.get("description"):
                problems.append(f"{req_id or index + 1} 缺少 title/description")
            if requirement.get("priority") not in {"P0", "P1", "P2"}:
                problems.append(f"{req_id or index + 1} priority 必须是 P0/P1/P2")
            criteria = requirement.get("acceptance_criteria")
            if not isinstance(criteria, list) or not criteria:
                problems.append(f"{req_id or index + 1} 至少需要 1 条验收标准")
                continue
            for criterion in criteria:
                if not isinstance(criterion, dict):
                    problems.append(f"{req_id or index + 1} 的验收标准不是对象")
                    continue
                if not all(str(criterion.get(key) or "").strip() for key in ("given", "when", "then")):
                    problems.append(f"{req_id or index + 1} 的验收标准缺少 given/when/then")
                ac_id = criterion.get("id")
                if isinstance(ac_id, str) and ac_id:
                    ac_ids.append(ac_id)
                else:
                    problems.append(f"{req_id or index + 1} 的验收标准缺少 id")
        if len(set(req_ids)) != len(req_ids):
            problems.append("需求 id 存在重复")
        if len(set(ac_ids)) != len(ac_ids):
            problems.append("验收标准 id 存在重复")
        valid_reqs = len(requirements) >= 3 and not problems
        detail = (
            f"{len(requirements)} 条需求 · {len(ac_ids)} 条验收标准"
            if valid_reqs
            else "；".join(problems[:4]) or "需求结构不合法"
        )
    g.check("requirements_structure", "需求与验收标准可验证", bool(valid_reqs), detail)

    nfr = data.get("non_functional") if data else None
    g.check(
        "non_functional",
        "非功能需求已登记",
        isinstance(nfr, list) and len(nfr) >= 2,
        f"{len(nfr) if isinstance(nfr, list) else 0} 条非功能需求",
    )
    scope_ok = bool(data) and isinstance(data.get("out_of_scope"), list) and isinstance(data.get("risks"), list)
    g.check("scope_and_risks", "范围边界与风险已登记", scope_ok, "out_of_scope / risks 字段存在" if scope_ok else "缺少范围或风险数组")


def _gate_product(g: _Gate) -> None:
    g.require_artifacts(("product.md", "backlog.json", "contracts.md"))
    product_md = g.artifact_text("product.md") or ""
    contracts = g.artifact_text("contracts.md") or ""
    g.check("product_md_substance", "产品方案有实质内容", len(product_md.strip()) >= 500, f"{len(product_md.strip())} 字符")
    g.check(
        "contracts_substance",
        "功能与接口契约可执行",
        len(contracts.strip()) >= 600 and "/api/" in contracts,
        f"{len(contracts.strip())} 字符" + ("" if "/api/" in contracts else " · 未发现 API 路径"),
    )
    data = g.artifact_json("backlog", label="backlog.json 合法")
    if not data:
        g.check("backlog_stories", "用户故事与追踪关系完整", False, "backlog.json 无法解析")
        g.check("requirement_coverage", "全部需求被用户故事覆盖", False, "缺少 backlog")
        return

    req_data: dict[str, Any] | None = None
    req_text = g.artifact_text("requirements.json", "requirements")
    if req_text:
        try:
            parsed = json.loads(req_text)
            if isinstance(parsed, dict):
                req_data = parsed
        except ValueError:
            req_data = None
    req_ids: set[str] = set()
    p0_req_ids: set[str] = set()
    ac_ids: set[str] = set()
    for requirement in (req_data or {}).get("requirements", []) or []:
        if isinstance(requirement, dict) and isinstance(requirement.get("id"), str):
            req_ids.add(requirement["id"])
            if requirement.get("priority") == "P0":
                p0_req_ids.add(requirement["id"])
            for criterion in requirement.get("acceptance_criteria", []) or []:
                if isinstance(criterion, dict) and isinstance(criterion.get("id"), str):
                    ac_ids.add(criterion["id"])

    epics = data.get("epics")
    problems: list[str] = []
    story_ids: list[str] = []
    covered: set[str] = set()
    p0_covered: set[str] = set()
    p0_story_ids: list[str] = []
    story_count = 0
    if not isinstance(epics, list) or not epics:
        problems.append("epics 必须是非空数组")
    else:
        for epic in epics:
            if not isinstance(epic, dict):
                problems.append("epic 不是对象")
                continue
            stories = epic.get("stories")
            if not isinstance(stories, list) or not stories:
                problems.append(f"{epic.get('id', '某个 epic')} 没有 stories")
                continue
            for story in stories:
                if not isinstance(story, dict):
                    problems.append(f"{epic.get('id', '某个 epic')} 的 story 不是对象")
                    continue
                story_count += 1
                story_id = story.get("id")
                if not isinstance(story_id, str) or not story_id:
                    problems.append("存在缺少 id 的 story")
                else:
                    story_ids.append(story_id)
                if not all(str(story.get(key) or "").strip() for key in ("title", "as_a", "i_want", "so_that")):
                    problems.append(f"{story_id or '未知 story'} 的用户故事句式不完整")
                priority = story.get("priority")
                if priority not in {"P0", "P1", "P2"}:
                    problems.append(f"{story_id or '未知 story'} priority 必须是 P0/P1/P2")
                estimate = story.get("estimate")
                if not isinstance(estimate, int) or isinstance(estimate, bool) or estimate <= 0:
                    problems.append(f"{story_id or '未知 story'} estimate 必须是正整数")
                refs = story.get("requirements")
                accepts = story.get("acceptance")
                if not isinstance(refs, list) or not refs:
                    problems.append(f"{story_id or '未知 story'} 未关联需求")
                    refs = []
                if not isinstance(accepts, list) or not accepts:
                    problems.append(f"{story_id or '未知 story'} 未关联验收标准")
                    accepts = []
                unknown_refs = [ref for ref in refs if req_ids and ref not in req_ids]
                unknown_accepts = [ref for ref in accepts if ac_ids and ref not in ac_ids]
                if unknown_refs:
                    problems.append(f"{story_id} 引用了不存在的需求 {unknown_refs[:3]}")
                if unknown_accepts:
                    problems.append(f"{story_id} 引用了不存在的验收标准 {unknown_accepts[:3]}")
                covered.update(refs)
                if priority == "P0" and isinstance(story_id, str):
                    p0_story_ids.append(story_id)
                    p0_covered.update(refs)
    if len(set(story_ids)) != len(story_ids):
        problems.append("story id 存在重复")
    if story_count < 3:
        problems.append(f"至少需要 3 个用户故事，当前 {story_count}")
    g.check(
        "backlog_stories",
        "用户故事结构完整（≥3）",
        not problems,
        f"{len(epics) if isinstance(epics, list) else 0} 个 Epic · {story_count} 个故事 · 共 {sum(1 for _ in story_ids)} 个编号"
        if not problems
        else "；".join(problems[:4]),
    )

    coverage_problems: list[str] = []
    if req_ids:
        missing = sorted(req_ids - covered)
        if missing:
            coverage_problems.append("未覆盖需求：" + "、".join(missing))
        missing_p0 = sorted(p0_req_ids - p0_covered)
        if missing_p0:
            coverage_problems.append("未被 P0 故事承载的 P0 需求：" + "、".join(missing_p0))
    else:
        coverage_problems.append("缺少可核对的上游 requirements.json")
    if not p0_story_ids and req_ids:
        coverage_problems.append("没有标记为 P0 的用户故事")
    g.check(
        "requirement_coverage",
        "全部需求（含 P0）被故事覆盖",
        not coverage_problems,
        f"{len(covered & req_ids)}/{len(req_ids)} 条需求已覆盖，其中 P0 {len(p0_covered & p0_req_ids)}/{len(p0_req_ids)}"
        if not coverage_problems
        else "；".join(coverage_problems[:3]),
    )


def _gate_ui(g: _Gate) -> None:
    g.require_artifacts(("design-system.json", "ui-spec.md", "wireframe.html"))
    spec = g.artifact_text("ui-spec.md") or ""
    wireframe = g.artifact_text("wireframe.html") or ""
    g.check("ui_spec_substance", "UI 规范足够指导实现", len(spec.strip()) >= 800, f"{len(spec.strip())} 字符")
    g.check(
        "wireframe_document",
        "线框图是自包含 HTML",
        "<html" in wireframe.lower() and "</html>" in wireframe.lower() and len(wireframe.strip()) >= 300,
        f"{len(wireframe.strip())} 字符",
    )
    design = g.artifact_json("design-system", label="设计令牌 JSON 合法")
    if not design:
        g.check("design_colors", "色彩令牌齐全", False, "design-system.json 无法解析")
        g.check("design_screens", "界面与状态清单完整", False, "design-system.json 无法解析")
        return
    colors = design.get("colors")
    missing_colors = [key for key in REQUIRED_COLOR_KEYS if not isinstance(colors, dict) or not colors.get(key)]
    g.check(
        "design_colors",
        "色彩令牌齐全",
        not missing_colors,
        "颜色令牌 " + "、".join(REQUIRED_COLOR_KEYS) if not missing_colors else "缺少：" + "、".join(missing_colors),
    )
    screens = design.get("screens")
    screens_ok = (
        isinstance(screens, list)
        and len(screens) >= 2
        and all(isinstance(screen, dict) and screen.get("id") and screen.get("name") for screen in screens)
    )
    g.check(
        "design_screens",
        "界面与状态清单完整",
        screens_ok and bool(design.get("accessibility")),
        f"{len(screens) if isinstance(screens, list) else 0} 个界面/浮层 · 可访问性规范 {'已提供' if design.get('accessibility') else '缺失'}",
    )


def _gate_frontend(g: _Gate) -> None:
    index_text, css_text, js_text = g.require_files(
        ("app/static/index.html", "app/static/styles.css", "app/static/app.js")
    )
    index = index_text or ""
    css = css_text or ""
    js = js_text or ""
    g.check("index_substance", "index.html 含应用外壳", len(index.strip()) >= 200 and "id=\"app\"" in index, f"{len(index.strip())} 字符")
    g.check(
        "asset_links",
        "首页引用本地样式与脚本",
        "/static/styles.css" in index and "/static/app.js" in index,
        "styles.css 与 app.js 均已引用" if "/static/styles.css" in index and "/static/app.js" in index else "缺少本地静态资源引用",
    )
    g.check("js_substance", "app.js 含真实交互逻辑", len(js.strip()) >= 1500 and "fetch(" in js, f"{len(js.strip())} 字符")
    g.check(
        "css_substance",
        "styles.css 含响应式与焦点样式",
        len(css.strip()) >= 800 and "@media" in css and ":focus-visible" in css,
        f"{len(css.strip())} 字符",
    )


def _gate_backend(g: _Gate) -> None:
    init_text, main_text, requirements_text = g.require_files(("app/__init__.py", "app/main.py", "requirements.txt"))
    main = main_text or ""
    syntax_ok = True
    syntax_detail = "app/main.py、app/__init__.py 语法合法"
    for name, text in (("app/__init__.py", init_text), ("app/main.py", main_text)):
        if text is None:
            continue
        try:
            ast.parse(text, filename=name)
        except SyntaxError as exc:
            syntax_ok = False
            syntax_detail = f"{name} 语法错误：第 {exc.lineno} 行 {exc.msg}"
            break
    g.check("python_syntax", "Python 源码语法合法", syntax_ok, syntax_detail)
    # Accept both direct decorators and the common APIRouter(prefix="/api") +
    # @router.get("/health") composition. The QA stage verifies the live route
    # through HTTP; this gate is a fast structural pre-check, not a rigid string
    # equality test against one preferred FastAPI style.
    health_route_present = (
        "/api/health" in main
        or (
            "health" in main
            and "/api" in main
            and ("APIRouter" in main or "prefix" in main)
        )
    )
    missing_parts: list[str] = []
    if len(main.strip()) < 400:
        missing_parts.append("main.py 内容过短")
    if "create_app" not in main:
        missing_parts.append("缺少 create_app")
    if "FastAPI" not in main:
        missing_parts.append("缺少 FastAPI")
    if not health_route_present:
        missing_parts.append("缺少 /api/health（直接路径或 APIRouter /api + /health）")
    if "DESKFLOW_DB" not in main and "DESKFLOW_DB" not in (requirements_text or ""):
        missing_parts.append("缺少 DESKFLOW_DB")
    entry_ok = not missing_parts
    g.check(
        "asgi_contract",
        "FastAPI 入口与健康检查契约",
        entry_ok,
        "发现 create_app、FastAPI、/api/health 与 DESKFLOW_DB"
        if entry_ok
        else "app/main.py 未满足契约：" + "；".join(missing_parts),
    )
    reqs = requirements_text or ""
    deps_ok = "fastapi" in reqs.lower() and "uvicorn" in reqs.lower()
    g.check("dependencies", "依赖清单可用", deps_ok, "requirements.txt 含 fastapi、uvicorn" if deps_ok else "requirements.txt 缺少 fastapi 或 uvicorn")


def _gate_qa(g: _Gate) -> None:
    plan_text, api_text, ui_text = g.require_artifacts(("test-plan.md",))[0], None, None
    plan = plan_text or ""
    g.check("test_plan_substance", "测试计划有实质内容", len(plan.strip()) >= 300, f"{len(plan.strip())} 字符")
    api_text = g.workspace.read_strict("tests/test_api.py") if g.workspace.exists("tests/test_api.py") else None
    ui_text = g.workspace.read_strict("tests/test_ui.py") if g.workspace.exists("tests/test_ui.py") else None
    tests_present = bool(api_text and ui_text and api_text.strip() and ui_text.strip())
    g.check(
        "tests_present",
        "API 与 UI 测试文件齐全",
        tests_present,
        "tests/test_api.py、tests/test_ui.py 均已写入" if tests_present else "缺少 tests/test_api.py 或 tests/test_ui.py",
    )
    report_text = g.artifact_text("test-results.json")
    report: dict[str, Any] | None = None
    report_error = ""
    if report_text:
        try:
            parsed = json.loads(report_text)
            if isinstance(parsed, dict):
                report = parsed
            else:
                report_error = "test-results.json 顶层不是对象"
        except ValueError as exc:
            report_error = f"test-results.json 不是合法 JSON：{exc}"
    else:
        report_error = "没有找到 run_tests 生成的 test-results.json"
    g.check("test_report_valid", "真实测试报告存在且合法", report is not None, f"报告版本 v{report.get('version')} · 退出码 {report.get('exit_code')}" if report else report_error)
    if report:
        total = int(report.get("total") or 0)
        passed = int(report.get("passed") or 0)
        failed = int(report.get("failed") or 0)
        errors = int(report.get("errors") or 0)
        skipped = int(report.get("skipped") or 0)
        g.check(
            "tests_passed",
            "自动化测试全部通过",
            bool(report.get("ok")) and total > 0 and passed > 0 and failed == 0 and errors == 0 and passed + skipped == total,
            f"通过 {passed} / 总计 {total} · 失败 {failed} · 错误 {errors} · 跳过 {skipped} · 耗时 {report.get('duration_seconds')}s",
        )
    else:
        g.check("tests_passed", "自动化测试全部通过", False, "缺少可信的测试结果")


def _gate_devops(g: _Gate) -> None:
    files = g.require_files(
        (
            "Dockerfile",
            "docker-compose.yml",
            ".dockerignore",
            ".github/workflows/ci.yml",
            "deploy/runbook.md",
        )
    )
    dockerfile, compose, dockerignore, ci, runbook = [(text or "") for text in files]
    g.check("dockerfile_contract", "Dockerfile 可构建运行", "FROM " in dockerfile and "uvicorn" in dockerfile and "HEALTHCHECK" in dockerfile, f"{len(dockerfile.strip())} 字符")
    g.check("compose_contract", "Compose 定义服务与卷", "services:" in compose and "volumes:" in compose and "DESKFLOW_DB" in compose, f"{len(compose.strip())} 字符")
    g.check("ci_contract", "CI 执行测试与镜像构建", "pytest" in ci and ("docker build" in ci or "docker/build-push-action" in ci), f"{len(ci.strip())} 字符")
    g.check(
        "ops_docs_contract",
        "运行手册与忽略文件完整",
        len(runbook.strip()) >= 500 and bool(dockerignore.strip()),
        f"runbook {len(runbook.strip())} 字符 · .dockerignore {len(dockerignore.strip())} 字符",
    )
    deployment = g.artifact_json("deployment", label="部署记录 JSON 合法")
    if not deployment:
        g.check("deployment_healthy", "本地部署健康且冒烟通过", False, "缺少 deployment.json")
        return
    checks = deployment.get("checks")
    required_checks = (
        [item for item in checks if isinstance(item, dict) and not item.get("optional")]
        if isinstance(checks, list)
        else []
    )
    checks_ok = (
        isinstance(checks, list)
        and len(required_checks) >= 2
        and all(item.get("passed") for item in required_checks)
    )
    healthy = deployment.get("status") == "healthy" and bool(deployment.get("url")) and checks_ok
    g.check(
        "deployment_healthy",
        "本地部署健康且冒烟通过",
        healthy,
        f"{deployment.get('url')} · {len(checks) if isinstance(checks, list) else 0} 项检查 · status={deployment.get('status')}"
        if healthy
        else f"status={deployment.get('status')} · error={deployment.get('error') or '冒烟检查未通过'}",
    )


_GATES = {
    "requirements": _gate_requirements,
    "product": _gate_product,
    "ui_design": _gate_ui,
    "frontend": _gate_frontend,
    "backend": _gate_backend,
    "qa": _gate_qa,
    "devops": _gate_devops,
}


def evaluate_gate(stage_id: str, *, run_id: str, artifacts: ArtifactStore, workspace: Workspace | str) -> GateResult:
    """Evaluate one stage against persisted evidence. Never raises for bad deliverables."""
    if stage_id not in _GATES:
        raise ValueError(f"未知阶段: {stage_id}")
    ws = workspace if isinstance(workspace, Workspace) else Workspace(workspace)
    gate = _Gate(stage_id, run_id, artifacts, ws)
    try:
        _GATES[stage_id](gate)
    except Exception as exc:  # noqa: BLE001 - a broken deliverable must fail the gate with evidence
        gate.check("gate_evaluation", "门禁检查可完成", False, f"{type(exc).__name__}: {exc}")
    return gate.result()

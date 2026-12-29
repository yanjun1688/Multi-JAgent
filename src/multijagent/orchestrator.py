"""State-machine orchestrator: sequence, independent gates, bounded rework."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .agents import AgentContext, DeliveryAgent, build_agent
from .config import Settings
from .db import Database
from .errors import RunCancelled, TokenBudgetExceeded
from .gates import evaluate_gate
from .models import AgentResult, GateResult
from .pipeline import STAGE_INDEX, STAGES, STAGES_BY_ID, StageSpec
from .providers import LLMProvider, create_provider
from .storage import ArtifactStore, Workspace
from .tools import DeploymentManager, TestRunner, ToolBox

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[], LLMProvider]
AgentFactory = Callable[[str], DeliveryAgent]
GateEvaluator = Callable[..., GateResult]

_QA_OWN_FAILURES = {"test_plan_substance", "tests_present", "test_report_valid"}
_FRONTEND_TOKENS = ("test_ui", "frontend", "static", "styles.css", "app.js", "accessib", "wireframe", "theme")
_BACKEND_TOKENS = ("test_api", "backend", "acceptance", "stats", "sla", "persist", "restart", "health", "openapi")


class OrchestratorError(RuntimeError):
    """Raised for an invalid orchestration request."""


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        artifacts: ArtifactStore,
        *,
        test_runner: TestRunner | None = None,
        deployment_manager: DeploymentManager | None = None,
        event_sink: EventSink | None = None,
        provider_factory: ProviderFactory | None = None,
        agent_factory: AgentFactory | None = None,
        gate_evaluator: GateEvaluator | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.artifacts = artifacts
        self.test_runner = test_runner or TestRunner(artifacts, settings.runs_dir)
        self.deployment_manager = deployment_manager or DeploymentManager(settings, artifacts)
        self.event_sink = event_sink
        self.provider_factory = provider_factory or (lambda: create_provider(settings))
        self.agent_factory = agent_factory or build_agent
        self.gate_evaluator = gate_evaluator or evaluate_gate

    # ---------------------------------------------------------------- public
    def run(self, run_id: str, *, resume: bool = False, resume_note: str = "") -> dict[str, Any]:
        run = self.db.get_run(run_id)
        if run is None:
            raise OrchestratorError(f"运行不存在: {run_id}")
        if run["status"] == "completed":
            return run

        stages = run["stages"]
        if resume:
            start = next((index for index, item in enumerate(stages) if item["status"] != "completed"), len(STAGES))
            if start >= len(STAGES):
                self.db.finish_run(run_id, "completed")
                self._emit(run_id, "run_completed", "所有阶段均已完成，已补记运行完成状态。")
                return self.db.get_run(run_id) or run
            self.db.mark_run_running(run_id)
            self._emit(
                run_id,
                "run_resumed",
                f"从「{STAGES[start].name}」阶段恢复运行。",
                data={"start_stage": STAGES[start].id},
            )
        else:
            start = 0
            self.db.mark_run_running(run_id)
            self._emit(
                run_id,
                "run_started",
                f"开始交付：{run['title']}（{run['provider']} · {run['model']}）",
                data={"provider": run["provider"], "model": run["model"]},
            )

        current_index = start
        rework_budget = max(0, int(self.settings.max_rework_cycles))
        rework_cycle = 0
        feedback_by_stage: dict[str, list[str]] = {}
        if resume and resume_note.strip() and start < len(STAGES):
            note = resume_note.strip()[:4000]
            target_stage = STAGES[start]
            resumed_ids = [spec.id for spec in STAGES[start:]]
            for spec in STAGES[start:]:
                feedback_by_stage.setdefault(spec.id, []).append(
                    "【操作者恢复说明（从本次恢复起点到后续阶段均应遵守）】\n" + note
                )
            self._emit(
                run_id,
                "run_resume_note",
                f"操作者为从「{target_stage.name}」起的 {len(resumed_ids)} 个阶段提供了恢复说明。",
                stage_id=target_stage.id,
                agent=f"{target_stage.id}-agent",
                data={"preview": note[:300], "applies_to": resumed_ids},
            )

        while current_index < len(STAGES):
            if self.db.is_cancel_requested(run_id):
                return self._finish_cancelled(run_id, "用户已取消运行")
            stage = STAGES[current_index]
            snapshot = self.db.get_run(run_id)
            if snapshot is None:
                raise OrchestratorError(f"运行在编排过程中消失: {run_id}")
            existing = next(item for item in snapshot["stages"] if item["stage_id"] == stage.id)
            if existing["status"] == "completed":
                current_index += 1
                continue

            feedback = "\n\n".join(feedback_by_stage.pop(stage.id, []))
            attempt = self.db.start_stage(run_id, stage.id)
            agent_slug = f"{stage.id}-agent"
            self._emit(
                run_id,
                "stage_started",
                f"阶段 {stage.order}/7 · {stage.name} 开始（第 {attempt} 次尝试）",
                stage_id=stage.id,
                agent=agent_slug,
                data={"attempt": attempt, "feedback_injected": bool(feedback)},
            )

            fresh = self.db.get_run(run_id) or snapshot
            manifest = self._artifact_manifest(fresh, stage)
            workspace = Workspace(Path(self.settings.runs_dir) / run_id / "workspace")
            toolbox = ToolBox(
                settings=self.settings,
                db=self.db,
                artifacts=self.artifacts,
                workspace=workspace,
                test_runner=self.test_runner,
                deployment_manager=self.deployment_manager,
                run_id=run_id,
                stage_id=stage.id,
                version=attempt,
                emit=self._tool_emitter(run_id, stage),
            )
            context = AgentContext(
                run_id=run_id,
                run=fresh,
                stage=stage,
                attempt=attempt,
                feedback=feedback,
                artifact_manifest=manifest,
                is_cancelled=lambda: self.db.is_cancel_requested(run_id),
            )

            try:
                result = self._run_agent(stage, context, toolbox)
            except RunCancelled:
                return self._finish_cancelled(run_id, "用户已取消运行")
            except TokenBudgetExceeded as exc:
                return self._finish_budget_exceeded(run_id, stage.id, str(exc), attempt)
            if self.db.is_cancel_requested(run_id):
                return self._finish_cancelled(run_id, "用户已取消运行")
            gate_result: GateResult | None = None
            if result.status == "completed":
                gate_result = self.gate_evaluator(
                    stage.id,
                    run_id=run_id,
                    artifacts=self.artifacts,
                    workspace=workspace,
                )
                checks = [check.model_dump() for check in gate_result.checks]
                gate_passed = gate_result.passed
            else:
                checks = [
                    {
                        "name": "agent_completed",
                        "label": "代理完成阶段交接",
                        "passed": False,
                        "detail": (result.summary or "代理标记阶段未完成")[:800],
                    }
                ]
                gate_passed = False

            if result.status == "completed" and gate_passed:
                self.db.complete_stage(run_id, stage.id, result.summary, result.handoff, checks)
                self._emit(
                    run_id,
                    "stage_completed",
                    f"阶段「{stage.name}」通过门禁：{len(checks)} 项检查全部通过。",
                    stage_id=stage.id,
                    agent=agent_slug,
                    data={"attempt": attempt, "checks": checks},
                )
                current_index += 1
                continue

            failure_summary = result.summary or "阶段未通过独立门禁。"
            self.db.fail_stage(run_id, stage.id, failure_summary, checks)
            failed_checks = [check for check in checks if not check.get("passed")]
            failed_labels = "、".join(str(check.get("label") or check.get("name")) for check in failed_checks) or "阶段未完成"
            self._emit(
                run_id,
                "stage_failed",
                f"阶段「{stage.name}」未通过：{failed_labels}。",
                stage_id=stage.id,
                agent=agent_slug,
                data={"attempt": attempt, "failed_checks": failed_checks, "agent_status": result.status},
            )
            if self.db.is_cancel_requested(run_id):
                return self._finish_cancelled(run_id, "用户已取消运行")

            targets = self._choose_rework_targets(stage, result, failed_checks, run_id)
            if targets and rework_budget > 0:
                rework_budget -= 1
                rework_cycle += 1
                feedback_text = self._build_feedback(stage, result, failed_checks, run_id)
                for target in targets:
                    feedback_by_stage.setdefault(target, []).append(feedback_text)
                start_index = min(STAGE_INDEX[target] for target in targets)
                self.db.reset_stages_from(run_id, start_index)
                target_names = "、".join(STAGES_BY_ID[target].name for target in targets)
                self._emit(
                    run_id,
                    "rework_requested",
                    f"退回返工 → {target_names}（第 {rework_cycle} 次返工，剩余预算 {rework_budget}）。",
                    stage_id=targets[0],
                    agent=f"{targets[0]}-agent",
                    data={
                        "from_stage": stage.id,
                        "targets": targets,
                        "cycle": rework_cycle,
                        "budget_left": rework_budget,
                        "feedback": feedback_text[:2000],
                    },
                )
                current_index = start_index
                continue

            if targets and rework_budget <= 0:
                error_message = (
                    f"返工预算已耗尽（{self.settings.max_rework_cycles} 次），阶段「{stage.name}」仍未通过：{failure_summary}"
                )
            else:
                error_message = f"阶段「{stage.name}」失败且没有可路由的返工目标：{failure_summary}"
            self.db.finish_run(run_id, "failed", error=error_message[:2000])
            self._emit(
                run_id,
                "run_failed",
                f"运行失败：{error_message}",
                stage_id=stage.id,
                agent=agent_slug,
                data={"error": error_message, "remaining_targets": targets, "failed_checks": failed_checks},
            )
            return self.db.get_run(run_id) or fresh

        final = self.db.get_run(run_id) or snapshot
        self.db.finish_run(run_id, "completed")
        self._emit(
            run_id,
            "run_completed",
            "交付流水线完成：7 个阶段全部通过独立门禁并已部署到本地。",
            data={
                "artifacts": len(final.get("artifacts", [])),
                "events": final.get("event_count", 0),
                "rework_cycles": rework_cycle,
            },
        )
        return self.db.get_run(run_id) or final

    # ------------------------------------------------------------- execution
    def _run_agent(self, stage: StageSpec, context: AgentContext, toolbox: ToolBox) -> AgentResult:
        provider: LLMProvider | None = None
        try:
            provider = self.provider_factory()
            agent = self.agent_factory(stage.id)
            return agent.run(context, toolbox, provider)
        except (RunCancelled, TokenBudgetExceeded):
            raise
        except Exception as exc:  # noqa: BLE001 - a provider failure becomes a blocked, auditable stage
            message = f"{type(exc).__name__}: {exc}"
            return AgentResult(
                status="blocked",
                summary=f"执行异常：{message}"[:2000],
                handoff="阶段执行中断，未产生新的完成声明。",
            )
        finally:
            if provider is not None:
                try:
                    provider.close()
                except Exception:  # noqa: BLE001 - cleanup must not mask the stage result
                    pass

    def _finish_cancelled(self, run_id: str, reason: str) -> dict[str, Any]:
        """Cooperative cancellation: stop any spawned instance and persist honestly."""
        try:
            self.deployment_manager.stop(run_id)
        except Exception:  # noqa: BLE001 - cancel must succeed even when no deployment exists
            pass
        self.db.cancel_active_stage(run_id, reason)
        self.db.finish_run(run_id, "cancelled", error=reason[:2000])
        self._emit(run_id, "run_cancelled", f"运行已取消：{reason}", data={"reason": reason})
        return self.db.get_run(run_id) or {}

    def _finish_budget_exceeded(self, run_id: str, stage_id: str, reason: str, attempt: int) -> dict[str, Any]:
        """Token budgets are a hard stop: fail honestly, never trigger rework loops."""
        try:
            self.deployment_manager.stop(run_id)
        except Exception:  # noqa: BLE001
            pass
        checks = [
            {
                "name": "token_budget",
                "label": "运行 Token 预算未超限",
                "passed": False,
                "detail": reason[:1000],
            }
        ]
        self.db.fail_stage(run_id, stage_id, reason[:2000], checks)
        self.db.finish_run(run_id, "failed", error=reason[:2000])
        self._emit(
            run_id,
            "run_failed",
            f"运行失败：{reason}",
            stage_id=stage_id,
            agent=f"{stage_id}-agent",
            data={"reason": "token_budget", "attempt": attempt, "failed_checks": checks},
        )
        return self.db.get_run(run_id) or {}

    def _tool_emitter(self, run_id: str, stage: StageSpec) -> Callable[[str, str, dict[str, Any]], None]:
        def emit(event_type: str, message: str, data: dict[str, Any]) -> None:
            self._emit(
                run_id,
                event_type,
                message,
                stage_id=stage.id,
                agent=f"{stage.id}-agent",
                data=data,
            )

        return emit

    def _emit(
        self,
        run_id: str,
        event_type: str,
        message: str,
        *,
        stage_id: str | None = None,
        agent: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        try:
            event = self.db.add_event(run_id, event_type, message, stage_id=stage_id, agent=agent, data=data)
        except Exception:  # noqa: BLE001 - auditing failure must not crash the delivery state machine
            return
        if self.event_sink is not None:
            try:
                self.event_sink(event)
            except Exception:  # noqa: BLE001 - a CLI/UI listener cannot break the run
                pass

    @staticmethod
    def _artifact_manifest(run: dict[str, Any], stage: StageSpec) -> list[dict[str, Any]]:
        current_position = stage.order - 1
        manifest: list[dict[str, Any]] = []
        for item in run.get("stages", []):
            if item.get("status") != "completed" or item.get("position", 0) >= current_position:
                continue
            for artifact in item.get("artifacts", []):
                manifest.append(
                    {
                        "stage_id": item["stage_id"],
                        "name": artifact["name"],
                        "title": artifact.get("title", artifact["name"]),
                        "size": artifact.get("size", 0),
                        "media_type": artifact.get("media_type", "text/plain"),
                    }
                )
        return manifest

    # ---------------------------------------------------------------- rework
    def _choose_rework_targets(
        self,
        stage: StageSpec,
        result: AgentResult,
        failed_checks: list[dict[str, Any]],
        run_id: str,
    ) -> list[str]:
        current_index = STAGE_INDEX[stage.id]
        defects_targets = [
            defect.target
            for defect in result.defects
            if defect.target in STAGE_INDEX and STAGE_INDEX[defect.target] <= current_index
        ]

        if stage.id == "qa":
            if result.status == "completed" and any(check.get("name") in _QA_OWN_FAILURES for check in failed_checks):
                return ["qa"]
            if defects_targets:
                return sorted(set(defects_targets), key=lambda item: STAGE_INDEX[item])
            names = self._failed_test_names(run_id)
            if not names:
                report = self._read_test_report(run_id)
                if report is not None and int(report.get("total") or 0) == 0:
                    return ["qa"]
                return ["backend"]
            targets: set[str] = set()
            for name in names:
                lowered = name.lower()
                matched = False
                if any(token in lowered for token in _FRONTEND_TOKENS):
                    targets.add("frontend")
                    matched = True
                if any(token in lowered for token in _BACKEND_TOKENS):
                    targets.add("backend")
                    matched = True
                if not matched:
                    targets.add("backend")
            return sorted(targets, key=lambda item: STAGE_INDEX[item])

        if defects_targets:
            return sorted(set(defects_targets), key=lambda item: STAGE_INDEX[item])
        return [stage.id]

    def _read_test_report(self, run_id: str) -> dict[str, Any] | None:
        text = self.artifacts.read_latest(run_id, "qa", "test-results.json")
        if not text:
            return None
        try:
            report = json.loads(text)
        except ValueError:
            return None
        return report if isinstance(report, dict) else None

    def _failed_test_names(self, run_id: str) -> list[str]:
        text = self.artifacts.read_latest(run_id, "qa", "test-results.json")
        if not text:
            return []
        try:
            report = json.loads(text)
        except ValueError:
            return []
        names: list[str] = []
        for item in report.get("failures", []) or []:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                names.append(item["name"])
        return names

    def _build_feedback(
        self,
        stage: StageSpec,
        result: AgentResult,
        failed_checks: list[dict[str, Any]],
        run_id: str,
    ) -> str:
        lines: list[str] = [f"上一轮在阶段「{stage.name}」未通过，原因如下："]
        for defect in result.defects:
            evidence = f"；证据：{defect.evidence}" if defect.evidence else ""
            lines.append(f"- 缺陷（责任阶段 {defect.target}）：{defect.description}{evidence}")
        for check in failed_checks:
            label = check.get("label") or check.get("name")
            lines.append(f"- 门禁项「{label}」未通过：{check.get('detail') or '无补充细节'}")
        if stage.id == "qa":
            report = self._read_test_report(run_id)
            if report:
                for failure in (report.get("failures") or [])[:8]:
                    name = failure.get("name", "未知用例")
                    message = str(failure.get("message") or "").replace("\n", " ")[:360]
                    lines.append(f"- 失败用例 `{name}`：{message}")
        feedback = "\n".join(lines)
        return feedback[:8000]

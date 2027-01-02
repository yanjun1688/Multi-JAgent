"""Main Agent orchestrator entrypoint."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from . import SubAgentRuntime

from ...config import Settings
from ...db import Database
from ...errors import RunCancelled, TokenBudgetExceeded
from ...models import PACE_PRESETS
from ...providers import LLMProvider
from ...storage import ArtifactStore, Workspace
from ...tools.deployment import DeploymentManager
from ...tools.testing import TestRunner
from ..profiles import (
    SUBAGENT_ORCHESTRATION_TOOLS,
    WORKSPACE_READ_TOOLS,
    build_main_agent_system_prompt,
)
from ..streaming import _build_user_content
from ..tools import AgentToolExecutor

EventSink = Callable[[dict[str, Any]], None]
ProviderFactory = Callable[[str | None], LLMProvider]


def _format_plan_markdown(plan: dict[str, Any]) -> str:
    title = str(plan.get("title") or "执行计划").strip()
    summary = str(plan.get("summary") or "").strip()
    steps = [str(s).strip() for s in (plan.get("steps") or []) if str(s).strip()]
    files = [str(f).strip() for f in (plan.get("files_to_touch") or []) if str(f).strip()]
    risks = [str(r).strip() for r in (plan.get("risks") or []) if str(r).strip()]
    lines = [f"### 📋 执行计划：{title}"]
    if summary:
        lines.append(summary)
    if steps:
        lines.append("**执行步骤：**")
        lines.extend(f"{idx}. {step}" for idx, step in enumerate(steps, start=1))
    if files:
        lines.append("**涉及文件：** " + "、".join(f"`{f}`" for f in files))
    if risks:
        lines.append("**风险与验证：**")
        lines.extend(f"- {r}" for r in risks)
    return "\n\n".join(lines)


class SubAgentOrchestrator:
    """Top-level orchestrator for dynamic Main Agent + SubAgent runs."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        artifacts: ArtifactStore,
        *,
        test_runner: TestRunner | None = None,
        deployment_manager: DeploymentManager | None = None,
        event_sink: EventSink | None = None,
        live_sink: Callable[[dict[str, Any]], None] | None = None,
        provider_factory: ProviderFactory | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.artifacts = artifacts
        self.test_runner = test_runner or TestRunner(artifacts, settings.runs_dir)
        self.deployment_manager = deployment_manager or DeploymentManager(settings, artifacts)
        self.event_sink = event_sink
        self.live_sink = live_sink
        # run_id 在 run() 里晚绑定，供 provider fallback 事件回写使用。
        self._run_id: str | None = None
        self.provider_factory = provider_factory or self._build_provider_factory(settings)
        self.active_runtime: SubAgentRuntime | None = None

    def _build_provider_factory(self, settings: Settings) -> ProviderFactory:
        """默认 provider 工厂：接线 fallback 事件，并迟绑定 provider 实例读计数。

        主 Agent 与（经同一工厂创建的）子代理 provider 共享这条接线。
        """

        def _factory(model_override: str | None = None) -> LLMProvider:
            ref: dict[str, Any] = {}

            def _on_fallback(payload: dict[str, Any]) -> None:
                # 事件发射处于 fallback 主链路上，任何异常都不得向上抛。
                try:
                    run_id = getattr(self, "_run_id", None)
                    if not run_id:
                        return
                    info: dict[str, Any] = dict(payload or {})
                    info["fallback_used_count"] = int(
                        getattr(ref.get("provider"), "fallback_used_count", 0) or 0
                    )
                    from_model = str(info.get("from_model") or settings.model)
                    to_model = str(info.get("to_model") or "")
                    reason = str(info.get("reason") or "").strip()
                    message = f"主模型 {from_model} 调用失败，已自动切换到备用模型 {to_model}"
                    if reason:
                        message = f"{message}：{reason}"
                    self._emit(run_id, "provider_fallback", message[:200], None, info)
                except Exception:  # noqa: BLE001 - 事件发射失败绝不影响 fallback 主流程
                    pass

            import multijagent.subagents.runtime as _runtime_pkg

            provider = _runtime_pkg.create_provider(
                settings,
                model_override=model_override,
                on_fallback=_on_fallback,
            )
            ref["provider"] = provider
            return provider

        return _factory

    def push_steering(self, message: str) -> bool:
        rt = self.active_runtime
        if rt is None:
            return False
        rt.push_steering(message)
        return True

    def _emit(
        self,
        run_id: str,
        event_type: str,
        message: str,
        agent_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        try:
            event = self.db.add_event(run_id, event_type, message, stage_id=agent_id, agent=agent_id, data=data)
        except Exception:  # noqa: BLE001
            return
        if self.event_sink is not None:
            try:
                self.event_sink(event)
            except Exception:  # noqa: BLE001
                pass

    def run(
        self,
        run_id: str,
        *,
        resume: bool = False,
        resume_note: str = "",
        followup_message: str = "",
        image_attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        from . import MAIN_AGENT_TOOLS, SubAgentRuntime

        run = self.db.get_run(run_id)
        if run is None:
            raise RuntimeError(f"运行不存在: {run_id}")
        self._run_id = run_id
        if run["status"] == "completed" and not followup_message.strip():
            return run

        # The visible transcript is append-only. On the first write for a legacy
        # run, copy over what the old reconstruction could see; never rebuild it
        # from the compacted prompt window again.
        if not self.db.has_conversation_turns(run_id):
            self.db.seed_conversation_turns(run_id, list(run.get("conversation") or []))

        self.db.mark_run_running(run_id)
        self.db.set_run_current_agent(run_id, "main-agent")
        if followup_message.strip():
            self._emit(
                run_id,
                "run_followup_started",
                f"主 Agent 收到追问，继续处理：{followup_message.strip()[:160]}",
                "main-agent",
                {"followup": followup_message.strip()[:300]},
            )
        else:
            self._emit(
                run_id,
                "main_agent_started",
                f"主 Agent 启动（{run['provider']} · {run['model']}）：{run['title']}",
                "main-agent",
                {"resume": resume, "provider": run["provider"], "model": run["model"]},
            )

        meta = run.get("meta") or {}
        pace_mode = str(meta.get("pace_mode") or "").strip().lower()
        effective_settings = self.settings
        if pace_mode in PACE_PRESETS:
            preset = PACE_PRESETS[pace_mode]
            effective_settings = self.settings.with_overrides(
                main_agent_max_turns=int(preset["main_agent_max_turns"]),
                max_subagents_per_run=int(preset["max_subagents_per_run"]),
                subagent_max_turns=int(preset["subagent_max_turns"]),
            )
        in_plan_phase = bool(meta.get("plan_mode")) and not bool(meta.get("plan_approved"))

        permission_mode = str(run.get("permission_mode") or "workspace_write")
        workspace_dir = Path(run["workspace_path"]) if run.get("workspace_path") else (Path(effective_settings.runs_dir) / run_id / "workspace")
        workspace = Workspace(workspace_dir, allow_outside=(permission_mode == "full_access"))
        runtime = SubAgentRuntime(
            settings=effective_settings,
            db=self.db,
            artifacts=self.artifacts,
            workspace=workspace,
            test_runner=self.test_runner,
            deployment_manager=self.deployment_manager,
            run_id=run_id,
            provider_factory=self.provider_factory,
            emit=lambda et, msg, aid, data: self._emit(run_id, et, msg, aid, data),
            permission_mode=permission_mode,
            live_sink=self.live_sink,
        )
        self.active_runtime = runtime
        provider: LLMProvider | None = None
        try:
            if in_plan_phase:
                allowed_main_tools: tuple[str, ...] = (*WORKSPACE_READ_TOOLS, "submit_plan")
            elif pace_mode == "fast":
                allowed_main_tools = tuple(t for t in MAIN_AGENT_TOOLS if t not in SUBAGENT_ORCHESTRATION_TOOLS)
            else:
                allowed_main_tools = MAIN_AGENT_TOOLS

            executor = AgentToolExecutor(
                settings=effective_settings,
                run_id=run_id,
                agent_id="main-agent",
                agent_label="主 Agent",
                allowed_tools=allowed_main_tools,
                write_scope=("*",),
                artifacts=self.artifacts,
                workspace=workspace,
                test_runner=self.test_runner,
                deployment_manager=self.deployment_manager,
                runtime=runtime,
                depth=0,
                permission_mode="read_only" if in_plan_phase else permission_mode,
                emit=lambda et, msg, data: self._emit(run_id, et, msg, "main-agent", data),
                checkpoints=runtime.checkpoints,
                approvals=runtime.approvals,
                live_sink=self.live_sink,
                mcp_manager=runtime.mcp_manager,
            )
            system_prompt = build_main_agent_system_prompt(
                runtime.registry,
                effective_settings,
                permission_mode="read_only" if in_plan_phase else permission_mode,
                workspace_root=str(workspace.root),
                project_rules=runtime.project_rules,
                memory_context=runtime.memory_context,
                skills_catalog=runtime.skills_catalog,
            )
            if in_plan_phase:
                system_prompt += (
                    "\n\n【Plan 模式（只读规划阶段 · 严禁改动）】\n"
                    "当前处于 Plan 模式：你只能使用只读工具调研代码与环境，禁止修改任何文件、禁止执行命令、禁止派发子代理。\n"
                    "调研完成后，必须调用 `submit_plan` 工具提交结构化执行计划（title、summary、steps、files_to_touch、risks），"
                    "系统将暂停并等待用户批准后再开始执行。"
                )
            elif pace_mode == "fast":
                system_prompt += (
                    "\n\n【极速模式（单代理直办）】\n"
                    "当前为极速模式：不要派发子代理，直接由主 Agent 高效完成目标并调用 `finish_task`。"
                )
            prior_messages = self.db.get_run_messages(run_id) if (followup_message.strip() or resume) else []
            resumed_subs = runtime.resume_interrupted_subagents() if resume else []
            if prior_messages and followup_message.strip():
                messages = list(prior_messages)
                if messages and messages[0].get("role") == "system":
                    messages[0] = {"role": "system", "content": system_prompt}
                if in_plan_phase:
                    fup_text = (
                        f"【用户修改计划意见】\n{followup_message.strip()}\n\n"
                        "请仅使用只读工具重新确认并在完成后调用 `submit_plan` 提交更新后的执行计划。"
                    )
                else:
                    fup_text = (
                        f"【用户后续追问 / 新指令】\n{followup_message.strip()}\n\n"
                        "你可以继续调用 `send_subagent_message` 让已有子代理修改，或调用 `spawn_subagent` 派发新子代理，"
                        "完成后调用 `finish_task` 给出更新后的最终回复。"
                    )
                messages.append(
                    {
                        "role": "user",
                        "content": _build_user_content(fup_text, image_attachments, run["provider"]),
                    }
                )
            elif prior_messages and resume:
                messages = list(prior_messages)
                if messages and messages[0].get("role") == "system":
                    messages[0] = {"role": "system", "content": system_prompt}
                note_part = f"\n补充说明：{resume_note.strip()}" if resume_note.strip() else ""
                sub_part = f"\n已自动在后台恢复中断的子代理：{', '.join(resumed_subs)}，请用 `wait_subagents` 等待其完成。" if resumed_subs else ""
                plan_part = ""
                if meta.get("plan_approved") and isinstance(meta.get("plan"), dict):
                    plan_part = f"\n\n【已批准的执行计划】\n{_format_plan_markdown(meta['plan'])}"
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "【运行恢复指令】之前的执行在中断或规划审批前已保存上述上下文。请按已批准的计划继续推进任务，"
                            "完成后调用 `finish_task`。" + sub_part + note_part + plan_part
                        ),
                    }
                )
            else:
                user_prompt = self._build_main_user_prompt(run, workspace, resume=resume, resume_note=resume_note)
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": _build_user_content(user_prompt, image_attachments, run["provider"])},
                ]
            provider = self.provider_factory(effective_settings.planner_model or None)
            provider.begin_agent("main-agent", "main", "主 Agent")
            terminal, _turns = runtime.run_loop(
                agent_id="main-agent",
                agent_label="主 Agent",
                messages=messages,
                executor=executor,
                provider=provider,
                max_turns=effective_settings.main_agent_max_turns,
                is_subagent=False,
            )
            self.db.save_run_messages(run_id, messages)
            if in_plan_phase:
                if terminal.get("kind") == "submit_plan" and isinstance(terminal.get("plan"), dict):
                    plan_dict = terminal["plan"]
                else:
                    fallback_text = str(terminal.get("final_response") or terminal.get("summary") or "执行计划")
                    plan_dict = {
                        "title": run.get("title") or "执行计划",
                        "summary": fallback_text[:1000],
                        "steps": [line.strip("-*0123456789. ") for line in fallback_text.splitlines() if line.strip()][:8] or ["按计划执行任务"],
                        "files_to_touch": [],
                        "risks": [],
                    }
                summary_md = _format_plan_markdown(plan_dict)
                self.db.append_conversation_turn(
                    run_id,
                    role="assistant",
                    kind="plan",
                    content=summary_md,
                )
                self.db.set_run_awaiting_plan(run_id, plan_dict, summary_md)
                self.db.set_run_current_agent(run_id, None)
                final = self.db.get_run(run_id) or run
                self._emit(
                    run_id,
                    "plan_submitted",
                    f"已生成执行计划：{plan_dict.get('title', '待批准')}",
                    "main-agent",
                    {"plan": plan_dict},
                )
                return final
            final_response = str(terminal.get("final_response") or terminal.get("summary") or "任务已完成")
            gate_blockers = executor.completion_gate_blockers() if terminal.get("max_turns_reached") else []
            if gate_blockers:
                blocker_text = "; ".join(gate_blockers)
                final_response = f"{final_response}\n\n[完成门禁未通过]\n" + "\n".join(f"- {b}" for b in gate_blockers)
                self.db.append_conversation_turn(
                    run_id,
                    role="assistant",
                    kind="reply",
                    content=final_response,
                )
                self.db.set_run_final_response(run_id, final_response)
                self.db.set_run_current_agent(run_id, None)
                err_msg = f"达到最大步数且完成门禁未通过：{blocker_text}"[:2000]
                self.db.finish_run(run_id, "failed", error=err_msg)
                final = self.db.get_run(run_id) or run
                self._emit(
                    run_id,
                    "run_failed",
                    f"运行未完成：{err_msg[:300]}",
                    "main-agent",
                    {"reason": "completion_gate_blocked", "blockers": gate_blockers},
                )
                return final
            self.db.append_conversation_turn(
                run_id,
                role="assistant",
                kind="reply",
                content=final_response,
            )
            self.db.set_run_final_response(run_id, final_response)
            self.db.set_run_current_agent(run_id, None)
            self.db.finish_run(run_id, "completed")
            final = self.db.get_run(run_id) or run
            self._emit(
                run_id,
                "run_completed",
                f"主 Agent 已完成任务（共调度 {len(final.get('subagents', []))} 个子代理）。",
                "main-agent",
                {"subagents": len(final.get("subagents", [])), "artifacts": len(final.get("artifacts", []))},
            )
            return final
        except RunCancelled:
            try:
                self.deployment_manager.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            self.db.finish_run(run_id, "cancelled", error="用户已取消运行")
            self._emit(run_id, "run_cancelled", "运行已取消：用户请求停止", "main-agent")
            return self.db.get_run(run_id) or run
        except TokenBudgetExceeded as exc:
            try:
                self.deployment_manager.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            self.db.finish_run(run_id, "failed", error=str(exc)[:2000])
            self._emit(run_id, "run_failed", f"运行失败：{exc}", "main-agent", {"reason": "token_budget"})
            return self.db.get_run(run_id) or run
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            self.db.finish_run(run_id, "failed", error=err[:2000])
            self._emit(run_id, "run_failed", f"主 Agent 执行异常：{err}", "main-agent", {"error": err})
            return self.db.get_run(run_id) or run
        finally:
            runtime.shutdown()
            self.active_runtime = None
            if provider is not None:
                try:
                    provider.close()
                except Exception:  # noqa: BLE001
                    pass

    @staticmethod
    def _build_main_user_prompt(
        run: dict[str, Any],
        workspace: Workspace,
        *,
        resume: bool,
        resume_note: str,
    ) -> str:
        brief = run.get("brief") or {}
        lines = [
            f"【用户任务标题】{run.get('title') or brief.get('title', '')}",
            "【任务目标与需求】",
            json.dumps(brief, ensure_ascii=False, indent=2),
        ]
        entries = workspace.list_entries(limit=40)
        if entries:
            shown = ", ".join(
                item["path"] if item["type"] == "dir" else f"{item['path']}({item['size']}B)"
                for item in entries
            )
            lines.append(f"【工作区顶层概览（depth=1；深层内容请按需调用 list_files / glob_files / grep_search）】\n{shown}")
        if resume:
            existing_subs = run.get("subagents") or []
            if existing_subs:
                lines.append("【已有子代理记录（恢复运行）】")
                for sa in existing_subs:
                    lines.append(f"- {sa['id']} ({sa['role']}, {sa['status']}): {sa.get('summary', '')}")
            if resume_note.strip():
                lines.append(f"【操作者恢复补充说明】\n{resume_note.strip()}")
        lines.append(
            "【开始执行】先判断任务类型：如果只是知识问答、解释、介绍或建议，直接作答后调用 `finish_task`，"
            "不要派生子代理，也不要为了使用工具而创建文件。只有确实需要交付文件、修改仓库、运行测试/部署或明确要求保存内容时，"
            "才按需派发子代理并把成果写入工作区。"
        )
        return "\n\n".join(lines)

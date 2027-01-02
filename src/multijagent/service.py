"""Application service used by the CLI and the dashboard API."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import threading
import uuid
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, tracing
from .checkpoints import CheckpointManager
from .config import Settings
from .db import Database
from .evals import EvalRunner
from .mcp_client import (
    delete_mcp_server_config,
    extract_auth_meta,
    load_raw_mcp_entries,
    mcp_config_path,
    normalize_mcp_spec,
    save_mcp_server_config,
    test_mcp_server_spec,
)
from .memory import load_project_rules
from .models import PACE_PRESETS, PaceMode, PermissionMode, TaskBrief
from .providers import provider_model_label
from .sandbox import sandbox_status
from .storage import ArtifactStore, StorageError, Workspace
from .subagents import BUILTIN_PROFILES, SubAgentOrchestrator
from .subagents.harness import AgentHarness
from .tools import DeploymentManager, TestRunner
from .tools.git_ops import git_status_and_diff

EventSink = Callable[[dict[str, Any]], None]

STARTER_GOALS: list[dict[str, Any]] = [
    {
        "id": "exec-brief",
        "role": "老板 / 高管",
        "label": "经营周报与决策简报",
        "summary": "汇总业务指标、异常归因与下周关键决策建议，生成高管可读报告。",
        "brief": {
            "title": "本周经营复盘与高管决策简报",
            "description": "请站在公司经营视角，输出一份结构化的周度经营复盘与下周决策简报模板，包含核心增长/利润指标、异常归因、跨部门阻塞项与需要拍板的 3 个关键决策，并保存为 executive-brief.md。",
            "target_users": ["老板", "高管团队"],
            "constraints": ["结论先行", "一页纸可读", "附行动责任人占位"],
        },
    },
    {
        "id": "ops-campaign",
        "role": "运营",
        "label": "活动复盘与用户留存方案",
        "summary": "拆解拉新转化漏斗、流失节点与可立即执行的精细化运营动作。",
        "brief": {
            "title": "用户增长漏斗诊断与精细化运营方案",
            "description": "请围绕新用户注册→激活→留存→复购全链路，设计一套可落地的运营诊断与提升方案，明确各环节核心指标、分层触达策略、A/B 实验设计及预期收益，并输出为 ops-playbook.md。",
            "target_users": ["运营团队"],
            "constraints": ["指标可量化", "拆解到具体触达动作"],
        },
    },
    {
        "id": "finance-audit",
        "role": "财务",
        "label": "预算对比与成本异常核查",
        "summary": "梳理部门预算执行率、毛利波动原因与降本增效测算模型。",
        "brief": {
            "title": "月度预算执行分析与降本测算脚本",
            "description": "请构建一个纯 Python 财务预算与成本异常核查工具（支持 CSV 导入、预算偏差率计算、超支项标记与 Markdown 财务简报生成），并附带完整的单元测试验证精度。",
            "target_users": ["财务团队"],
            "constraints": ["Decimal 精度计算", "附带 pytest 测试"],
        },
    },
    {
        "id": "sales-pitch",
        "role": "销售",
        "label": "大客户方案与异议应答库",
        "summary": "生成 B2B 客户痛点拆解、ROI 测算表与高频价格异议应答话术。",
        "brief": {
            "title": "B2B 大客户攻坚方案与异议应答手册",
            "description": "请为企业级 SaaS 销售团队编写一套大客户攻坚方案与高频异议应答手册，包含客户角色画像（CTO/采购/业务负责人）、ROI 测算框架、竞品对比话术与推进节奏表，保存为 sales-playbook.md。",
            "target_users": ["销售团队"],
            "constraints": ["可直接用于客户沟通", "包含具体对话话术"],
        },
    },
    {
        "id": "admin-sop",
        "role": "行政",
        "label": "公司制度规范与入职指引",
        "summary": "输出清晰易懂的报销审批、采购流程与新员工首周入职清单。",
        "brief": {
            "title": "新员工入职 SOP 与日常行政审批指引",
            "description": "请编写一份清晰友好的《新员工首周入职与行政审批指引》，覆盖设备领取、权限开通、差旅报销标准、采购申请流程与常用联系人模板，保存为 onboarding-sop.md。",
            "target_users": ["行政团队", "全体员工"],
            "constraints": ["语言友好", "步骤清单化"],
        },
    },
    {
        "id": "priority-queue",
        "role": "研发 / CTO",
        "label": "高并发模块设计与测试交付",
        "summary": "架构设计、并发编码与 pytest 全量自测，交付可运行代码与报告。",
        "brief": {
            "title": "任务优先级计算与调度模块",
            "description": "设计并实现一个轻量级任务优先级计算与调度模块，支持紧急度/重要度评分、防饥饿调度与完整单元测试。",
            "target_users": ["研发团队"],
            "constraints": ["纯 Python 实现", "附带 pytest 单元测试"],
        },
    },
]


class ServiceError(Exception):
    status_code = 400


class NotFoundError(ServiceError):
    status_code = 404


class ConflictError(ServiceError):
    status_code = 409


def _new_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"run-{stamp}-{uuid.uuid4().hex[:6]}"


class LiveStreamHub:
    """Thread-safe ephemeral ring buffer for streaming token & shell chunks per run."""

    def __init__(self, max_per_run: int = 250) -> None:
        self._lock = threading.Lock()
        self._max = max(1, max_per_run)
        self._seq = 0
        self._buffers: dict[str, deque[dict[str, Any]]] = {}

    def publish(self, run_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            item = {"seq": self._seq, **payload}
            buf = self._buffers.get(run_id)
            if buf is None:
                buf = deque(maxlen=self._max)
                self._buffers[run_id] = buf
            buf.append(item)

    def get_after(self, run_id: str, after_seq: int) -> list[dict[str, Any]]:
        with self._lock:
            buf = self._buffers.get(run_id)
            if not buf:
                return []
            return [item for item in buf if int(item.get("seq") or 0) > after_seq]

    def clear(self, run_id: str) -> None:
        with self._lock:
            self._buffers.pop(run_id, None)


class RunService:
    """Owns persistence, SubAgent execution, follow-up sessions, deployment and recovery."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.db_path)
        self.artifacts = ArtifactStore(self.db, settings.runs_dir)
        self.test_runner = TestRunner(self.artifacts, settings.runs_dir)
        self.deployment_manager = DeploymentManager(settings, self.artifacts)
        self._threads: dict[str, threading.Thread] = {}
        self._orchestrators: dict[str, SubAgentOrchestrator] = {}
        self._live_hub = LiveStreamHub()
        self._lock = threading.RLock()
        self._run_slots = threading.Semaphore(max(1, int(getattr(settings, "max_concurrent_runs", 4))))
        # Backwards-compatible alias: older code/tests referenced _run_semaphore.
        self._run_semaphore = self._run_slots
        self._pending_runs: deque[tuple[str, dict[str, Any]]] = deque()
        # 活跃 SSE 订阅数（/api/metrics 的 multijagent_sse_connections）。
        self._sse_connections = 0

    # --------------------------------------------------------------- metadata
    @property
    def provider_name(self) -> str:
        return self.settings.provider

    @property
    def model_label(self) -> str:
        return provider_model_label(self.settings)

    def validate_brief(self, brief: TaskBrief | dict[str, Any]) -> TaskBrief:
        if isinstance(brief, TaskBrief):
            return brief
        if isinstance(brief, dict):
            try:
                return TaskBrief.model_validate(brief)
            except Exception as exc:  # Pydantic ValidationError
                raise ServiceError(f"任务输入不合法：{exc}") from exc
        raise ServiceError("任务输入必须是对象")

    # ------------------------------------------------------------- operations
    def recover_interrupted(self) -> int:
        """Mark runs owned by a previous dashboard process as interrupted."""
        return self.db.recover_interrupted()

    def create_run(
        self,
        brief: TaskBrief | dict[str, Any],
        *,
        workspace_path: str | None = None,
        permission_mode: PermissionMode = "workspace_write",
        pace_mode: PaceMode | None = None,
        plan_mode: bool = False,
    ) -> dict[str, Any]:
        if permission_mode not in {"read_only", "workspace_write", "full_access"}:
            raise ServiceError(f"不支持的权限模式: {permission_mode}")
        if pace_mode is not None and pace_mode not in PACE_PRESETS:
            raise ServiceError(f"不支持的节奏模式: {pace_mode}")
        parsed = self.validate_brief(brief)
        run_id = _new_run_id()
        run_dir = (self.settings.runs_dir / run_id).resolve()
        runtime = run_dir / "runtime"
        runtime.mkdir(parents=True, exist_ok=True)

        if workspace_path and workspace_path.strip():
            target_ws = self._prepare_workspace_dir(workspace_path)
            workspace = target_ws
        else:
            workspace = run_dir / "workspace"
            workspace.mkdir(parents=True, exist_ok=True)

        provider = "demo" if self.settings.provider == "demo" else "openai"
        model = "scripted-subagent-v1" if provider == "demo" else self.settings.model
        run = self.db.create_run(
            run_id=run_id,
            brief=parsed,
            provider=provider,
            model=model,
            workspace_path=str(workspace),
            permission_mode=permission_mode,
            # Claim ownership in the same write that creates the row: otherwise another
            # worker starting up (recover_interrupted) could mark a brand-new queued run
            # as interrupted before _start_thread gets a chance to set the pid.
            worker_pid=os.getpid(),
        )
        # OBS-04: 在请求线程里固化本次工作的 trace id（无上下文时新建一个），
        # 落进 run.meta 便于事后按 run 维度追溯；后续字段里的 last_trace_id
        # 记录「最近一次进入该 run 的工作单元（追问/恢复/计划推进）」的 trace。
        trace_id = tracing.ensure_trace_id()
        meta_patch: dict[str, Any] = {"trace_id": trace_id}
        if pace_mode is not None:
            meta_patch["pace_mode"] = pace_mode
        if plan_mode:
            meta_patch["plan_mode"] = True
            meta_patch["plan_approved"] = False
            meta_patch["plan_status"] = "planning"
        if meta_patch:
            self.db.update_run_meta(run_id, meta_patch)
            run = self.db.get_run(run_id) or run
        self.db.add_event(
            run_id,
            "run_created",
            f"任务已创建：{parsed.title}（{provider} · {model}）",
            data={
                "title": parsed.title,
                "provider": provider,
                "model": model,
                "workspace": str(workspace),
                "permission_mode": permission_mode,
                "pace_mode": pace_mode,
                "plan_mode": bool(plan_mode),
            },
            trace_id=trace_id,
        )
        return run

    @staticmethod
    def _run_trace_id(run: dict[str, Any]) -> str | None:
        """OBS-04: 取 run.meta 里固化过的 trace id（缺失/非法时返回 None，由调用方新建）。"""
        meta = run.get("meta") or {}
        return tracing.normalize_trace_id(meta.get("last_trace_id") or meta.get("trace_id"))

    def start_run(
        self,
        brief: TaskBrief | dict[str, Any],
        *,
        workspace_path: str | None = None,
        permission_mode: PermissionMode = "workspace_write",
        pace_mode: PaceMode | None = None,
        plan_mode: bool = False,
        background: bool = True,
        event_sink: EventSink | None = None,
        image_attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        run = self.create_run(
            brief,
            workspace_path=workspace_path,
            permission_mode=permission_mode,
            pace_mode=pace_mode,
            plan_mode=plan_mode,
        )
        run_id = run["id"]
        if background:
            self._spawn(run_id, resume=False, event_sink=event_sink, image_attachments=image_attachments)
            return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._acquire_run_slot_sync()
        try:
            self._execute_guarded(
                run_id,
                resume=False,
                event_sink=event_sink,
                image_attachments=image_attachments,
                trace_id=self._run_trace_id(run),
            )
        finally:
            self._release_run_slot()
        return self.get_run(run_id)

    def resume_run(
        self,
        run_id: str,
        *,
        background: bool = True,
        event_sink: EventSink | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        run = self._require_run(run_id)
        resume_note = (note or "").strip()
        if len(resume_note) > 4000:
            raise ServiceError("恢复说明不能超过 4000 个字符")
        with self._lock:
            if run["provider"] != self.settings.provider:
                raise ConflictError(
                    f"该运行由 {run['provider']} Provider 创建，当前配置为 {self.settings.provider}；"
                    "请使用相同的 Provider 配置后再恢复。"
                )
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("该运行仍在进行中，不能重复恢复")
            if run["status"] == "completed":
                raise ConflictError("该运行已经完成，可使用 followup 继续追问或追加任务")
            self.db.set_run_queued(run_id)
            # OBS-04: 本次恢复是新的工作单元，记录它自己的 trace（请求线程里解析）。
            trace_id = tracing.ensure_trace_id()
            self.db.update_run_meta(run_id, {"last_trace_id": trace_id})
            self.db.add_event(
                run_id,
                "run_resume_queued",
                "收到恢复请求，准备继续执行。",
                trace_id=trace_id,
            )
            if background:
                self._spawn(run_id, resume=True, event_sink=event_sink, note=resume_note, trace_id=trace_id)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._acquire_run_slot_sync()
        try:
            self._execute_guarded(run_id, resume=True, event_sink=event_sink, note=resume_note, trace_id=trace_id)
        finally:
            self._release_run_slot()
        return self.get_run(run_id)

    @staticmethod
    def _prepare_workspace_dir(raw_path: str) -> Path:
        cleaned = raw_path.strip()
        try:
            target = Path(cleaned).expanduser().resolve()
        except (OSError, ValueError) as exc:
            raise ServiceError(f"工作区路径不合法: {exc}") from exc
        if target.exists() and not target.is_dir():
            raise ServiceError(f"指定路径已存在且不是目录: {target}")
        if not target.exists():
            anchor = Path(target.anchor) if target.anchor else None
            if anchor is not None and not anchor.exists():
                raise ServiceError(f"工作区所在磁盘或根目录不存在: {anchor}")
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ServiceError(f"无法创建工作区目录 {target}: {exc}") from exc
        return target

    def set_workspace_path(self, run_id: str, workspace_path: str | None) -> dict[str, Any]:
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("运行进行中暂不支持切换工作区，请等待当前轮次结束或先停止")
            if workspace_path and workspace_path.strip():
                target = self._prepare_workspace_dir(workspace_path)
                kind = "本地目录"
            else:
                target = (self.settings.runs_dir / run_id / "workspace").resolve()
                target.mkdir(parents=True, exist_ok=True)
                kind = "隔离沙盒"
            updated = self.db.set_run_workspace(run_id, str(target))
            if updated is None:
                raise NotFoundError(f"未找到运行: {run_id}")
            self.db.add_event(
                run_id,
                "workspace_changed",
                f"工作区已切换为（{kind}）：{target}",
                data={"workspace_path": str(target), "kind": kind},
            )
            return self.get_run(run_id)

    def browse_workspace(self, path: str | None = None) -> dict[str, Any]:
        runs_root = self.settings.runs_dir.resolve()
        recent: list[str] = []
        for item in self.db.list_runs(limit=50):
            ws = str(item.get("workspace_path") or "").strip()
            if not ws:
                continue
            try:
                ws_path = Path(ws).resolve()
            except (OSError, ValueError):
                continue
            if ws_path.is_relative_to(runs_root):
                continue
            if ws not in recent:
                recent.append(ws)
            if len(recent) >= 8:
                break

        roots: list[str] = []
        if os.name == "nt":
            import string

            for letter in string.ascii_uppercase:
                drive = f"{letter}:\\"
                try:
                    if Path(drive).exists():
                        roots.append(drive)
                except OSError:
                    continue
        else:
            roots.append("/")

        raw = (path or "").strip()
        if not raw:
            cwd = str(Path.cwd().resolve())
            home = str(Path.home().resolve())
            return {
                "path": "",
                "exists": True,
                "is_dir": True,
                "parent": None,
                "dirs": [],
                "cwd": cwd,
                "home": home,
                "roots": roots,
                "recent": recent,
            }

        try:
            target = Path(raw).expanduser().resolve()
        except (OSError, ValueError) as exc:
            raise ServiceError(f"路径不合法: {exc}") from exc

        dirs: list[dict[str, str]] = []
        if target.is_dir():
            try:
                entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
                for entry in entries:
                    try:
                        if entry.is_dir() and not entry.name.startswith("."):
                            dirs.append({"name": entry.name, "path": str(entry)})
                            if len(dirs) >= 80:
                                break
                    except OSError:
                        continue
            except OSError:
                dirs = []
        parent = str(target.parent) if target.parent != target else None
        return {
            "path": str(target),
            "exists": target.exists(),
            "is_dir": target.is_dir(),
            "parent": parent,
            "dirs": dirs,
            "cwd": str(Path.cwd().resolve()),
            "home": str(Path.home().resolve()),
            "roots": roots,
            "recent": recent,
        }

    def set_permission_mode(self, run_id: str, permission_mode: PermissionMode) -> dict[str, Any]:
        if permission_mode not in {"read_only", "workspace_write", "full_access"}:
            raise ServiceError(f"不支持的权限模式: {permission_mode}")
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("运行进行中暂不支持切换权限，请等待当前轮次结束或先取消")
            updated = self.db.set_run_permission_mode(run_id, permission_mode)
            if updated is None:
                raise NotFoundError(f"未找到运行: {run_id}")
            label_map = {
                "read_only": "仅可查看",
                "workspace_write": "工作区内修改",
                "full_access": "完全权限",
            }
            self.db.add_event(
                run_id,
                "permission_changed",
                f"工作区权限已切换为：{label_map[permission_mode]}（{permission_mode}）",
                data={"permission_mode": permission_mode},
            )
            return updated

    def rename_run(self, run_id: str, title: str) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean or len(clean) > 120:
            raise ServiceError("会话名称需在 1 到 120 个字符之间")
        with self._lock:
            self._require_run(run_id)
            updated = self.db.rename_run(run_id, clean)
            if updated is None:
                raise NotFoundError(f"未找到运行: {run_id}")
            return updated

    def followup_run(
        self,
        run_id: str,
        message: str,
        *,
        permission_mode: PermissionMode | None = None,
        pace_mode: PaceMode | None = None,
        plan_mode: bool | None = None,
        background: bool = True,
        event_sink: EventSink | None = None,
        image_attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        run = self._require_run(run_id)
        if permission_mode is not None and permission_mode not in {"read_only", "workspace_write", "full_access"}:
            raise ServiceError(f"不支持的权限模式: {permission_mode}")
        if pace_mode is not None and pace_mode not in PACE_PRESETS:
            raise ServiceError(f"不支持的节奏模式: {pace_mode}")
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ServiceError("追问内容不能为空")
        if len(clean_msg) > 8000:
            raise ServiceError("追问内容不能超过 8000 个字符")
        with self._lock:
            if run["provider"] != self.settings.provider and not (
                run["provider"] == "demo" and self.settings.provider == "openai"
            ):
                raise ConflictError(
                    f"该运行由 {run['provider']} Provider 创建，当前配置为 {self.settings.provider}；"
                    "请使用相同的 Provider 配置后再追问。"
                )
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("该运行仍在进行中，请等待当前轮次完成后再发送追问")
            if permission_mode is not None and permission_mode != run.get("permission_mode"):
                self.db.set_run_permission_mode(run_id, permission_mode)
            # OBS-04: 追问是新的工作单元，trace 在请求线程里解析并写回 run.meta。
            trace_id = tracing.ensure_trace_id()
            meta_patch: dict[str, Any] = {"last_trace_id": trace_id}
            if pace_mode is not None:
                meta_patch["pace_mode"] = pace_mode
            if plan_mode is True:
                meta_patch["plan_mode"] = True
                meta_patch["plan_approved"] = False
                meta_patch["plan_status"] = "planning"
            elif plan_mode is False:
                meta_patch["plan_mode"] = False
            if meta_patch:
                self.db.update_run_meta(run_id, meta_patch)
            self.db.set_run_queued(run_id)
            # Old runs have no durable transcript yet: adopt whatever the legacy
            # reconstruction can see before appending the new turn.
            if not self.db.has_conversation_turns(run_id):
                self.db.seed_conversation_turns(run_id, list(run.get("conversation") or []))
            queued_event = self.db.add_event(
                run_id,
                "run_followup_queued",
                f"收到用户追问：{clean_msg[:140]}",
                data={"preview": clean_msg[:300], "message": clean_msg},
                trace_id=trace_id,
            )
            self.db.append_conversation_turn(
                run_id,
                role="user",
                kind="followup",
                content=clean_msg,
                ts=queued_event.get("ts"),
            )
            if background:
                self._spawn(
                    run_id,
                    resume=False,
                    event_sink=event_sink,
                    followup=clean_msg,
                    image_attachments=image_attachments,
                    trace_id=trace_id,
                )
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._acquire_run_slot_sync()
        try:
            self._execute_guarded(
                run_id,
                resume=False,
                event_sink=event_sink,
                followup=clean_msg,
                image_attachments=image_attachments,
                trace_id=trace_id,
            )
        finally:
            self._release_run_slot()
        return self.get_run(run_id)

    def steer_run(self, run_id: str, message: str) -> dict[str, Any]:
        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ServiceError("纠偏指令不能为空")
        if len(clean_msg) > 8000:
            raise ServiceError("纠偏指令不能超过 8000 个字符")
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] not in {"queued", "running"}:
                raise ConflictError("仅运行中或排队中的任务支持实时纠偏")
            orch = self._orchestrators.get(run_id)
            if orch is None or not orch.push_steering(clean_msg):
                raise ConflictError("当前运行尚未进入执行循环，请稍候再试")
            ev = self.db.add_event(
                run_id,
                "steering_received",
                f"收到用户实时纠偏：{clean_msg[:140]}",
                data={"preview": clean_msg[:300], "message": clean_msg},
            )
            if not self.db.has_conversation_turns(run_id):
                self.db.seed_conversation_turns(run_id, list(run.get("conversation") or []))
            self.db.append_conversation_turn(
                run_id,
                role="user",
                kind="steering",
                content=clean_msg,
                ts=ev.get("ts"),
            )
        return {"ok": True, "run_id": run_id, "queued": True}

    def approve_plan(
        self,
        run_id: str,
        *,
        note: str = "",
        background: bool = True,
        event_sink: EventSink | None = None,
    ) -> dict[str, Any]:
        clean_note = (note or "").strip()
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] != "awaiting_plan":
                raise ConflictError("当前任务不处于待批准计划状态")
            if self._is_active(run_id):
                raise ConflictError("该运行已在执行中")
            self.db.update_run_meta(
                run_id,
                {
                    "plan_approved": True,
                    "plan_status": "approved",
                    "plan_approval_note": clean_note,
                    "last_trace_id": tracing.ensure_trace_id(),
                },
            )
            self.db.set_run_queued(run_id)
            ev = self.db.add_event(
                run_id,
                "plan_approved",
                "用户已批准执行计划，开始正式执行" + (f"（附注：{clean_note[:80]}）" if clean_note else ""),
                data={"note": clean_note},
            )
            if clean_note:
                self.db.append_conversation_turn(
                    run_id,
                    role="user",
                    kind="plan_approval",
                    content=clean_note,
                    ts=ev.get("ts"),
                )
            resume_note = "用户已批准你的执行计划，请严格按计划开始实施并交付。"
            if clean_note:
                resume_note += f"\n用户附加要求：{clean_note}"
            if background:
                self._spawn(run_id, resume=True, event_sink=event_sink, note=resume_note)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._execute_guarded(run_id, resume=True, event_sink=event_sink, note=resume_note)
        return self.get_run(run_id)

    def revise_plan(
        self,
        run_id: str,
        *,
        feedback: str,
        background: bool = True,
        event_sink: EventSink | None = None,
    ) -> dict[str, Any]:
        clean_fb = (feedback or "").strip()
        if not clean_fb:
            raise ServiceError("修改计划的反馈意见不能为空")
        if len(clean_fb) > 4000:
            raise ServiceError("反馈意见不能超过 4000 个字符")
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] != "awaiting_plan":
                raise ConflictError("当前任务不处于待批准计划状态")
            if self._is_active(run_id):
                raise ConflictError("该运行已在执行中")
            turn_trace = tracing.ensure_trace_id()
            self.db.update_run_meta(
                run_id,
                {
                    "plan_approved": False,
                    "plan_status": "revising",
                    "last_trace_id": turn_trace,
                },
            )
            self.db.set_run_queued(run_id)
            ev = self.db.add_event(
                run_id,
                "plan_revision_requested",
                f"用户要求修改计划：{clean_fb[:140]}",
                data={"feedback": clean_fb},
            )
            self.db.append_conversation_turn(
                run_id,
                role="user",
                kind="plan_revision",
                content=clean_fb,
                ts=ev.get("ts"),
            )
            if background:
                self._spawn(run_id, resume=False, event_sink=event_sink, followup=clean_fb, trace_id=turn_trace)
                return self.get_run(run_id)
        self.db.set_worker_pid(run_id, os.getpid())
        self._execute_guarded(run_id, resume=False, event_sink=event_sink, followup=clean_fb, trace_id=turn_trace)
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._require_run(run_id)

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        """Request cooperative cancellation of a queued/running task."""
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] not in {"queued", "running"}:
                raise ConflictError("只有排队中或运行中的任务可以取消")
            if not self.db.request_cancel(run_id):
                raise ConflictError("该运行已经结束，无法取消")
            self.db.add_event(
                run_id,
                "run_cancel_requested",
                "已收到取消请求：将在当前模型调用或工具执行结束后安全停止。",
            )
            self._drop_pending_run(run_id)
            # A run whose owner is *this* process but which has no live thread (e.g. still
            # queued for a slot, or created but never started) can be finished immediately.
            # Only runs owned by another live worker need cooperative cancellation.
            owner_pid = self.db.get_worker_pid(run_id)
            owned_by_other_worker = (
                owner_pid is not None and owner_pid != os.getpid() and self.db.worker_alive(run_id)
            )
            if not self._is_active(run_id) and not owned_by_other_worker:
                self.db.finish_run(run_id, "cancelled", error="运行已取消（无活动工作线程）")
                self.db.add_event(run_id, "run_cancelled", "运行已取消。")
            return self.get_run(run_id)

    def delete_run(self, run_id: str) -> dict[str, Any]:
        """Delete a non-running session from SQLite and remove its isolated run directory."""
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("任务正在运行中，请先停止后再删除")
            try:
                self.deployment_manager.stop(run_id)
            except Exception:  # noqa: BLE001
                pass
            deleted = self.db.delete_run(run_id)
            if not deleted:
                raise NotFoundError(f"未找到运行: {run_id}")
            run_dir = (self.settings.runs_dir / run_id).resolve()
            runs_root = self.settings.runs_dir.resolve()
            if run_dir.is_dir() and run_dir != runs_root and run_dir.is_relative_to(runs_root):
                shutil.rmtree(run_dir, ignore_errors=True)
            return {"ok": True, "deleted": run_id}

    def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        runs = self.db.list_runs(limit=limit)
        with self._lock:
            active_orchs = dict(self._orchestrators)
        for r in runs:
            orch = active_orchs.get(r["id"])
            rt = orch.active_runtime if orch is not None else None
            r["pending_approvals"] = len(rt.approvals.list_pending()) if rt is not None else 0
        return runs

    def list_run_tasks(self, run_id: str) -> list[dict[str, Any]]:
        """Layer-1 task ledger for a run (anti-overclaiming)."""
        self._require_run(run_id)
        return self.db.list_tasks(run_id)

    def list_subagents(self, run_id: str) -> list[dict[str, Any]]:
        self._require_run(run_id)
        return self.db.list_subagents(run_id)

    def get_subagent(self, run_id: str, subagent_id: str) -> dict[str, Any]:
        self._require_run(run_id)
        subagent = self.db.get_subagent(subagent_id)
        if subagent is None or subagent["run_id"] != run_id:
            raise NotFoundError(f"子代理不存在: {subagent_id}")
        subagent["messages_log"] = self.db.list_subagent_messages(run_id, subagent_id)
        return subagent

    def cancel_subagent(self, run_id: str, subagent_id: str) -> dict[str, Any]:
        self._require_run(run_id)
        subagent = self.db.get_subagent(subagent_id)
        if subagent is None or subagent["run_id"] != run_id:
            raise NotFoundError(f"子代理不存在: {subagent_id}")
        with self._lock:
            orch = self._orchestrators.get(run_id)
            runtime = orch.active_runtime if orch is not None else None
        if runtime is not None:
            return runtime.cancel_subagent(subagent_id)
        if subagent["status"] in {"queued", "running", "waiting"}:
            self.db.finish_subagent(
                subagent_id,
                status="cancelled",
                summary="子代理已取消",
                reply="子代理在运行前被取消。",
                files_changed=subagent.get("files_changed", []),
                artifacts=subagent.get("artifacts", []),
                turns=subagent.get("turns", 0),
                messages=[],
                error="用户取消",
            )
            self.db.add_event(
                run_id,
                "subagent_cancelled",
                f"已取消子代理 {subagent['role']}（{subagent_id}）",
                stage_id=subagent_id,
                agent=subagent_id,
            )
        return {"ok": True, "subagent_id": subagent_id, "status": "cancelled"}

    def list_workspace_files(self, run_id: str) -> list[dict[str, Any]]:
        run = self._require_run(run_id)
        ws = Workspace(run["workspace_path"])
        return ws.list_files(limit=400, max_depth=3, timeout_ms=600)

    def read_workspace_file(self, run_id: str, relative_path: str) -> dict[str, Any]:
        run = self._require_run(run_id)
        ws = Workspace(run["workspace_path"])
        try:
            return ws.read_text(relative_path, max_chars=200_000)
        except StorageError as exc:
            raise NotFoundError(str(exc)) from exc

    def get_artifact(self, artifact_id: int) -> dict[str, Any]:
        record = self.artifacts.read_by_id(artifact_id)
        if record is None:
            raise NotFoundError(f"产物不存在: {artifact_id}")
        return record

    def get_context_snapshot(self, run_id: str, step: int) -> dict[str, Any]:
        run = self._require_run(run_id)
        snap_dir = (self.settings.runs_dir / run_id / "runtime" / "llm_calls").resolve()
        llm_events = [e for e in run.get("events", []) if e.get("type") == "llm_call"]
        total_steps = len(llm_events)

        def _load_step(s: int) -> dict[str, Any] | None:
            p = snap_dir / f"{s}.json"
            if p.is_file():
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return None
            return None

        cur = _load_step(step)
        if cur is None:
            # Graceful fallback for runs created before snapshot persistence
            if 1 <= step <= total_steps:
                ev = llm_events[step - 1]
                d = ev.get("data") or {}
                cur = {
                    "step": step,
                    "ts": ev.get("ts"),
                    "agent_id": ev.get("agent") or "main-agent",
                    "agent_label": d.get("agent_label") or ev.get("agent") or "main-agent",
                    "turn": d.get("turn") or step,
                    "turn_index": d.get("turn_index") or 1,
                    "step_in_turn": d.get("step_in_turn") or d.get("turn") or step,
                    "model": run.get("model"),
                    "prompt_tokens": d.get("prompt_tokens") or 0,
                    "completion_tokens": d.get("completion_tokens") or 0,
                    "cached_tokens": d.get("cached_tokens") or 0,
                    "cache_hit_rate": d.get("cache_hit_rate") or 0.0,
                    "duration_ms": d.get("duration_ms") or 0,
                    "max_output_tokens": self.settings.max_output_tokens,
                    "total_bytes": sum((d.get("buckets") or {}).values()),
                    "buckets": d.get("buckets") or {},
                    "system_hash": "",
                    "tools_hash": "",
                    "system_messages": [],
                    "messages": [],
                    "tools": [],
                }
            else:
                raise NotFoundError(f"找不到第 {step} 步模型调用快照")

        # Find previous step of the same agent_id for accurate diff & cache attribution
        prev: dict[str, Any] | None = None
        for s in range(step - 1, 0, -1):
            cand = _load_step(s)
            if cand is not None and cand.get("agent_id") == cur.get("agent_id"):
                prev = cand
                break

        cur_msgs = cur.get("messages") or []
        prev_msgs = (prev.get("messages") or []) if prev else []
        prefix_reused = 0
        for cm, pm in zip(cur_msgs, prev_msgs, strict=False):
            if cm.get("hash") == pm.get("hash"):
                prefix_reused += 1
            else:
                break

        for idx, cm in enumerate(cur_msgs):
            cm["reused"] = idx < prefix_reused

        system_changed = bool(prev and prev.get("system_hash") != cur.get("system_hash"))
        tools_changed = bool(prev and prev.get("tools_hash") != cur.get("tools_hash"))
        prev_len = len(prev_msgs)
        cur_len = len(cur_msgs)
        prefix_fully_reused = bool(prev is not None and prev_len > 0 and prefix_reused >= prev_len)
        delta_messages = (len(cur_msgs) - len(prev_msgs)) if prev else len(cur_msgs)
        delta_tokens = (int(cur.get("prompt_tokens") or 0) - int(prev.get("prompt_tokens") or 0)) if prev else int(cur.get("prompt_tokens") or 0)
        cur_hit = float(cur.get("cache_hit_rate") or 0.0)
        prev_hit = float(prev.get("cache_hit_rate") or 0.0) if prev else None
        cur_cached = int(cur.get("cached_tokens") or 0)
        prev_cached = int(prev.get("cached_tokens") or 0) if prev else 0
        hit_drop = (prev_hit - cur_hit) if prev_hit is not None else 0.0
        cached_dropped = bool(prev_cached > 0 and cur_cached < int(prev_cached * 0.85))

        if prev is None:
            attribution = {
                "kind": "cold_start",
                "title": "本步缓存归因：首次调用冷启动",
                "detail": f"{cur.get('agent_label')} 首次调用模型 {cur.get('model')}，正在建立前缀缓存基线。",
            }
        elif (
            not tools_changed
            and prefix_fully_reused
            and prev_cached > 0
            and hit_drop >= 0.15
            and cur_cached >= int(prev_cached * 0.85)
        ):
            attribution = {
                "kind": "large_append",
                "title": "本步缓存归因：前缀命中，新增内容较多",
                "detail": (
                    f"已缓存前缀由 {prev_cached} 增至 {cur_cached} tok（KV 前缀未失效），"
                    f"因本步新增约 {max(0, delta_tokens)} tok 导致命中占比临时稀释。"
                ),
            }
        elif tools_changed or not prefix_fully_reused or (hit_drop >= 0.15 and cached_dropped):
            # A real prefix change (message rewrite/compaction/tool schema change)
            # or an externally observed cache-capacity drop both cost money and
            # belong in the cache-break bucket.  Decide the reason from hashes
            # first, not from the coarse system/tools flags: e.g. compaction can
            # also remove an old system reminder in the same operation.
            if tools_changed:
                reason = "工具声明发生变化，旧前缀缓存需要按新工具集重建。"
            elif not prefix_fully_reused:
                if delta_messages < 0 or cur_len < prev_len:
                    reason = "触发上下文压缩或历史裁剪，旧消息前缀被摘要/修剪替换，缓存需要重算。"
                elif system_changed:
                    reason = "系统提示词或旧消息前缀发生变化，导致缓存需要重算。"
                else:
                    reason = "旧消息前缀哈希发生变化，导致缓存需要重算。"
            elif system_changed:
                reason = "旧消息前缀完全复用，但网关报告的缓存命中下降（可能为缓存过期或路由切换）。"
            else:
                reason = "旧消息前缀完全复用，但网关报告的缓存命中下降（可能为缓存过期或路由切换）。"
            attribution = {
                "kind": "cache_break",
                "title": "本步缓存归因：前缀缓存回退",
                "detail": reason,
            }
        else:
            detail = (
                f"与第 {prev.get('step')} 步相比工具声明未变，旧前缀 {prefix_reused}/{prev_len} 条消息哈希完全复用；"
                f"网关命中 {prev_hit * 100:.1f}% → {cur_hit * 100:.1f}%。"
            )
            if system_changed:
                detail += "本轮另有系统消息追加（例如轮次提醒），未改变已复用的旧前缀。"
            attribution = {
                "kind": "cache_hit",
                "title": "本步缓存归因：前缀稳定命中",
                "detail": detail,
            }

        cur["total_steps"] = max(total_steps, step)
        cur["prev_step"] = prev.get("step") if prev else None
        cur["prev_hit_rate"] = prev_hit
        cur["system_changed"] = system_changed
        cur["tools_changed"] = tools_changed
        cur["prefix_reused_count"] = prefix_reused
        cur["prev_message_count"] = prev_len if prev else 0
        cur["prefix_fully_reused"] = prefix_fully_reused
        cur["delta_messages"] = delta_messages
        cur["delta_tokens"] = delta_tokens
        cur["attribution"] = attribution
        return cur

    def publish_live(self, run_id: str, payload: dict[str, Any]) -> None:
        self._live_hub.publish(run_id, payload)

    def get_live_after(self, run_id: str, after_seq: int) -> list[dict[str, Any]]:
        return self._live_hub.get_after(run_id, after_seq)

    def list_checkpoints(self, run_id: str) -> list[dict[str, Any]]:
        self._require_run(run_id)
        cp_dir = Path(self.settings.runs_dir) / run_id / "runtime" / "checkpoints"
        if not cp_dir.is_dir():
            return []
        return CheckpointManager(cp_dir).list_checkpoints()

    def rollback_checkpoint(self, run_id: str, cp_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._require_run(run_id)
            if run["status"] in {"queued", "running"} or self._is_active(run_id):
                raise ConflictError("运行进行中不能回滚文件，请先停止当前运行")
            cp_dir = Path(self.settings.runs_dir) / run_id / "runtime" / "checkpoints"
            if not cp_dir.is_dir():
                raise NotFoundError(f"找不到检查点: {cp_id}")
            try:
                res = CheckpointManager(cp_dir).rollback_to(cp_id)
            except KeyError as exc:
                raise NotFoundError(str(exc)) from exc
            self.db.add_event(
                run_id,
                "checkpoint_rolled_back",
                f"已回滚至 {cp_id}（恢复 {len(res['restored_files'])} 个，删除 {len(res['deleted_files'])} 个）",
                data=res,
            )
            return res

    def list_pending_approvals(self, run_id: str) -> list[dict[str, Any]]:
        self._require_run(run_id)
        with self._lock:
            orch = self._orchestrators.get(run_id)
            runtime = orch.active_runtime if orch is not None else None
        if runtime is None:
            return []
        return runtime.approvals.list_pending()

    def resolve_approval(self, run_id: str, approval_id: str, decision: str, *, comment: str = "") -> dict[str, Any]:
        self._require_run(run_id)
        with self._lock:
            orch = self._orchestrators.get(run_id)
            runtime = orch.active_runtime if orch is not None else None
        if runtime is None:
            raise ConflictError("当前运行已结束，无法处理审批")
        try:
            return runtime.approvals.resolve(approval_id, decision, comment=comment)
        except KeyError as exc:
            raise NotFoundError(str(exc)) from exc
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc

    # ------------------------------------------------- P1: memory / mcp / git / attachments
    def list_memories(self, *, scope: str | None = None, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        return self.db.list_memories(scope=scope, query=query, limit=limit)

    def save_memory(self, *, scope: str, content: str, category: str = "general") -> dict[str, Any]:
        try:
            return self.db.save_memory(scope=scope, content=content, category=category)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc

    def delete_memory(self, memory_id: str) -> dict[str, Any]:
        if not self.db.delete_memory(memory_id):
            raise NotFoundError(f"找不到记忆: {memory_id}")
        return {"ok": True, "deleted": memory_id}

    def list_projects(self) -> list[dict[str, Any]]:
        """List distinct real local project directories (excluding temporary run sandboxes)."""
        runs_root = self.settings.runs_dir.resolve()
        app_root = self.settings.root.resolve()
        ordered: list[Path] = [app_root]
        seen: set[Path] = {app_root}
        session_counts: dict[Path, int] = {}
        memory_counts: dict[Path, int] = {}

        for item in self.db.list_runs(limit=200):
            ws = str(item.get("workspace_path") or "").strip()
            if not ws:
                continue
            try:
                p = Path(ws).resolve()
            except (OSError, ValueError):
                continue
            if p.is_relative_to(runs_root):
                continue
            session_counts[p] = session_counts.get(p, 0) + 1
            if p not in seen:
                seen.add(p)
                ordered.append(p)

        for mem in self.db.list_memories(limit=300):
            sc = str(mem.get("scope") or "").strip()
            if not sc or sc == "global":
                continue
            try:
                p = Path(sc).resolve()
            except (OSError, ValueError):
                continue
            if p.is_relative_to(runs_root):
                continue
            memory_counts[p] = memory_counts.get(p, 0) + 1
            if p not in seen:
                seen.add(p)
                ordered.append(p)

        projects: list[dict[str, Any]] = []
        for p in ordered:
            exists = p.exists()
            has_rules = bool(load_project_rules(p)["sources"]) if exists else False
            projects.append(
                {
                    "path": str(p),
                    "name": p.name or str(p),
                    "is_default": p == app_root,
                    "exists": exists,
                    "has_rules": has_rules,
                    "has_mcp": mcp_config_path(p).is_file(),
                    "memory_count": memory_counts.get(p, 0),
                    "session_count": session_counts.get(p, 0),
                }
            )
        return projects

    def get_project_rules(self, workspace_path: str | None = None) -> dict[str, Any]:
        target = Path(workspace_path).resolve() if (workspace_path and workspace_path.strip()) else self.settings.root.resolve()
        loaded = load_project_rules(target) if target.exists() else {"sources": [], "content": ""}
        primary = target / "AGENTS.md"
        primary_content = ""
        if primary.is_file():
            try:
                primary_content = primary.read_text(encoding="utf-8", errors="replace")
            except OSError:
                primary_content = ""
        return {
            "workspace_path": str(target),
            "project_name": target.name or str(target),
            "sources": loaded["sources"],
            "content": loaded["content"],
            "primary_file": str(primary),
            "primary_content": primary_content,
        }

    def save_project_rules(
        self,
        *,
        workspace_path: str | None = None,
        content: str = "",
        filename: str = "AGENTS.md",
    ) -> dict[str, Any]:
        allowed = {"AGENTS.md", "CLAUDE.md", ".cursorrules", ".multijagent/rules/project.md"}
        if filename not in allowed:
            raise ServiceError(f"不支持的规则文件名: {filename}")
        target = Path(workspace_path).resolve() if (workspace_path and workspace_path.strip()) else self.settings.root.resolve()
        target.mkdir(parents=True, exist_ok=True)
        out_file = (target / filename).resolve()
        if not out_file.is_relative_to(target):
            raise ServiceError("规则文件路径越界")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(content, encoding="utf-8")
        return self.get_project_rules(str(target))

    def _format_mcp_entry(
        self,
        name: str,
        spec: dict[str, Any],
        *,
        scope: str,
        scope_path: Path,
        probe: bool = False,
    ) -> dict[str, Any]:
        transport = "http" if spec.get("url") else "stdio"
        auth_meta = extract_auth_meta(spec) if transport == "http" else {
            "auth_type": "none",
            "auth_header_name": "",
            "has_auth": False,
            "masked_auth": "",
            "headers_keys": [],
        }
        disabled = bool(spec.get("disabled", False))
        item: dict[str, Any] = {
            "name": name,
            "scope": scope,
            "scope_path": str(scope_path),
            "scope_name": "全局" if scope == "global" else (scope_path.name or str(scope_path)),
            "transport": transport,
            "url": str(spec.get("url") or ""),
            "command": str(spec.get("command") or ""),
            "args": [str(a) for a in (spec.get("args") or [])],
            "env_keys": sorted(str(k) for k in (spec.get("env") or {})) if isinstance(spec.get("env"), dict) else [],
            "disabled": disabled,
            "connected": None,
            "tool_count": 0,
            "tools": [],
            "latency_ms": None,
            "error": None,
            **auth_meta,
        }
        if probe and not disabled:
            res = test_mcp_server_spec(name, spec, scope_path)
            item["connected"] = res["connected"]
            item["tool_count"] = res["tool_count"]
            item["tools"] = [t["name"] for t in res["tools"]]
            item["latency_ms"] = res["latency_ms"]
            item["error"] = res["error"]
        return item

    def list_mcp_servers(self, workspace_path: str | None = None, *, probe: bool = False) -> list[dict[str, Any]]:
        app_root = self.settings.root.resolve()
        rows: list[dict[str, Any]] = []
        for name, spec in load_raw_mcp_entries(app_root).items():
            rows.append(self._format_mcp_entry(name, spec, scope="global", scope_path=app_root, probe=probe))
        if workspace_path and workspace_path.strip():
            ws = Path(workspace_path).resolve()
            if ws != app_root:
                for name, spec in load_raw_mcp_entries(ws).items():
                    rows.append(self._format_mcp_entry(name, spec, scope="project", scope_path=ws, probe=probe))
        return rows

    def save_mcp_server(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ServiceError("MCP 服务名称不能为空")
        scope = str(payload.get("scope") or "global").strip().lower()
        if scope not in {"global", "project"}:
            raise ServiceError("scope 必须为 global 或 project")
        if scope == "global":
            base_dir = self.settings.root.resolve()
        else:
            ws = str(payload.get("workspace_path") or "").strip()
            if not ws:
                raise ServiceError("项目级 MCP 必须指定项目目录")
            base_dir = Path(ws).resolve()
        existing = load_raw_mcp_entries(base_dir).get(name)
        try:
            spec = normalize_mcp_spec(payload, existing=existing)
            saved = save_mcp_server_config(base_dir, name, spec)
        except ValueError as exc:
            raise ServiceError(str(exc)) from exc
        return self._format_mcp_entry(name, saved, scope=scope, scope_path=base_dir, probe=False)

    def delete_mcp_server(self, name: str, *, scope: str = "global", workspace_path: str | None = None) -> dict[str, Any]:
        base_dir = self.settings.root.resolve() if scope == "global" else Path(workspace_path or self.settings.root).resolve()
        if not delete_mcp_server_config(base_dir, name):
            raise NotFoundError(f"找不到 MCP 服务: {name}")
        return {"ok": True, "deleted": name, "scope": scope}

    def test_mcp_server(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "mcp-probe").strip() or "mcp-probe"
        scope = str(payload.get("scope") or "global").strip().lower()
        ws = str(payload.get("workspace_path") or "").strip()
        base_dir = self.settings.root.resolve() if scope == "global" or not ws else Path(ws).resolve()
        existing = load_raw_mcp_entries(base_dir).get(name)
        if not payload.get("url") and not payload.get("command") and existing is not None:
            spec = existing
        else:
            try:
                spec = normalize_mcp_spec(payload, existing=existing)
            except ValueError as exc:
                return {
                    "ok": False,
                    "connected": False,
                    "name": name,
                    "transport": str(payload.get("transport") or "http"),
                    "latency_ms": 0,
                    "tool_count": 0,
                    "tools": [],
                    "error": str(exc),
                }
        return test_mcp_server_spec(name, spec, base_dir)

    def get_run_git_info(self, run_id: str) -> dict[str, Any]:
        run = self._require_run(run_id)
        workspace = Path(run["workspace_path"]).resolve()
        runs_root = self.settings.runs_dir.resolve()
        # Auto-created run workspaces live under the control-plane repo's gitignored
        # runs/ directory.  Without this boundary check git_status_and_diff() walks
        # up to Multi-JAgent's own .git and reports "main" for a plain writing task
        # that never touched Git (the files themselves are ignored).  Keep real
        # repositories passed explicitly as workspace_path working as before.
        if workspace.is_relative_to(runs_root) and not (workspace / ".git").exists():
            return {
                "is_git_repo": False,
                "branch": "",
                "head": "",
                "clean": True,
                "changed_files": [],
                "stat": "",
                "diff": "",
                "diff_truncated": False,
            }
        return git_status_and_diff(workspace)

    def get_run_rules(self, run_id: str) -> dict[str, Any]:
        run = self._require_run(run_id)
        return load_project_rules(run["workspace_path"])

    # ------------------------------------------------- P2: analytics / users / evals
    def get_usage_analytics(self) -> dict[str, Any]:
        data = self.db.get_usage_analytics()
        data["sandbox"] = sandbox_status(self.settings)
        data["harness"] = AgentHarness.policy_summary()
        return data

    @property
    def user_service(self) -> Any:
        """懒加载用户模块服务（P3），复用同一个 ``Database`` 实例与连接策略。"""
        cached = getattr(self, "_user_service", None)
        if cached is None:
            from .users.service import UserService

            cached = UserService(self.settings, self.db)
            self._user_service = cached
        return cached

    def list_users(self) -> list[dict[str, Any]]:
        return self.db.list_users()

    def create_user(
        self,
        *,
        username: str,
        password: str,
        role: str = "member",
        department: str = "研发部",
    ) -> dict[str, Any]:
        try:
            return self.db.create_user(username=username, password=password, role=role, department=department)
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"创建用户失败: {exc}") from exc

    def run_eval_suite(self, suite: str = "default") -> dict[str, Any]:
        runner = EvalRunner(self)
        return runner.run_suite(suite=suite)

    def list_eval_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.db.list_eval_runs(limit=limit)

    def list_eval_cases(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.db.list_eval_cases(limit=limit)

    def collect_failed_eval_cases(self, limit: int = 50) -> dict[str, Any]:
        return self.db.collect_failed_runs_as_eval_cases(limit=limit)

    def delete_eval_case(self, case_id: str) -> dict[str, Any]:
        if not self.db.delete_eval_case(case_id):
            raise NotFoundError(f"找不到评测用例: {case_id}")
        return {"ok": True, "deleted": case_id}

    def save_attachment(self, *, filename: str, content_base64: str, mime_type: str = "") -> dict[str, Any]:
        raw_b64 = (content_base64 or "").strip()
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ServiceError(f"附件 Base64 解码失败: {exc}") from exc
        if len(raw_bytes) > 8 * 1024 * 1024:
            raise ServiceError("单个附件不能超过 8 MB")
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename or "upload.bin").name).strip("._") or "upload.bin"
        att_id = f"att-{uuid.uuid4().hex[:10]}"
        uploads_dir = (self.settings.data_dir / "uploads").resolve()
        uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = uploads_dir / f"{att_id}_{safe_name}"
        dest.write_bytes(raw_bytes)

        guessed = mime_type.strip() or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        is_image = guessed.startswith("image/")
        is_text = (not is_image) and (b"\x00" not in raw_bytes[:4096])
        text_preview = raw_bytes.decode("utf-8", errors="replace")[:12_000] if is_text else ""
        kind = "image" if is_image else ("text" if is_text else "binary")
        meta = {
            "id": att_id,
            "name": safe_name,
            "mime_type": guessed,
            "size": len(raw_bytes),
            "kind": kind,
            "path": str(dest),
            "text_preview": text_preview,
        }
        (uploads_dir / f"{att_id}.meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return meta

    def format_attachments_note(self, attachment_ids: list[str]) -> str:
        if not attachment_ids:
            return ""
        uploads_dir = (self.settings.data_dir / "uploads").resolve()
        blocks: list[str] = []
        for aid in attachment_ids[:8]:
            meta_file = uploads_dir / f"{re.sub(r'[^A-Za-z0-9_-]', '', aid)}.meta.json"
            if not meta_file.is_file():
                continue
            try:
                m = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if m.get("kind") == "text" and m.get("text_preview"):
                blocks.append(f"### 附件 `{m['name']}` ({m['size']} B, 本地路径: `{m['path']}`)\n```\n{m['text_preview']}\n```")
            else:
                blocks.append(f"### 附件 `{m['name']}` ({m['mime_type']}, {m['size']} B, 本地路径: `{m['path']}`)")
        return ("\n\n【用户附加文件】\n" + "\n\n".join(blocks)) if blocks else ""

    def load_image_attachments(self, attachment_ids: list[str]) -> list[dict[str, str]]:
        if not attachment_ids:
            return []
        uploads_dir = (self.settings.data_dir / "uploads").resolve()
        images: list[dict[str, str]] = []
        for aid in attachment_ids[:4]:
            meta_file = uploads_dir / f"{re.sub(r'[^A-Za-z0-9_-]', '', aid)}.meta.json"
            if not meta_file.is_file():
                continue
            try:
                m = json.loads(meta_file.read_text(encoding="utf-8"))
                if m.get("kind") != "image":
                    continue
                img_path = Path(str(m.get("path") or ""))
                if not img_path.is_file() or img_path.stat().st_size > 4 * 1024 * 1024:
                    continue
                b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                mime = str(m.get("mime_type") or "image/png")
                images.append({"name": str(m.get("name") or "image.png"), "mime_type": mime, "data_url": f"data:{mime};base64,{b64}"})
            except (OSError, ValueError):
                continue
        return images

    def update_runtime_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        overrides: dict[str, Any] = {}
        if "planner_model" in updates and updates["planner_model"] is not None:
            overrides["planner_model"] = str(updates["planner_model"]).strip()
        if "fast_model" in updates and updates["fast_model"] is not None:
            overrides["fast_model"] = str(updates["fast_model"]).strip()
        if "max_cost_usd" in updates and updates["max_cost_usd"] is not None:
            overrides["max_cost_usd"] = max(0.0, float(updates["max_cost_usd"]))
        if "require_approval" in updates and updates["require_approval"] is not None:
            overrides["require_approval"] = bool(updates["require_approval"])
        if "allow_shell" in updates and updates["allow_shell"] is not None:
            overrides["allow_shell"] = bool(updates["allow_shell"])
        if "sandbox_mode" in updates and updates["sandbox_mode"] is not None:
            mode = str(updates["sandbox_mode"]).strip().lower()
            if mode not in {"process", "docker"}:
                raise ServiceError("sandbox_mode 仅支持 process 或 docker")
            overrides["sandbox_mode"] = mode
        if "allowed_domains" in updates and updates["allowed_domains"] is not None:
            raw_domains = updates["allowed_domains"]
            if isinstance(raw_domains, str):
                overrides["allowed_domains"] = tuple(d.strip().lower() for d in raw_domains.split(",") if d.strip())
            elif isinstance(raw_domains, list):
                overrides["allowed_domains"] = tuple(str(d).strip().lower() for d in raw_domains if str(d).strip())
        if overrides:
            self.settings = self.settings.with_overrides(**overrides)
        return self.settings.public_dict()

    def stop_run(self, run_id: str) -> dict[str, Any]:
        self._require_run(run_id)
        record = self.deployment_manager.stop(run_id)
        if record is None:
            raise NotFoundError("该运行没有正在托管的本地部署")
        return record

    def wait_for_thread(self, run_id: str, timeout: float | None = None) -> dict[str, Any] | None:
        thread = self._threads.get(run_id)
        if thread is not None:
            thread.join(timeout)
        return self.db.get_run(run_id)

    def _require_run(self, run_id: str) -> dict[str, Any]:
        run = self.db.get_run(run_id)
        if run is None:
            raise NotFoundError(f"运行不存在: {run_id}")
        return run

    # --------------------------------------------------------------- execution
    def _is_active(self, run_id: str) -> bool:
        thread = self._threads.get(run_id)
        return bool(thread is not None and thread.is_alive())

    def _acquire_run_slot_sync(self) -> None:
        """Admission for the synchronous (background=False) path: wait, then fail loudly."""
        slots = getattr(self, "_run_slots", None)
        if slots is None:
            return
        timeout = float(getattr(self.settings, "run_queue_timeout_seconds", 30) or 30)
        if slots.acquire(timeout=max(0.0, timeout)):
            return
        max_runs = max(1, int(getattr(self.settings, "max_concurrent_runs", 4) or 4))
        raise ServiceError(
            f"并发执行槽位已满（上限 {max_runs}），等待 {int(timeout)} 秒仍未获得槽位；"
            "请稍后重试，或改用后台模式排队执行。"
        )

    def _release_run_slot(self) -> None:
        """Release one global execution slot and let the next queued run start."""
        slots = getattr(self, "_run_slots", None)
        if slots is None:
            return
        try:
            slots.release()
        except ValueError:
            pass
        self._drain_pending()

    def _drop_pending_run(self, run_id: str) -> bool:
        """Remove a run that is still waiting for a slot (called from cancel paths)."""
        pending = getattr(self, "_pending_runs", None)
        if pending is None:
            return False
        removed = False
        with self._lock:
            kept: deque[tuple[str, dict[str, Any]]] = deque()
            for item in pending:
                if item[0] == run_id:
                    removed = True
                    continue
                kept.append(item)
            self._pending_runs = kept
        return removed

    def inc_sse_connections(self) -> int:
        """Track live SSE subscribers for the /api/metrics gauge (process-local)."""
        with self._lock:
            self._sse_connections = int(getattr(self, "_sse_connections", 0)) + 1
            return self._sse_connections

    def dec_sse_connections(self) -> int:
        """Release one SSE subscriber slot (never goes negative)."""
        with self._lock:
            self._sse_connections = max(0, int(getattr(self, "_sse_connections", 0)) - 1)
            return self._sse_connections

    def pending_run_ids(self) -> list[str]:
        """Run IDs currently waiting for a global execution slot (oldest first)."""
        pending = getattr(self, "_pending_runs", None)
        if pending is None:
            return []
        with self._lock:
            return [item[0] for item in pending]

    def _drain_pending(self) -> None:
        """Start as many queued runs as free slots allow."""
        slots = getattr(self, "_run_slots", None)
        pending = getattr(self, "_pending_runs", None)
        if slots is None or pending is None:
            return
        with self._lock:
            while pending:
                if not slots.acquire(blocking=False):
                    break
                pending_run_id, kwargs = pending.popleft()
                try:
                    self._start_thread(pending_run_id, **kwargs)
                except Exception:  # noqa: BLE001
                    slots.release()

    def _spawn(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        """Admit a background run: start it now if a global slot is free, else queue it."""
        # OBS-04: trace id 必须在**调用方线程**（请求线程）里固化后随 kwargs 带进后台
        # 线程；排队后由 _drain_pending 从 worker 线程启动时也能拿到同一个 trace。
        resolved_trace_id = trace_id or tracing.ensure_trace_id()
        kwargs: dict[str, Any] = {
            "resume": resume,
            "event_sink": event_sink,
            "note": note,
            "followup": followup,
            "image_attachments": image_attachments,
            "trace_id": resolved_trace_id,
        }
        slots = getattr(self, "_run_slots", None)
        pending = getattr(self, "_pending_runs", None)
        if slots is None or pending is None:
            # Defensive: a service built without __init__ runs unpaced.
            self._start_thread(run_id, **kwargs)
            return
        with self._lock:
            if slots.acquire(blocking=False):
                self._start_thread(run_id, **kwargs)
                return
            pending.append((run_id, kwargs))
            position = len(pending)
        event: dict[str, Any] | None = None
        try:
            max_runs = max(1, int(getattr(self.settings, "max_concurrent_runs", 4) or 4))
            event = self.db.add_event(
                run_id,
                "run_queued_for_slot",
                "已并发达上限，排队等待执行槽位。",
                data={"position": position, "max_concurrent_runs": max_runs},
                trace_id=resolved_trace_id,
            )
        except Exception:  # noqa: BLE001
            event = None
        if event_sink is not None and event is not None:
            try:
                event_sink(event)
            except Exception:  # noqa: BLE001
                pass

    def _start_thread(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        def target() -> None:
            # OBS-04: 裸 threading.Thread 不会继承 contextvars，必须显式进入 trace
            # 上下文；否则后台线程里 db.add_event 记的事件会丢 trace_id。
            # 线程内再派生的工作（子代理工具调用等）处于同一上下文，天然可继承。
            with tracing.trace_context(trace_id):
                try:
                    self._execute_guarded(
                        run_id,
                        resume=resume,
                        event_sink=event_sink,
                        note=note,
                        followup=followup,
                        image_attachments=image_attachments,
                        trace_id=trace_id,
                    )
                finally:
                    with self._lock:
                        current = self._threads.get(run_id)
                        if current is threading.current_thread():
                            self._threads.pop(run_id, None)
                    self._release_run_slot()

        thread = threading.Thread(target=target, name=f"multi-jagent-{run_id}", daemon=True)
        with self._lock:
            self.db.set_worker_pid(run_id, os.getpid())
            self._threads[run_id] = thread
        thread.start()

    def _execute_guarded(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
        trace_id: str | None = None,
    ) -> None:
        """OBS-04: 任何执行路径（后台线程 / background=False 同步）都先绑定 run 级 trace。

        ``trace_id=None`` 时复用调用方线程已绑定的 trace（HTTP 请求线程由中间件绑定），
        没有则新建，保证整个 run 期间 ``db.add_event`` 记到的事件带同一个 trace_id。
        """
        with tracing.trace_context(trace_id):
            self._execute_guarded_inner(
                run_id,
                resume=resume,
                event_sink=event_sink,
                note=note,
                followup=followup,
                image_attachments=image_attachments,
            )

    def _execute_guarded_inner(
        self,
        run_id: str,
        *,
        resume: bool,
        event_sink: EventSink | None,
        note: str = "",
        followup: str = "",
        image_attachments: list[dict[str, str]] | None = None,
    ) -> None:
        try:
            sub_orch = SubAgentOrchestrator(
                self.settings,
                self.db,
                self.artifacts,
                test_runner=self.test_runner,
                deployment_manager=self.deployment_manager,
                event_sink=event_sink,
                live_sink=lambda payload: self.publish_live(run_id, payload),
            )
            with self._lock:
                self._orchestrators[run_id] = sub_orch
            try:
                sub_orch.run(
                    run_id,
                    resume=resume,
                    resume_note=note,
                    followup_message=followup,
                    image_attachments=image_attachments,
                )
            finally:
                with self._lock:
                    self._orchestrators.pop(run_id, None)
                self._live_hub.clear(run_id)
        except Exception as exc:  # noqa: BLE001
            run = self.db.get_run(run_id)
            if run is not None and run["status"] not in {"completed", "failed"}:
                message = f"编排器异常：{type(exc).__name__}: {exc}"[:2000]
                try:
                    self.db.finish_run(run_id, "failed", error=message)
                    event = self.db.add_event(run_id, "run_failed", f"运行失败：{message}")
                    if event_sink is not None:
                        try:
                            event_sink(event)
                        except Exception:  # noqa: BLE001
                            pass
                except Exception:  # noqa: BLE001
                    pass

    # ------------------------------------------------------------------- views
    def meta(self) -> dict[str, Any]:
        return {
            "app": "Multi-JAgent",
            "version": __version__,
            "provider": self.settings.public_dict(),
            "subagent_profiles": [profile.to_public_dict() for profile in BUILTIN_PROFILES.values()],
            "starter_goals": STARTER_GOALS,
            "stats": self.public_stats(),
            "harness": AgentHarness.policy_summary(),
        }

    def public_stats(self) -> dict[str, Any]:
        runs = self.db.list_runs(limit=1000)
        total = len(runs)
        completed = sum(1 for run in runs if run["status"] == "completed")
        failed = sum(1 for run in runs if run["status"] == "failed")
        artifacts = sum(int(run.get("artifact_count") or 0) for run in runs)
        subagents = sum(int(run.get("subagent_count") or 0) for run in runs)
        return {
            "runs": total,
            "completed": completed,
            "failed": failed,
            "active": sum(1 for run in runs if run["status"] in {"queued", "running"}),
            "success_rate": round(completed / total * 100, 1) if total else 0.0,
            "artifacts": artifacts,
            "subagents": subagents,
            "input_tokens": sum(int(run.get("input_tokens") or 0) for run in runs),
            "output_tokens": sum(int(run.get("output_tokens") or 0) for run in runs),
        }

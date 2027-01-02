"""Application service used by the CLI and the dashboard API."""

from __future__ import annotations

import threading
import uuid
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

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


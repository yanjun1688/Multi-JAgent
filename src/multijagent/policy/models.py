"""三态（``allow`` / ``ask`` / ``deny``）命令与工具调用策略引擎。

设计要点（严格遵循 Sprint 1 契约）：

* **全量评估、统一收口**：把每一条命中的规则都收集起来，再按
  ``deny > ask > allow`` 取最优（同时保留 ``all_hits`` 供事件与指标使用）。
* **只按结构化语义匹配**：每段命令只匹配「可执行文件 basename（去扩展名）+
  子命令 + 旗标 + path-like 直接参数」，因此参数里的引号文本
  （如 ``grep "pip install" README.md``）永不命中。
* **fail-safe**：任何内部异常都返回 ``ask`` + ``POLICY-ERROR``（fail-closed）。
* **文件层不可降级内置 deny**：``permissions.json`` 只能把 ``ask`` 降为
  ``allow`` 或把 ``allow``/``ask`` 升为 ``deny``，永远不能降级内置 ``deny``。

零第三方依赖，仅使用标准库。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Decision = Literal["allow", "ask", "deny"]
Severity = Literal["low", "medium", "high", "critical"]

#: 数值越大越优先。
DECISION_PRIORITY: dict[str, int] = {"allow": 0, "ask": 1, "deny": 2}
_SEVERITY_RANK: dict[str, int] = {"low": 0, "medium": 1, "high": 2, "critical": 3}

POLICY_VERSION = "1.0.0"
EVENT_TYPE_POLICY_DECISION = "policy_decision"

PERMISSIONS_FILENAME = "permissions.json"
PERMISSIONS_VERSION = 1

_MAX_PREVIEW = 300
_MAX_WRAPPER_DEPTH = 8
_MAX_INLINE_DEPTH = 1


# --------------------------------------------------------------------------- #
# 1. 数据类型
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PolicyHit:
    """单条规则的命中记录。``all_hits`` 里放的就是它。"""

    rule_id: str
    decision: Decision
    reason: str
    severity: Severity = "medium"
    matched_segment: str = ""
    matched_executable: str = ""
    source: str = "builtin"


@dataclass(frozen=True)
class PolicyDecision:
    """策略引擎的最终判定。所有公开入口都返回它。"""

    decision: Decision = "allow"
    rule_id: str = ""
    reason: str = ""
    preview: str = ""
    severity: Severity = "low"
    matched_segment: str = ""
    matched_executable: str = ""
    all_hits: tuple[PolicyHit, ...] = ()

    @property
    def is_deny(self) -> bool:
        return self.decision == "deny"

    @property
    def is_ask(self) -> bool:
        return self.decision == "ask"

    @property
    def is_allow(self) -> bool:
        return self.decision == "allow"

    def hit_rule_ids(self) -> tuple[str, ...]:
        """去重后的命中 rule_id（保持出现顺序）。"""
        seen: list[str] = []
        for hit in self.all_hits:
            if hit.rule_id not in seen:
                seen.append(hit.rule_id)
        return tuple(seen)

    def to_event_data(self, *, tool: str = "", agent_id: str = "") -> dict[str, Any]:
        """事件 data 契约（``policy_decision`` 事件）。"""
        return {
            "rule_id": self.rule_id,
            "decision": self.decision,
            "reason": self.reason,
            "preview": self.preview,
            "severity": self.severity,
            "matched_segment": self.matched_segment,
            "matched_executable": self.matched_executable,
            "all_hits": list(self.hit_rule_ids()),
            "tool": tool,
            "agent_id": agent_id,
        }


@dataclass(frozen=True)
class PolicyRule:
    """声明式规则。builtin 表与 ``permissions.json`` 共用同一结构。"""

    rule_id: str
    decision: Decision
    reason: str
    severity: Severity = "medium"
    executables: tuple[str, ...] = ()
    executable_pattern: str = ""
    subcommands: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    arg_pattern: str = ""
    tool: str = ""
    source: str = "builtin"


@dataclass(frozen=True)
class _Segment:
    """一段（已被切分 + 剥离 wrapper）的结构化表示。"""

    raw: str
    tokens: tuple[str, ...]
    exe: str
    args: tuple[str, ...]
    subcommand: str
    flags: tuple[str, ...]
    path_args: tuple[str, ...]


# --------------------------------------------------------------------------- #

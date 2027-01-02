"""Rule composition, override application, and command / tool-call evaluation."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .lexer import _build_segment, split_segments
from .models import (
    _MAX_INLINE_DEPTH,
    _MAX_PREVIEW,
    _SEVERITY_RANK,
    DECISION_PRIORITY,
    Decision,
    PolicyDecision,
    PolicyHit,
    PolicyRule,
    _Segment,
)
from .rules import (
    _BUILTIN_RULES,
    _EXFIL_PATH_RE,
    _EXFIL_SINKS,
    _FORK_BOMB_RE,
    _PS_DOWNLOADERS,
    _PS_IEX,
    _SHELL_RECEIVERS,
    _matches_sensitive_path,
    matches,
)
from .store import PermissionSet, _permissions_disabled, load_permissions


# 9. 规则装配与优先级覆盖
# --------------------------------------------------------------------------- #
def _compose_rules(perms: PermissionSet) -> tuple[PolicyRule, ...]:
    """``builtin_rules() + user_rules + project_rules``（不读盘，复用已加载的权限集）。"""
    if not perms.rules:
        return _BUILTIN_RULES
    # user 规则的 source 是 "user"，project 是 "project"；保持 user 在前、project 在后。
    ordered = sorted(perms.rules, key=lambda rule: 0 if rule.source == "user" else 1)
    return _BUILTIN_RULES + tuple(ordered)


def load_rules(
    workspace_root: str | Path | None = None,
    *,
    include_permissions: bool = True,
) -> tuple[PolicyRule, ...]:
    """``builtin_rules() + project_rules + user_rules`` 的顺序。"""
    if not include_permissions or _permissions_disabled():
        return _BUILTIN_RULES
    return _compose_rules(load_permissions(workspace_root))


def _apply_overrides(builtin_decision: Decision, rule_id: str, perms: PermissionSet) -> Decision:
    """``permissions.json`` 的判定覆盖（内置 deny 永不可降级）。"""
    if rule_id in perms.deny:
        return "deny"
    if builtin_decision == "deny":
        return "deny"
    if rule_id in perms.ask:
        return "ask"
    if rule_id in perms.allow:
        return "allow"
    # 走到这里 builtin_decision 一定不是 deny（上面已短路），所以文件规则可以任意改判。
    for rule in perms.rules:
        if rule.rule_id == rule_id:
            return rule.decision
    return builtin_decision


def _find_rule(rules: tuple[PolicyRule, ...], rule_id: str) -> PolicyRule | None:
    for rule in rules:
        if rule.rule_id == rule_id and rule.source == "builtin":
            return rule
    for rule in rules:
        if rule.rule_id == rule_id:
            return rule
    return None


def _make_hit(
    rule: PolicyRule,
    perms: PermissionSet,
    *,
    matched_segment: str = "",
    matched_executable: str = "",
) -> PolicyHit:
    return PolicyHit(
        rule_id=rule.rule_id,
        decision=_apply_overrides(rule.decision, rule.rule_id, perms),
        reason=rule.reason,
        severity=rule.severity,
        matched_segment=str(matched_segment or "")[: _MAX_PREVIEW],
        matched_executable=matched_executable,
        source=rule.source,
    )


# --------------------------------------------------------------------------- #
# 10. 求值
# --------------------------------------------------------------------------- #
def _finalize(hits: list[PolicyHit], *, preview: str) -> PolicyDecision:
    if not hits:
        return PolicyDecision(
            decision="allow",
            reason="未命中任何策略规则",
            preview=preview,
            severity="low",
        )
    ranked = sorted(
        enumerate(hits),
        key=lambda pair: (
            -DECISION_PRIORITY.get(pair[1].decision, 0),
            -_SEVERITY_RANK.get(pair[1].severity, 0),
            pair[0],
        ),
    )
    best = ranked[0][1]
    return PolicyDecision(
        decision=best.decision,
        rule_id=best.rule_id,
        reason=best.reason,
        preview=preview,
        severity=best.severity,
        matched_segment=best.matched_segment,
        matched_executable=best.matched_executable,
        all_hits=tuple(hits),
    )


def _inline_payload(seg: _Segment) -> str:
    """取 PowerShell/cmd 的 ``-Command`` / ``-c`` / ``/c`` / ``/k`` 后的实参。"""
    names = {"-command", "-c", "/c", "/k", "-encodedcommand", "-enc", "-e"}
    for idx, tok in enumerate(seg.args):
        if str(tok).lower() in names:
            rest = [item for item in seg.args[idx + 1 :] if item]
            return " ".join(rest).strip()
    return ""


def _pipeline_hits(
    lhs: _Segment,
    rhs: _Segment,
    rules: tuple[PolicyRule, ...],
    perms: PermissionSet,
) -> list[PolicyHit]:
    hits: list[PolicyHit] = []
    pipe_rule = _find_rule(rules, "HRN-PIPE-TO-SHELL")
    if pipe_rule is not None and not pipe_rule.tool:
        downloader = lhs.exe in {"curl", "wget"}
        if (downloader and rhs.exe in _SHELL_RECEIVERS) or (
            lhs.exe in _PS_DOWNLOADERS and rhs.exe in _PS_IEX
        ):
            hits.append(_make_hit(pipe_rule, perms, matched_segment=lhs.raw, matched_executable=lhs.exe))
    exfil_rule = _find_rule(rules, "HRN-EXFILTRATION")
    if (
        exfil_rule is not None
        and not exfil_rule.tool
        and rhs.exe in _EXFIL_SINKS
        and any(_EXFIL_PATH_RE.search(pa) for pa in lhs.path_args)
    ):
        hits.append(_make_hit(exfil_rule, perms, matched_segment=lhs.raw, matched_executable=lhs.exe))
    return hits


def _collect_hits(
    raw: str,
    rules: tuple[PolicyRule, ...],
    perms: PermissionSet,
    *,
    depth: int = 0,
) -> list[PolicyHit]:
    hits: list[PolicyHit] = []

    # 阶段 0：整串规则（仅 CMD-FORK-BOMB，因为切段会破坏它的语义）
    if _FORK_BOMB_RE.search(raw):
        fork_rule = _find_rule(rules, "CMD-FORK-BOMB")
        if fork_rule is not None and not fork_rule.tool:
            hits.append(_make_hit(fork_rule, perms, matched_segment=raw, matched_executable=""))

    # 阶段 1：逐段逐规则（全量评估，不短路）
    segments: list[_Segment] = []
    for chunk in split_segments(raw):
        seg = _build_segment(chunk)
        if seg is not None:
            segments.append(seg)
    for seg in segments:
        if not seg.exe:
            continue
        for rule in rules:
            if rule.tool:
                continue
            if not matches(rule, seg):
                continue
            hits.append(_make_hit(rule, perms, matched_segment=seg.raw, matched_executable=seg.exe))
            if rule.rule_id == "CMD-SHELL-INLINE" and rule.source == "builtin" and depth < _MAX_INLINE_DEPTH:
                inner = _inline_payload(seg)
                if inner:
                    hits.extend(_collect_hits(inner, rules, perms, depth=depth + 1))

    # 阶段 2：跨段管道规则（HRN-PIPE-TO-SHELL / HRN-EXFILTRATION）
    for i in range(len(segments) - 1):
        if not segments[i].exe or not segments[i + 1].exe:
            continue
        hits.extend(_pipeline_hits(segments[i], segments[i + 1], rules, perms))
    return hits


def iter_hits(command: str, *, extra_rules: tuple[PolicyRule, ...] = ()) -> list[PolicyHit]:
    """返回命令的全部命中（内置 + ``extra_rules``），不做排序。"""
    raw = str(command or "")
    rules = _BUILTIN_RULES + tuple(extra_rules)
    return _collect_hits(raw, rules, PermissionSet(), depth=0)


def evaluate_command(
    command: str,
    *,
    workspace_root: str | Path | None = None,
    permission_mode: str = "workspace_write",
    include_permissions: bool = True,
) -> PolicyDecision:
    """三态求值：全量收集命中 → ``deny > ask > allow``。异常 fail-safe 到 ask。"""
    raw = str(command or "")
    preview = raw.strip()[: _MAX_PREVIEW]
    _ = permission_mode  # 硬性安全规则在所有权限模式下都生效
    try:
        # 一次求值只读一遍 permissions.json：权限集复用给规则装配与优先级覆盖。
        perms = load_permissions(workspace_root) if include_permissions else PermissionSet()
        rules = _compose_rules(perms)
        hits = _collect_hits(raw, rules, perms, depth=0)
        return _finalize(hits, preview=preview)
    except Exception as exc:  # noqa: BLE001 - fail-safe（fail-closed）
        return PolicyDecision(
            decision="ask",
            rule_id="POLICY-ERROR",
            reason=f"策略引擎内部错误，转人工确认：{exc}",
            preview=preview,
            severity="high",
        )


_TOOL_PATH_TOOLS = frozenset({"read_file", "write_file", "edit_file", "delete_file"})


def _resolve_tool_path(raw_path: str, workspace_root: str | Path | None) -> Path | None:
    text = str(raw_path or "").strip()
    if not text:
        return None
    try:
        candidate = Path(text).expanduser()
        if not candidate.is_absolute() and workspace_root is not None:
            candidate = Path(workspace_root) / candidate
        return candidate.resolve()
    except (OSError, ValueError, RuntimeError):
        return None


def _collect_tool_hits(
    tool_name: str,
    args: Mapping[str, Any],
    rules: tuple[PolicyRule, ...],
    perms: PermissionSet,
    *,
    workspace_root: str | Path | None,
) -> list[PolicyHit]:
    hits: list[PolicyHit] = []
    raw_path = str(args.get("path") or "")
    root_resolved: Path | None = None
    if workspace_root is not None:
        try:
            root_resolved = Path(workspace_root).expanduser().resolve()
        except (OSError, ValueError, RuntimeError):
            root_resolved = None

    sensitive_rule = _find_rule(rules, "HRN-SENSITIVE-PATH")
    if (
        sensitive_rule is not None
        and tool_name in _TOOL_PATH_TOOLS
        and raw_path
        and _matches_sensitive_path(raw_path)
    ):
        hits.append(_make_hit(sensitive_rule, perms, matched_segment=raw_path, matched_executable=""))

    if tool_name == "delete_file":
        resolved = _resolve_tool_path(raw_path, workspace_root)
        is_root = bool(resolved is not None and root_resolved is not None and resolved == root_resolved)
        if is_root:
            hits.append(
                PolicyHit(
                    rule_id="HRN-DELETE-ROOT",
                    decision="deny",
                    reason="禁止删除工作区根目录本身",
                    severity="critical",
                    matched_segment=raw_path[: _MAX_PREVIEW],
                    matched_executable="",
                    source="builtin",
                )
            )
        else:
            hits.append(
                PolicyHit(
                    rule_id="TOOL-DELETE-FILE",
                    decision=_apply_overrides("ask", "TOOL-DELETE-FILE", perms),
                    reason="删除文件操作需人工确认",
                    severity="medium",
                    matched_segment=raw_path[: _MAX_PREVIEW],
                    matched_executable="",
                    source="builtin",
                )
            )

    if tool_name in {"write_file", "edit_file"} and root_resolved is not None and raw_path:
        resolved = _resolve_tool_path(raw_path, workspace_root)
        if resolved is not None and not resolved.is_relative_to(root_resolved):
            hits.append(
                PolicyHit(
                    rule_id="TOOL-OUTSIDE-WORKSPACE-WRITE",
                    decision=_apply_overrides("ask", "TOOL-OUTSIDE-WORKSPACE-WRITE", perms),
                    reason="写入工作区外部文件需人工确认",
                    severity="medium",
                    matched_segment=raw_path[: _MAX_PREVIEW],
                    matched_executable="",
                    source="builtin",
                )
            )
    return hits


def evaluate_tool_call(
    tool_name: str,
    args: Mapping[str, Any],
    *,
    workspace_root: str | Path | None = None,
    permission_mode: str = "workspace_write",
    include_permissions: bool = True,
) -> PolicyDecision:
    """工具调用求值（``run_command`` 走命令引擎；``delete_file``/越界写/敏感路径走 tool 规则）。"""
    name = str(tool_name or "")
    mapping: Mapping[str, Any] = args if isinstance(args, Mapping) else {}
    path_val = str(mapping.get("path") or "")
    cmd_val = str(mapping.get("command") or "")
    preview = (cmd_val or path_val).strip()[: _MAX_PREVIEW]
    try:
        if name == "run_command":
            return evaluate_command(
                cmd_val,
                workspace_root=workspace_root,
                permission_mode=permission_mode,
                include_permissions=include_permissions,
            )
        perms = load_permissions(workspace_root) if include_permissions else PermissionSet()
        rules = _compose_rules(perms)
        hits = _collect_tool_hits(name, mapping, rules, perms, workspace_root=workspace_root)
        return _finalize(hits, preview=preview)
    except Exception as exc:  # noqa: BLE001 - fail-safe（fail-closed）
        return PolicyDecision(
            decision="ask",
            rule_id="POLICY-ERROR",
            reason=f"策略引擎内部错误，转人工确认：{exc}",
            preview=preview,
            severity="high",
        )

"""User and project permissions.json persistence and session grants."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .lexer import normalize_executable
from .models import (
    PERMISSIONS_FILENAME,
    PERMISSIONS_VERSION,
    PolicyRule,
)
from .rules import BUILTIN_DENY_RULE_IDS, _compiled


# 8. permissions.json：读取 / 合并 / 写入
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PermissionSet:
    version: int = PERMISSIONS_VERSION
    allow: frozenset[str] = frozenset()
    ask: frozenset[str] = frozenset()
    deny: frozenset[str] = frozenset()
    rules: tuple[PolicyRule, ...] = ()
    sources: tuple[str, ...] = ()
    corrupted: tuple[str, ...] = ()


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _permissions_disabled() -> bool:
    return (os.environ.get("MULTIJ_PERMISSIONS_DISABLE") or "").strip().lower() in {"1", "true", "yes", "on"}


def user_permissions_path() -> Path:
    """用户级：``$MULTIJ_PERMISSIONS_PATH``（若设置）→ 否则 ``~/.multijagent/permissions.json``。"""
    override = (os.environ.get("MULTIJ_PERMISSIONS_PATH") or "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file() or candidate.suffix.lower() == ".json":
            return candidate
        return candidate / PERMISSIONS_FILENAME
    return Path.home() / ".multijagent" / PERMISSIONS_FILENAME


def project_permissions_path(workspace_root: str | Path) -> Path:
    """项目级：``<workspace_root>/.multijagent/permissions.json``。"""
    dirname = (os.environ.get("MULTIJ_PROJECT_PERMISSIONS_DIR") or "").strip() or ".multijagent"
    return Path(workspace_root).expanduser() / dirname / PERMISSIONS_FILENAME


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _abs_str(path: Path) -> str:
    try:
        return str(path.resolve())
    except OSError:
        return str(path)


def _read_payload(path: Path) -> tuple[dict[str, Any] | None, str]:
    """返回 ``(payload, error)``；文件不存在 → ``(None, "")``。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, ""
    except OSError as exc:
        return None, f"读取失败: {exc}"
    except ValueError as exc:  # 例如包含 NUL 字节
        return None, f"读取失败: {exc}"
    try:
        data = json.loads(text)
    except ValueError as exc:
        return None, f"JSON 解析失败: {exc}"
    if not isinstance(data, dict):
        return None, "顶层必须是 JSON 对象"
    version = data.get("version", PERMISSIONS_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        return None, "version 必须是整数"
    if version > PERMISSIONS_VERSION:
        return None, f"不支持的 version: {version}"
    for key in ("allow", "ask", "deny"):
        value = data.get(key)
        if value is not None and not isinstance(value, list):
            return None, f"{key} 必须是字符串列表"
    rules = data.get("rules")
    if rules is not None and not isinstance(rules, list):
        return None, "rules 必须是列表"
    return data, ""


def _parse_file_rule(obj: Any, source: str) -> PolicyRule | None:
    if not isinstance(obj, dict):
        return None
    rule_id = str(obj.get("id") or "").strip()
    if not rule_id:
        return None
    decision = obj.get("decision")
    if decision not in ("allow", "ask", "deny"):
        return None
    reason = str(obj.get("reason") or f"自定义规则 {rule_id}")
    arg_pattern = str(obj.get("arg_pattern") or "")
    if arg_pattern and _compiled(arg_pattern) is None:
        return None
    executable_pattern = str(obj.get("executable_pattern") or "")
    if executable_pattern and _compiled(executable_pattern) is None:
        return None
    severity = obj.get("severity")
    if severity not in ("low", "medium", "high", "critical"):
        severity = "medium"
    return PolicyRule(
        rule_id=rule_id,
        decision=decision,
        reason=reason,
        severity=severity,
        executables=tuple(
            normalize_executable(item) for item in _as_str_list(obj.get("executables"))
        ),
        executable_pattern=executable_pattern,
        subcommands=tuple(item.lower() for item in _as_str_list(obj.get("subcommands"))),
        flags=tuple(item.lower() for item in _as_str_list(obj.get("flags"))),
        arg_pattern=arg_pattern,
        tool=str(obj.get("tool") or "").strip(),
        source=source,
    )


def load_permissions(workspace_root: str | Path | None = None, *, include_user: bool = True) -> PermissionSet:
    """依次读 user 级、project 级（后者覆盖前者的 ``rules[].decision``）。"""
    if _permissions_disabled():
        return PermissionSet()
    layers: list[tuple[Path, str]] = []
    if include_user:
        try:
            layers.append((user_permissions_path(), "user"))
        except (OSError, RuntimeError):
            layers = []
    if workspace_root is not None:
        try:
            layers.append((project_permissions_path(workspace_root), "project"))
        except (OSError, ValueError):
            pass

    deny: set[str] = set()
    ask: set[str] = set()
    allow: set[str] = set()
    rules: dict[str, PolicyRule] = {}
    sources: list[str] = []
    corrupted: list[str] = []

    for path, source in layers:
        data, error = _read_payload(path)
        if data is None:
            if error:
                corrupted.append(f"{_abs_str(path)}: {error}")
            continue
        sources.append(_abs_str(path))
        deny.update(_as_str_list(data.get("deny")))
        ask.update(_as_str_list(data.get("ask")))
        allow.update(_as_str_list(data.get("allow")))
        raw_rules = data.get("rules")
        if isinstance(raw_rules, list):
            for obj in raw_rules:
                rule = _parse_file_rule(obj, source)
                if rule is not None:
                    rules[rule.rule_id] = rule  # project 覆盖 user

    allow -= deny | ask
    return PermissionSet(
        version=PERMISSIONS_VERSION,
        allow=frozenset(allow),
        ask=frozenset(ask),
        deny=frozenset(deny),
        rules=tuple(rules.values()),
        sources=tuple(sources),
        corrupted=tuple(corrupted),
    )


def write_permissions_file(path: str | Path, payload: dict[str, Any]) -> bool:
    """原子写（同目录 ``.{name}.tmp`` → ``replace``）。失败返回 False，不抛异常。"""
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".{target.name}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
        return True
    except (OSError, ValueError, TypeError):
        return False


def _payload_from_perms(perms: PermissionSet) -> dict[str, Any]:
    return {
        "version": int(perms.version or PERMISSIONS_VERSION),
        "allow": sorted(perms.allow),
        "ask": sorted(perms.ask),
        "deny": sorted(perms.deny),
        "rules": [
            {
                "id": rule.rule_id,
                "decision": rule.decision,
                "reason": rule.reason,
                "executables": list(rule.executables),
                "subcommands": list(rule.subcommands),
                "flags": list(rule.flags),
                "arg_pattern": rule.arg_pattern,
            }
            for rule in perms.rules
            if rule.source != "builtin"
        ],
        "updated_at": _utc_now(),
    }


def save_permissions(perms: PermissionSet, path: str | Path) -> bool:
    """把 ``PermissionSet`` 原子写入 ``path``。"""
    return write_permissions_file(path, _payload_from_perms(perms))


def grant_allow_session(rule_id: str, workspace_root: str | Path | None = None) -> tuple[bool, str]:
    """把某条规则的 ``allow_session`` 结果持久化到 permissions.json。

    返回 ``(是否写入成功, 写入路径)``。内置 deny 规则与已在 ``deny`` 中的
    规则永不写入 allow（直接返回 ``(False, "")``）。
    """
    rid = str(rule_id or "").strip()
    if not rid or rid in BUILTIN_DENY_RULE_IDS:
        return (False, "")

    target: Path | None = None
    if workspace_root is not None:
        try:
            target = project_permissions_path(workspace_root)
        except (OSError, ValueError):
            target = None
    if target is None:
        try:
            target = user_permissions_path()
        except (OSError, RuntimeError):
            return (False, "")

    # 先尝试项目级；不可写时回退到用户级。
    candidates: list[Path] = [target]
    try:
        fallback = user_permissions_path()
    except (OSError, RuntimeError):
        fallback = None
    if fallback is not None and fallback != target:
        candidates.append(fallback)

    last_path = _abs_str(target)
    for candidate in candidates:
        data, _error = _read_payload(candidate)
        payload = dict(data) if isinstance(data, dict) else {}
        deny_ids = set(_as_str_list(payload.get("deny")))
        if rid in deny_ids:
            return (False, "")
        allow = [item for item in _as_str_list(payload.get("allow")) if item != rid]
        allow.append(rid)
        ask = [item for item in _as_str_list(payload.get("ask")) if item != rid]
        payload["version"] = PERMISSIONS_VERSION
        payload["allow"] = allow
        payload["ask"] = ask
        payload.setdefault("deny", sorted(deny_ids))
        if "rules" not in payload:
            payload["rules"] = []
        payload["updated_at"] = _utc_now()
        if write_permissions_file(candidate, payload):
            return (True, _abs_str(candidate))
        last_path = _abs_str(candidate)
    return (False, last_path)


# --------------------------------------------------------------------------- #

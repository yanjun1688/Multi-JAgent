"""File checkpoints, unified red/green diffs, one-click rollback, and HITL approval gates."""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import policy
from .storage import Workspace

_MAX_BACKUP_BYTES = 500_000
_MAX_DIFF_CHARS = 40_000
_MAX_APPROVAL_COMMENTS = 256

# deprecated: 由 policy.py 的三态策略引擎取代（保留常量避免外部 import 断裂）。
# detect_high_risk 已不再使用本表，改由 policy.evaluate_command 结构化求值。
_DESTRUCTIVE_CMD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-[^\s]*r[^\s]*f|\brm\s+-[^\s]*f[^\s]*r", re.I), "递归强制删除文件 (rm -rf)"),
    (re.compile(r"\b(del|erase)\b[^\n]*(/s|/f)", re.I), "批量或强制删除文件 (del /s|/f)"),
    (re.compile(r"\b(rmdir|rd)\b[^\n]*/s", re.I), "递归删除目录 (rmdir /s)"),
    (re.compile(r"remove-item\b[^\n]*-recurse", re.I), "PowerShell 递归删除 (Remove-Item -Recurse)"),
    (re.compile(r"\bgit\s+reset\s+--hard\b", re.I), "强制重置 Git 工作区 (git reset --hard)"),
    (re.compile(r"\bgit\s+push\b[^\n]*(--force|-f)\b", re.I), "强制推送 Git 历史 (git push --force)"),
    (re.compile(r"\bdrop\s+(table|database|schema)\b", re.I), "删除数据库表或库 (DROP TABLE/DATABASE)"),
    (re.compile(r"(?:^|[;&|]\s*)format\s+[a-z]:|\b(format-volume|diskpart)\b", re.I), "高危磁盘格式化命令 (format/diskpart)"),
    (re.compile(r"\b(shutdown|mkfs(?:\.\w+)?)\b", re.I), "高危系统级命令 (shutdown/mkfs)"),
    # ---- 自我迭代（SEC-08）：补齐历史上能从审批门外面溜过去的命令面 ----
    (re.compile(r"\b(python[0-9.]*|py|pypy[0-9.]*)\b[^\n]*\s-c\s", re.I), "解释器内联代码执行 (python -c)"),
    (
        re.compile(r"\b(powershell|pwsh)\b[^\n]*-(command|encodedcommand|enc|c)\b", re.I),
        "PowerShell 内联/编码命令 (powershell -Command/-EncodedCommand)",
    ),
    (
        re.compile(r"\b(pip3?|pipx|npm|pnpm|yarn|apt-get|apt|apk|brew|choco|winget)\b[^\n]*\b(install|add|upgrade)\b", re.I),
        "安装/升级依赖包 (pip/npm/apt install)",
    ),
    (re.compile(r"\bgit\s+push\b", re.I), "推送 Git 远端 (git push)"),
    (
        re.compile(r"\b(curl|wget)\b[^\n]*\|\s*(sh|bash|zsh|pwsh|powershell|python[0-9.]*|py)\b", re.I),
        "下载并直接执行远程脚本 (curl|sh)",
    ),
)


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _compute_diff(display_path: str, before_text: str | None, after_text: str | None) -> tuple[str, int, int]:
    before_lines = (before_text or "").splitlines(keepends=True)
    after_lines = (after_text or "").splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"a/{display_path}",
            tofile=f"b/{display_path}",
            n=3,
        )
    )
    added = 0
    removed = 0
    for line in diff_lines:
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    diff_str = "".join(diff_lines)
    if len(diff_str) > _MAX_DIFF_CHARS:
        diff_str = diff_str[:_MAX_DIFF_CHARS] + "\n... (diff truncated) ...\n"
    return diff_str, added, removed


class CheckpointManager:
    """Persists per-mutation file snapshots and supports reverse-order rollback."""

    def __init__(self, checkpoint_dir: str | Path) -> None:
        self.dir = Path(checkpoint_dir).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        existing = [int(p.stem.split("-")[1]) for p in self.dir.glob("cp-*.json") if "-" in p.stem and p.stem.split("-")[1].isdigit()]
        self._seq = max(existing, default=0)

    def record(
        self,
        *,
        abs_path: Path,
        display_path: str,
        existed_before: bool,
        before_text: str | None,
        after_text: str | None,
        agent_id: str,
        agent_label: str,
        tool: str,
    ) -> dict[str, Any]:
        diff_str, added, removed = _compute_diff(display_path, before_text, after_text)
        safe_before = before_text
        if safe_before is not None and len(safe_before.encode("utf-8", errors="replace")) > _MAX_BACKUP_BYTES:
            safe_before = safe_before[:250_000]
        with self._lock:
            self._seq += 1
            cp_id = f"cp-{self._seq:04d}"
            record = {
                "id": cp_id,
                "seq": self._seq,
                "ts": _utc_now(),
                "agent_id": agent_id,
                "agent_label": agent_label,
                "tool": tool,
                "path": display_path,
                "abs_path": str(abs_path.resolve()),
                "existed_before": bool(existed_before),
                "before_text": safe_before,
                "unified_diff": diff_str,
                "added_lines": added,
                "removed_lines": removed,
                "rolled_back": False,
            }
            target = self.dir / f"{cp_id}.json"
            tmp = self.dir / f".{cp_id}.tmp"
            tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            tmp.replace(target)
        return self._public(record)

    @staticmethod
    def _public(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "seq": record["seq"],
            "ts": record["ts"],
            "agent_id": record["agent_id"],
            "agent_label": record["agent_label"],
            "tool": record["tool"],
            "path": record["path"],
            "existed_before": record["existed_before"],
            "unified_diff": record.get("unified_diff", ""),
            "added_lines": int(record.get("added_lines") or 0),
            "removed_lines": int(record.get("removed_lines") or 0),
            "rolled_back": bool(record.get("rolled_back", False)),
        }

    def list_checkpoints(self) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            for p in sorted(self.dir.glob("cp-*.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    items.append(self._public(data))
                except (OSError, ValueError):
                    continue
            return items

    def rollback_to(self, cp_id: str) -> dict[str, Any]:
        with self._lock:
            files = sorted(self.dir.glob("cp-*.json"))
            records: list[tuple[Path, dict[str, Any]]] = []
            target_idx = -1
            for p in files:
                try:
                    rec = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if rec.get("id") == cp_id:
                    target_idx = len(records)
                records.append((p, rec))
            if target_idx < 0:
                raise KeyError(f"找不到检查点: {cp_id}")

            restored: list[str] = []
            deleted: list[str] = []
            rolled_back_count = 0
            for p, rec in reversed(records[target_idx:]):
                if rec.get("rolled_back"):
                    continue
                abs_path = Path(rec["abs_path"])
                disp = str(rec.get("path") or abs_path.name)
                if rec.get("existed_before"):
                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                    abs_path.write_text(rec.get("before_text") or "", encoding="utf-8")
                    if disp not in restored:
                        restored.append(disp)
                else:
                    if abs_path.is_file():
                        abs_path.unlink()
                    if disp not in deleted:
                        deleted.append(disp)
                rec["rolled_back"] = True
                tmp = self.dir / f".{rec['id']}.tmp"
                tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
                tmp.replace(p)
                rolled_back_count += 1
            return {
                "ok": True,
                "target_cp_id": cp_id,
                "rolled_back_count": rolled_back_count,
                "restored_files": restored,
                "deleted_files": deleted,
            }


def _workspace_root(workspace: Any) -> Path | None:
    """从 ``Workspace`` 或裸 ``Path``/``str`` 取工作区根目录（既有测试两种都传）。"""
    if isinstance(workspace, (str, Path)):
        return Path(workspace)
    root = getattr(workspace, "root", None)
    if isinstance(root, (str, Path)) and str(root).strip():
        return Path(root)
    return None


def detect_high_risk(tool_name: str, args: dict[str, Any], workspace: Workspace) -> tuple[str, str, str] | None:
    """Return ``(category, reason, preview)`` when a tool call needs HITL approval.

    判定委托 :mod:`multijagent.policy`，但三元组返回值与 ``run_command`` 的
    ``destructive_command`` category 保持既有契约（向后兼容）。
    """
    root = _workspace_root(workspace)

    if tool_name == "delete_file":
        path_val = str(args.get("path") or "")
        return ("delete_file", "删除文件操作", path_val)

    if tool_name == "run_command":
        cmd = str(args.get("command") or "")
        decision = policy.evaluate_command(cmd, workspace_root=root)
        if decision.decision in {"ask", "deny"}:
            return ("destructive_command", f"高危 Shell 命令：{decision.reason}", cmd[:300])
        return None

    if tool_name in {"write_file", "edit_file"}:
        allow_outside = bool(getattr(workspace, "allow_outside", False))
        raw_path = str(args.get("path") or "").strip()
        if allow_outside and raw_path and root is not None:
            decision = policy.evaluate_tool_call(tool_name, args, workspace_root=root)
            if "TOOL-OUTSIDE-WORKSPACE-WRITE" in decision.hit_rule_ids():
                return ("outside_workspace_write", "修改工作区外部文件", decision.preview or raw_path)
    return None


@dataclass(frozen=True)
class ResolutionResult:
    """审批等待结果对象（带 ``__bool__``，与旧的 ``bool`` 返回值兼容）。"""

    approval_id: str = ""
    decision: str = "allow_once"
    allowed: bool = True
    comment: str = ""
    rule_id: str = ""
    tool: str = ""

    def __bool__(self) -> bool:
        return self.allowed


class ApprovalManager:
    """Thread-safe Human-in-the-Loop approval gate for high-risk tool actions."""

    def __init__(
        self,
        *,
        enabled: bool,
        emit: Callable[[str, str, str | None, dict[str, Any] | None], None],
        is_cancelled: Callable[[], bool],
        workspace_root: str | Path | None = None,
    ) -> None:
        self.enabled = enabled
        self._emit = emit
        self._is_cancelled = is_cancelled
        self._workspace_root = workspace_root
        self._lock = threading.RLock()
        self._session_allowed: set[str] = set()
        self._pending: dict[str, dict[str, Any]] = {}
        self._events: dict[str, threading.Event] = {}
        self._decisions: dict[str, str] = {}
        self._comments: dict[str, str] = {}

    def list_pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._pending.values()]

    def _remember_comment(self, approval_id: str, comment: str) -> None:
        """调用方必须已持有 ``self._lock``；保留最近 256 条。"""
        self._comments.pop(approval_id, None)
        self._comments[approval_id] = comment
        while len(self._comments) > _MAX_APPROVAL_COMMENTS:
            self._comments.pop(next(iter(self._comments)))

    def last_comment(self, approval_id: str) -> str:
        """取回某次审批的人工意见（可重复调用）。"""
        with self._lock:
            return self._comments.get(approval_id, "")

    def resolve(self, approval_id: str, decision: str, *, comment: str = "") -> dict[str, Any]:
        if decision not in {"allow_once", "allow_session", "deny"}:
            raise ValueError(f"不支持的审批决策: {decision}")
        clean = str(comment or "").strip()[:500]
        with self._lock:
            item = self._pending.get(approval_id)
            if item is None:
                raise KeyError(f"审批请求不存在或已处理: {approval_id}")
            if decision == "allow_session":
                self._session_allowed.add(item["category"])
            self._decisions[approval_id] = decision
            # 顺序要求：必须先把 comment 落进 _comments 再 ev.set() 唤醒等待方，
            # 否则等待侧会在 comment 写入之前被唤醒而读到空意见。
            self._remember_comment(approval_id, clean)
            ev = self._events.get(approval_id)
            rule_id = str(item.get("rule_id") or "")
            resolved_copy = dict(item, decision=decision, comment=clean, rule_id=rule_id)
            self._pending.pop(approval_id, None)
            if ev is not None:
                ev.set()

        persisted = False
        permissions_path = ""
        if decision == "allow_session" and rule_id:
            try:
                persisted, permissions_path = policy.grant_allow_session(rule_id, workspace_root=self._workspace_root)
            except Exception:  # noqa: BLE001 - 落盘失败不影响审批生效（best-effort）
                persisted, permissions_path = False, ""

        label = {"allow_once": "允许一次", "allow_session": "本会话同类放行", "deny": "已拒绝"}[decision]
        message = f"审批结果：{label}（{resolved_copy['tool']} · {resolved_copy['reason']}）"
        if clean:
            message += f"｜意见：{clean[:80]}"
        self._emit(
            "approval_resolved",
            message,
            resolved_copy["agent_id"],
            {
                "approval_id": approval_id,
                "decision": decision,
                "tool": resolved_copy["tool"],
                "rule_id": rule_id,
                "comment": clean,
                "category": resolved_copy.get("category", ""),
                "persisted": bool(persisted),
                "permissions_path": permissions_path,
            },
        )
        return resolved_copy

    def cancel_all(self) -> None:
        with self._lock:
            for aid, ev in self._events.items():
                self._decisions.setdefault(aid, "deny")
                ev.set()
            self._pending.clear()

    def request_approval_with_result(
        self,
        *,
        agent_id: str,
        agent_label: str,
        tool: str,
        category: str,
        reason: str,
        preview: str,
        rule_id: str = "",
        timeout_seconds: float = 300.0,
    ) -> ResolutionResult:
        """等待人工审批并返回带 comment / rule_id 的结果对象。"""
        rid = str(rule_id or "")
        if not self.enabled:
            return ResolutionResult("", "allow_once", True, "", rid, tool)
        with self._lock:
            if category in self._session_allowed:
                return ResolutionResult("", "allow_session", True, "", rid, tool)
            aid = f"apr-{uuid.uuid4().hex[:8]}"
            ev = threading.Event()
            item = {
                "approval_id": aid,
                "agent_id": agent_id,
                "agent_label": agent_label,
                "tool": tool,
                "category": category,
                "reason": reason,
                "preview": preview[:300],
                "rule_id": rid,
                "created_at": _utc_now(),
            }
            self._pending[aid] = item
            self._events[aid] = ev

        self._emit(
            "approval_required",
            f"{agent_label} 请求高危操作审批：{reason}（{preview[:80]}）",
            agent_id,
            item,
        )

        deadline = time.monotonic() + timeout_seconds
        while not ev.is_set():
            if self._is_cancelled():
                with self._lock:
                    self._pending.pop(aid, None)
                    self._events.pop(aid, None)
                return ResolutionResult(aid, "cancelled", False, "", rid, tool)
            if time.monotonic() >= deadline:
                with self._lock:
                    self._pending.pop(aid, None)
                    self._events.pop(aid, None)
                    self._decisions[aid] = "deny"
                self._emit(
                    "approval_resolved",
                    f"审批超时自动拒绝：{reason}",
                    agent_id,
                    {
                        "approval_id": aid,
                        "decision": "deny",
                        "tool": tool,
                        "rule_id": rid,
                        "comment": "",
                        "category": category,
                        "persisted": False,
                        "permissions_path": "",
                    },
                )
                return ResolutionResult(aid, "timeout", False, "", rid, tool)
            ev.wait(timeout=0.25)

        with self._lock:
            decision = self._decisions.pop(aid, "deny")
            self._events.pop(aid, None)
            comment = self._comments.get(aid, "")
        allowed = decision in {"allow_once", "allow_session"}
        return ResolutionResult(aid, decision, allowed, comment, rid, tool)

    def request_approval(
        self,
        *,
        agent_id: str,
        agent_label: str,
        tool: str,
        category: str,
        reason: str,
        preview: str,
        rule_id: str = "",
        timeout_seconds: float = 300.0,
    ) -> bool:
        """向后兼容入口：返回 ``bool``（内部走 :meth:`request_approval_with_result`）。"""
        result = self.request_approval_with_result(
            agent_id=agent_id,
            agent_label=agent_label,
            tool=tool,
            category=category,
            reason=reason,
            preview=preview,
            rule_id=rule_id,
            timeout_seconds=timeout_seconds,
        )
        return bool(result)

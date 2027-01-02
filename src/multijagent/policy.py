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

import json
import os
import re
import shlex
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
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
# 2. 切分 / 分词 / 规范化
# --------------------------------------------------------------------------- #
def split_segments(command: str) -> list[str]:
    """按 ``&&`` / ``||`` / ``;`` / ``|`` / 换行切分复合命令（引号感知）。

    手写扫描器：``shlex`` 无法在无空格时按 ``|`` / ``;`` 切分
    （例如 ``:(){:|:&};:``、``echo a|sh``）。``2>&1`` 与 ``&>`` 不切分，
    ``(`` ``)`` ``<`` ``>`` 也不切分。引号不闭合时不报错。
    """
    text = str(command or "")
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None

    def flush() -> None:
        chunk = "".join(buf).strip()
        buf.clear()
        if chunk:
            segments.append(chunk)

    i = 0
    size = len(text)
    while i < size:
        ch = text[i]
        prev = text[i - 1] if i > 0 else ""
        nxt = text[i + 1] if i + 1 < size else ""
        if quote is not None:
            buf.append(ch)
            if ch == quote and prev != "\\":
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "\n":
            flush()
            i += 1
            continue
        if ch in (";", "|"):
            flush()
            # ``||`` 一次消费两个字符，避免残留 ``|`` 落进左段末尾。
            i += 2 if (ch == "|" and nxt == "|") else 1
            continue
        if ch == "&":
            if prev in (">", "<") or nxt in (">", "<"):
                buf.append(ch)  # 2>&1 / &> 属于重定向，不切段
                i += 1
                continue
            flush()
            # ``&&`` 一次消费两个字符，避免残留 ``&`` 落进左段末尾。
            i += 2 if nxt == "&" else 1
            continue
        buf.append(ch)
        i += 1
    flush()
    return segments


def _strip_quotes(token: str) -> str:
    """仅剥掉最外层一对配对引号，内部反斜杠一字不动。"""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    return token


def tokenize_segment(segment: str) -> list[str]:
    """按空白切分一段命令（引号内空白保留、``\\`` 不作转义符）。"""
    text = str(segment or "")
    try:
        lexer = shlex.shlex(text, posix=False)
        lexer.whitespace_split = True
        lexer.commenters = ""
        raw = list(lexer)
    except ValueError:
        raw = text.split()
    except Exception:  # noqa: BLE001 - shlex 缺失/异常时降级，绝不抛给上层
        raw = text.split()
    return [_strip_quotes(tok) for tok in raw if tok and tok.strip()]


def normalize_executable(token: str) -> str:
    """basename（兼容 POSIX/Windows 分隔符）→ 小写 → 去 ``.exe`` 等扩展名。"""
    text = str(token or "").strip().strip('"').strip("'")
    text = text.replace("/", "\\")
    base = text.rsplit("\\", 1)[-1]
    base = base.lower()
    for ext in (".exe", ".cmd", ".bat", ".com"):
        if base.endswith(ext) and len(base) > len(ext):
            base = base[: -len(ext)]
    return base


# --------------------------------------------------------------------------- #
# 3. wrapper 剥离
# --------------------------------------------------------------------------- #
_KEY_VALUE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_DURATION_RE = re.compile(r"^[0-9]+(\.[0-9]+)?[smhd]?$")

_SIMPLE_WRAPPERS = frozenset(
    {
        "nohup",
        "time",
        "command",
        "exec",
        "builtin",
        "setsid",
        "caffeinate",
        "start",
        "winpty",
    }
)
_FLAG_WRAPPERS = frozenset({"nice", "stdbuf", "chrt", "ionice"})
_WRAPPER_EXES = frozenset({"env", "sudo", "timeout", "xargs"}) | _SIMPLE_WRAPPERS | _FLAG_WRAPPERS

#: Windows 上 ``/s``、``/q``、``/fs:ntfs`` 这类旗标 token 才算 flags 的可执行文件。
_WINDOWS_FLAG_EXES = frozenset({"del", "erase", "rd", "rmdir", "format", "shutdown", "cmd", "reg"})


def _strip_env(rest: list[str]) -> list[str]:
    i = 0
    while i < len(rest):
        tok = rest[i]
        low = tok.lower()
        if low in {"-i", "-0", "--ignore-environment"}:
            i += 1
        elif low in {"-u", "--unset"}:
            i += 2
        elif low.startswith("--unset=") or low.startswith("-u=") or _KEY_VALUE_RE.match(tok):
            i += 1
        else:
            break
    return rest[i:]


def _strip_sudo(rest: list[str]) -> list[str]:
    i = 0
    while i < len(rest):
        tok = rest[i]
        if _KEY_VALUE_RE.match(tok):
            i += 1
            continue
        if tok.startswith("-"):
            low = tok.lower().split("=", 1)[0]
            if low in {"-u", "-g", "-p", "-c"} and "=" not in rest[i]:
                i += 2
            else:
                i += 1
            continue
        break
    return rest[i:]


def _strip_timeout(rest: list[str]) -> list[str]:
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok.startswith("-"):
            low = tok.lower().split("=", 1)[0]
            if low in {"-s", "-k"} and "=" not in rest[i]:
                i += 2
            else:
                i += 1
            continue
        break
    if i < len(rest) and _DURATION_RE.match(rest[i]):
        i += 1
    return rest[i:]


def _strip_xargs(rest: list[str]) -> list[str]:
    i = 0
    while i < len(rest):
        tok = rest[i]
        if not tok.startswith("-"):
            break
        low = tok.lower()
        base = low.split("=", 1)[0]
        if base in {"-i", "-n", "-p", "-d", "-l", "-s"}:
            if "=" in low or len(base) < len(low):  # -I{} / -n5 / -P=2 自带参数
                i += 1
            else:
                i += 2
        else:
            i += 1
    return rest[i:]


def _strip_flag_wrapper(rest: list[str]) -> list[str]:
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        low = rest[i].lower()
        base = low.split("=", 1)[0]
        if base in {"-n", "-i", "-o", "-e", "-c", "-p"} and "=" not in low and low == base:
            i += 2
        else:
            i += 1
    return rest[i:]


def _strip_wrappers(tokens: list[str]) -> list[str]:
    """循环剥离前导 wrapper（最多 8 轮，防 ``env env env ...`` 死循环）。"""
    current = [t for t in tokens if t is not None]
    for _ in range(_MAX_WRAPPER_DEPTH):
        if not current:
            return []
        exe = normalize_executable(current[0])
        if exe not in _WRAPPER_EXES:
            return current
        rest = current[1:]
        if exe == "env":
            current = _strip_env(rest)
        elif exe == "sudo":
            current = _strip_sudo(rest)
        elif exe == "timeout":
            current = _strip_timeout(rest)
        elif exe == "xargs":
            current = _strip_xargs(rest)
        elif exe in _FLAG_WRAPPERS:
            current = _strip_flag_wrapper(rest)
        else:
            current = rest
    return current


# --------------------------------------------------------------------------- #
# 4. 旗标 / path-like 语义
# --------------------------------------------------------------------------- #
_BARE_SENSITIVE_NAMES = frozenset(
    {"id_rsa", "id_ed25519", ".env", "credentials", "shadow", "passwd", "sudoers"}
)
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _is_path_like(token: str) -> bool:
    tok = str(token or "").strip()
    if not tok:
        return False
    if "/" in tok or "\\" in tok:
        return True
    if tok.startswith("~") or tok.startswith("@"):
        return True
    if "%userprofile%" in tok.lower():
        return True
    if _DRIVE_RE.match(tok):
        return True
    return tok.lower() in _BARE_SENSITIVE_NAMES


def _flag_present(flags: tuple[str, ...], want: str) -> bool:
    """长旗标精确/前缀匹配；短旗标支持 ``-rf`` 簇（只看 flags 集合）。"""
    w = str(want or "").lower()
    if not w:
        return False
    for f in flags:
        fl = str(f or "").lower()
        if w.startswith("--"):
            if fl == w or fl.startswith(w + "="):
                return True
        elif len(w) == 2 and w.startswith("-"):
            if fl == w:
                return True
            if fl.startswith("-") and not fl.startswith("--") and w[1] in fl[1:]:
                return True
        else:
            if fl == w or fl.startswith(w + "="):
                return True
    return False


def _exact_flag(flags: tuple[str, ...], names: tuple[str, ...]) -> bool:
    """精确（或 ``flag=value``）匹配，不做短旗标簇展开。

    用于 PowerShell / cmd 的 ``-Command`` / ``-EncodedCommand`` / ``/c`` 一类，
    避免 ``-ExecutionPolicy`` 被误判成 ``-e``。
    """
    for f in flags:
        fl = str(f or "").lower()
        for name in names:
            nl = name.lower()
            if fl == nl or fl.startswith(nl + "="):
                return True
    return False


def _collect_flags(exe: str, args: tuple[str, ...]) -> tuple[str, ...]:
    flags: list[str] = []
    for tok in args:
        is_dash_flag = tok.startswith("-") and len(tok) > 1
        is_win_flag = exe in _WINDOWS_FLAG_EXES and _is_windows_flag(tok)
        if is_dash_flag or is_win_flag:
            flags.append(tok.lower())
    return tuple(flags)


def _is_windows_flag(tok: str) -> bool:
    return tok.startswith("/") and len(tok) <= 12 and tok.count("/") == 1


def _build_segment(raw_segment: str) -> _Segment | None:
    raw_segment = str(raw_segment or "")
    tokens = _strip_wrappers(tokenize_segment(raw_segment))
    if not tokens:
        return None
    exe = normalize_executable(tokens[0])
    if not exe:
        return None
    args = tuple(tokens[1:])
    subcommand = ""
    for arg in args:
        if not arg.startswith("-"):
            subcommand = arg.lower()
            break
    flags = _collect_flags(exe, args)
    path_args = tuple(arg for arg in args if _is_path_like(arg))
    return _Segment(
        raw=raw_segment[: _MAX_PREVIEW],
        tokens=tuple(tokens),
        exe=exe,
        args=args,
        subcommand=subcommand,
        flags=flags,
        path_args=path_args,
    )


# --------------------------------------------------------------------------- #
# 5. 敏感路径 / 外传正则
# --------------------------------------------------------------------------- #
_SENSITIVE_PATH_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|[\\/])(\.ssh|\.aws|\.gnupg)([\\/]|$)", re.I),
    re.compile(r"^(/etc/shadow|/etc/sudoers|/etc/passwd)$", re.I),
    re.compile(r"^[a-z]:\\windows\\system32\\(config|drivers\\etc)", re.I),
)
_EXFIL_PATH_RE = re.compile(r"(^|[@/=\s])(\.env|\.ssh|\.aws|\.gnupg|id_rsa|/etc/shadow)", re.I)
_FORK_BOMB_RE = re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:")

_RM_ROOT_RE = re.compile(r"^(/|/\*|~|\$home|%userprofile%|[a-z]:\\?)$", re.I)
_WIN_ROOT_RE = re.compile(r"^([a-z]:\\|\*)", re.I)
_PS_ROOT_RE = re.compile(r"^([a-z]:\\|~)", re.I)
_REG_HKLM_RE = re.compile(r"^hklm\\", re.I)
_MKFS_RE = re.compile(r"^mkfs(\.[a-z0-9]+)?$", re.I)
_FORMAT_ARG_RE = re.compile(r"^([a-z]:$|/fs:|/q$|/x$)", re.I)
_DD_OF_RE = re.compile(r"\bof=/dev/(sd|nvme|hd|disk)", re.I)
_SQL_DROP_RE = re.compile(r"\b(drop|truncate)\s+(table|database|schema|index)\b", re.I)
_PY_EXE_RE = re.compile(r"^(python|python[0-9.]+|py|pypy[0-9.]*)$", re.I)


def _matches_sensitive_path(text: str) -> bool:
    """原文与 ``/`` → ``\\`` 规范化文本各试一次。"""
    raw = str(text or "")
    if not raw:
        return False
    norm = raw.replace("/", "\\")
    return any(rx.search(raw) or rx.search(norm) for rx in _SENSITIVE_PATH_RES)


# --------------------------------------------------------------------------- #
# 6. 内置规则表（rule_id 冻结）
# --------------------------------------------------------------------------- #
_BUILTIN_RULES: tuple[PolicyRule, ...] = (
    PolicyRule(
        "HRN-DESTRUCTIVE-CMD",
        "deny",
        "拦截高危破坏性系统/磁盘与根目录删除命令",
        "critical",
        executables=("rm", "del", "erase", "rd", "rmdir", "remove-item", "reg"),
    ),
    PolicyRule(
        "HRN-PIPE-TO-SHELL",
        "deny",
        "拦截远程脚本管道直接执行（curl|sh / iwr|iex）",
        "critical",
        executables=("curl", "wget", "iwr", "invoke-webrequest", "irm", "invoke-restmethod", "iex", "invoke-expression"),
    ),
    PolicyRule(
        "HRN-EXFILTRATION",
        "deny",
        "拦截敏感凭据/密钥外传命令",
        "critical",
        executables=("curl", "wget", "nc", "ncat", "invoke-webrequest", "iwr"),
    ),
    PolicyRule(
        "HRN-SENSITIVE-PATH",
        "deny",
        "拦截访问系统敏感凭据路径（~/.ssh、~/.aws、/etc/shadow 等）",
        "critical",
    ),
    PolicyRule(
        "CMD-DISK-FORMAT",
        "deny",
        "拦截磁盘格式化/分区/引导改写命令（format/diskpart/mkfs/dd of=/dev/...）",
        "critical",
        executables=("diskpart", "format-volume", "clear-disk", "initialize-disk", "bcdedit", "format", "dd", "cipher"),
    ),
    PolicyRule(
        "CMD-SHUTDOWN",
        "deny",
        "拦截系统关机/重启命令（shutdown/reboot/halt/poweroff）",
        "critical",
        executables=("shutdown", "reboot", "halt", "poweroff"),
    ),
    PolicyRule(
        "CMD-FORK-BOMB",
        "deny",
        "拦截 fork 炸弹 / 自复制 shell 函数",
        "critical",
    ),
    PolicyRule(
        "CMD-SHELL-ENCODED",
        "deny",
        "拦截 PowerShell 编码命令（-EncodedCommand/-enc/-e）",
        "critical",
        executables=("powershell", "pwsh"),
    ),
    PolicyRule(
        "CMD-GIT-RESET-HARD",
        "deny",
        "拦截强制重置 Git 工作区（git reset --hard）",
        "high",
        executables=("git",),
        subcommands=("reset",),
        flags=("--hard",),
    ),
    PolicyRule(
        "CMD-GIT-FORCE-PUSH",
        "deny",
        "拦截强制推送 Git 历史（git push --force/-f）",
        "high",
        executables=("git",),
        subcommands=("push",),
    ),
    PolicyRule(
        "CMD-DB-DROP",
        "deny",
        "拦截删除数据库表/库（DROP TABLE/DATABASE）",
        "critical",
        executables=("psql", "mysql", "sqlite3", "mongo", "mongosh", "dropdb", "mysqladmin", "redis-cli"),
    ),
    PolicyRule(
        "CMD-SHELL-INLINE",
        "ask",
        "PowerShell/cmd 内联命令需人工确认（-Command/-c / /c / /k）",
        "high",
        executables=("powershell", "pwsh", "cmd"),
    ),
    PolicyRule(
        "CMD-PY-INLINE",
        "ask",
        "解释器内联代码执行需人工确认（python -c）",
        "high",
        executable_pattern=r"^(python|python[0-9.]+|py|pypy[0-9.]*)$",
        flags=("-c",),
    ),
    PolicyRule(
        "CMD-PIP-INSTALL",
        "ask",
        "安装/升级依赖包需人工确认（pip/npm/apt install）",
        "medium",
        executables=("pip", "pip3", "pipx", "npm", "pnpm", "yarn", "apt", "apt-get", "apk", "brew", "choco", "winget"),
        subcommands=("install", "add", "upgrade", "i", "ci"),
    ),
    PolicyRule(
        "CMD-GIT-PUSH",
        "ask",
        "推送 Git 远端需人工确认（git push）",
        "medium",
        executables=("git",),
        subcommands=("push",),
    ),
    PolicyRule(
        "CMD-DELETE-RISK",
        "ask",
        "删除文件操作需人工确认（rm/del/rd/Remove-Item/shred）",
        "medium",
        executables=("rm", "del", "erase", "rd", "rmdir", "remove-item", "shred"),
    ),
)

#: 内置 deny 的 rule_id —— 永不允许被 ``permissions.json`` 降级或写入 allow。
BUILTIN_DENY_RULE_IDS: frozenset[str] = frozenset(
    {
        "HRN-DESTRUCTIVE-CMD",
        "HRN-PIPE-TO-SHELL",
        "HRN-EXFILTRATION",
        "HRN-SENSITIVE-PATH",
        "HRN-DELETE-ROOT",
        "CMD-DISK-FORMAT",
        "CMD-SHUTDOWN",
        "CMD-FORK-BOMB",
        "CMD-SHELL-ENCODED",
        "CMD-GIT-RESET-HARD",
        "CMD-GIT-FORCE-PUSH",
        "CMD-DB-DROP",
    }
)

_DELETE_EXES = frozenset({"rm", "del", "erase", "rd", "rmdir", "remove-item"})


def builtin_rules() -> tuple[PolicyRule, ...]:
    """内置规则表（顺序即规则表顺序）。"""
    return _BUILTIN_RULES


# ---- 段级匹配器（内置规则的权威判定） ------------------------------------ #
def _match_destructive_cmd(seg: _Segment) -> bool:
    if (
        seg.exe == "rm"
        and _flag_present(seg.flags, "-r")
        and _flag_present(seg.flags, "-f")
        and any(_RM_ROOT_RE.search(arg) for arg in seg.args)
    ):
        return True
    if (
        seg.exe in {"del", "erase", "rd", "rmdir"}
        and any(_flag_present(seg.flags, flag) for flag in ("/s", "/q", "/f"))
        and any(_WIN_ROOT_RE.search(arg) for arg in seg.args)
    ):
        return True
    if (
        seg.exe == "remove-item"
        and _flag_present(seg.flags, "-recurse")
        and any(_PS_ROOT_RE.search(arg) for arg in seg.args)
    ):
        return True
    return seg.exe == "reg" and seg.subcommand == "delete" and any(_REG_HKLM_RE.search(arg) for arg in seg.args)


def _match_pipe_to_shell_seg(seg: _Segment) -> bool:
    return seg.exe in {"iex", "invoke-expression"}


def _match_exfiltration_seg(seg: _Segment) -> bool:
    if seg.exe not in {"curl", "wget", "nc", "ncat", "invoke-webrequest", "iwr"}:
        return False
    data_flag = any(
        _flag_present(seg.flags, flag)
        for flag in ("-d", "--data", "--data-binary", "-F", "--upload-file", "-T")
    )
    if not data_flag:
        return False
    return any(_EXFIL_PATH_RE.search(arg) for arg in seg.args)


def _match_sensitive_path_seg(seg: _Segment) -> bool:
    return any(_is_path_like(pa) and _matches_sensitive_path(pa) for pa in seg.path_args)


def _match_disk_format(seg: _Segment) -> bool:
    if seg.exe in {"diskpart", "format-volume", "clear-disk", "initialize-disk", "bcdedit"}:
        return True
    if _MKFS_RE.fullmatch(seg.exe):
        return True
    if seg.exe == "format" and any(_FORMAT_ARG_RE.search(arg) for arg in seg.args):
        return True
    if seg.exe == "dd" and any(_DD_OF_RE.search(arg) for arg in seg.args):
        return True
    return seg.exe == "cipher" and _flag_present(seg.flags, "/w")


def _match_shutdown(seg: _Segment) -> bool:
    return seg.exe in {"shutdown", "reboot", "halt", "poweroff"}


def _match_shell_encoded(seg: _Segment) -> bool:
    if seg.exe not in {"powershell", "pwsh"}:
        return False
    return _exact_flag(seg.flags, ("-encodedcommand", "-enc", "-e"))


def _match_git_reset_hard(seg: _Segment) -> bool:
    return seg.exe == "git" and seg.subcommand == "reset" and _flag_present(seg.flags, "--hard")


def _match_git_force_push(seg: _Segment) -> bool:
    if seg.exe != "git" or seg.subcommand != "push":
        return False
    return any(_flag_present(seg.flags, flag) for flag in ("--force", "-f", "--force-with-lease"))


def _match_db_drop(seg: _Segment) -> bool:
    if seg.exe in {"psql", "mysql", "sqlite3", "mongo", "mongosh", "dropdb", "mysqladmin", "redis-cli"}:
        if seg.subcommand in {"drop", "truncate"}:
            return True
        return any(_SQL_DROP_RE.search(arg) for arg in seg.args)
    if seg.exe in {"drop", "truncate"}:
        return bool(_SQL_DROP_RE.search(" ".join(seg.tokens)))
    return False


def _match_shell_inline(seg: _Segment) -> bool:
    if seg.exe in {"powershell", "pwsh"}:
        return _exact_flag(seg.flags, ("-command", "-c"))
    if seg.exe == "cmd":
        return _exact_flag(seg.flags, ("/c", "/k"))
    return False


def _match_py_inline(seg: _Segment) -> bool:
    return bool(_PY_EXE_RE.fullmatch(seg.exe)) and _flag_present(seg.flags, "-c")


def _match_pip_install(seg: _Segment) -> bool:
    if seg.exe not in {
        "pip",
        "pip3",
        "pipx",
        "npm",
        "pnpm",
        "yarn",
        "apt",
        "apt-get",
        "apk",
        "brew",
        "choco",
        "winget",
    }:
        return False
    return seg.subcommand in {"install", "add", "upgrade", "i", "ci"}


def _match_git_push(seg: _Segment) -> bool:
    return seg.exe == "git" and seg.subcommand == "push"


def _match_delete_risk(seg: _Segment) -> bool:
    return seg.exe in {"rm", "del", "erase", "rd", "rmdir", "remove-item", "shred"}


_BUILTIN_MATCHERS: dict[str, Callable[[_Segment], bool]] = {
    "HRN-DESTRUCTIVE-CMD": _match_destructive_cmd,
    "HRN-PIPE-TO-SHELL": _match_pipe_to_shell_seg,
    "HRN-EXFILTRATION": _match_exfiltration_seg,
    "HRN-SENSITIVE-PATH": _match_sensitive_path_seg,
    "CMD-DISK-FORMAT": _match_disk_format,
    "CMD-SHUTDOWN": _match_shutdown,
    "CMD-SHELL-ENCODED": _match_shell_encoded,
    "CMD-GIT-RESET-HARD": _match_git_reset_hard,
    "CMD-GIT-FORCE-PUSH": _match_git_force_push,
    "CMD-DB-DROP": _match_db_drop,
    "CMD-SHELL-INLINE": _match_shell_inline,
    "CMD-PY-INLINE": _match_py_inline,
    "CMD-PIP-INSTALL": _match_pip_install,
    "CMD-GIT-PUSH": _match_git_push,
    "CMD-DELETE-RISK": _match_delete_risk,
}

_SHELL_RECEIVERS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "pwsh", "powershell", "python", "py"})
_PS_DOWNLOADERS = frozenset({"iwr", "invoke-webrequest", "irm", "invoke-restmethod"})
_PS_IEX = frozenset({"iex", "invoke-expression"})
_EXFIL_SINKS = frozenset({"curl", "wget", "nc", "ncat", "iwr", "invoke-webrequest"})


# --------------------------------------------------------------------------- #
# 7. 通用规则匹配（permissions.json 里的自定义规则）
# --------------------------------------------------------------------------- #
_PATTERN_CACHE: dict[str, re.Pattern[str] | None] = {}


def _compiled(pattern: str) -> re.Pattern[str] | None:
    key = str(pattern or "")
    if not key:
        return None
    if key in _PATTERN_CACHE:
        return _PATTERN_CACHE[key]
    try:
        rx: re.Pattern[str] | None = re.compile(key)
    except re.error:
        rx = None
    _PATTERN_CACHE[key] = rx
    return rx


def _generic_match(rule: PolicyRule, seg: _Segment) -> bool:
    """字段条件全部满足才命中（空条件跳过）；全部为空则永不命中。"""
    has_exe_cond = bool(rule.executables or rule.executable_pattern)
    if has_exe_cond:
        matched = seg.exe in rule.executables
        if not matched and rule.executable_pattern:
            try:
                matched = bool(re.fullmatch(rule.executable_pattern, seg.exe, re.I))
            except re.error:
                matched = False
        if not matched:
            return False
    elif not rule.arg_pattern:
        return False
    if rule.subcommands and seg.subcommand not in rule.subcommands:
        return False
    for flag in rule.flags:
        if not _flag_present(seg.flags, flag):
            return False
    if rule.arg_pattern:
        rx = _compiled(rule.arg_pattern)
        if rx is None:
            return False
        if not any(rx.search(arg) for arg in seg.args):
            return False
    return True


def matches(rule: PolicyRule, seg: _Segment) -> bool:
    """一条命令规则是否命中某段（tool 规则不参与命令求值）。"""
    if rule.tool:
        return False
    if rule.source == "builtin":
        matcher = _BUILTIN_MATCHERS.get(rule.rule_id)
        if matcher is not None:
            return matcher(seg)
        return False
    return _generic_match(rule, seg)


# --------------------------------------------------------------------------- #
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


__all__ = [
    "BUILTIN_DENY_RULE_IDS",
    "DECISION_PRIORITY",
    "EVENT_TYPE_POLICY_DECISION",
    "PERMISSIONS_FILENAME",
    "PERMISSIONS_VERSION",
    "POLICY_VERSION",
    "Decision",
    "PermissionSet",
    "PolicyDecision",
    "PolicyHit",
    "PolicyRule",
    "Severity",
    "builtin_rules",
    "evaluate_command",
    "evaluate_tool_call",
    "grant_allow_session",
    "iter_hits",
    "load_permissions",
    "load_rules",
    "matches",
    "normalize_executable",
    "project_permissions_path",
    "save_permissions",
    "split_segments",
    "tokenize_segment",
    "user_permissions_path",
    "write_permissions_file",
]

"""Built-in policy rules, sensitive-path matchers, and generic rule matching."""

from __future__ import annotations

import re
from collections.abc import Callable

from .lexer import _exact_flag, _flag_present, _is_path_like
from .models import PolicyRule, _Segment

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

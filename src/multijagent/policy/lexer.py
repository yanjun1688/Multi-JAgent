"""Shell segment splitting, tokenization, wrapper stripping, and flag/path semantics."""

from __future__ import annotations

import re
import shlex

from .models import _MAX_PREVIEW, _MAX_WRAPPER_DEPTH, _Segment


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

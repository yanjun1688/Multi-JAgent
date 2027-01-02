"""Unified child-process execution: streaming output cap, tree kill, optional argv allowlist.

All helpers here are defensive: ``run_process`` never raises and always returns a
result dict, so callers (agent tools, test runners, background commands) can treat
process failures as data instead of exceptions.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

DEFAULT_MAX_OUTPUT_BYTES = 200_000

# Exit codes mirroring common shell conventions so callers can branch on them.
EXIT_ALLOWLIST_BLOCKED = -2
EXIT_SPAWN_FAILED = 127
EXIT_TIMEOUT = 124


def _platform_spawn_kwargs(*, new_process_group: bool = True) -> dict[str, Any]:
    """Return platform-specific Popen kwargs that allow killing the whole process tree."""
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        flags = 0
        if new_process_group:
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            kwargs["creationflags"] = flags
    elif new_process_group:
        kwargs["start_new_session"] = True
    return kwargs


def kill_process_tree(proc: subprocess.Popen[Any] | None) -> None:
    """Terminate a subprocess and every descendant it spawned. Never raises."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:  # noqa: BLE001
        pass
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=10,
            )
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    # Give the OS a brief moment, then make sure the direct child is gone too.
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:  # noqa: BLE001
        pass


def _first_token(argv_or_cmd: str | list[str] | tuple[str, ...], shell: bool) -> str:
    if isinstance(argv_or_cmd, (list, tuple)):
        parts = [str(part) for part in argv_or_cmd if str(part).strip()]
        return parts[0] if parts else ""
    cmd = str(argv_or_cmd or "").strip()
    if not cmd:
        return ""
    if shell:
        try:
            parts = shlex.split(cmd, posix=False)
        except ValueError:
            parts = cmd.split()
    else:
        try:
            parts = shlex.split(cmd, posix=(os.name != "nt"))
        except ValueError:
            parts = cmd.split()
    return str(parts[0]) if parts else ""


def _basename_lower(token: str) -> str:
    raw = str(token or "").strip().strip("\"'")
    if not raw:
        return ""
    normalized = raw.replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1].lower()


def parse_allowlist(allowlist: Iterable[str] | None) -> set[str]:
    """Normalize an allowlist into lowercase executable basenames."""
    if allowlist is None:
        return set()
    if isinstance(allowlist, str):
        allowlist = [part for part in allowlist.split(",")]
    allowed: set[str] = set()
    for entry in allowlist:
        name = _basename_lower(str(entry or ""))
        if name:
            allowed.add(name)
    return allowed


def allowlist_from_env(value: str | None = None) -> list[str] | None:
    """Parse ``MULTIJ_SHELL_ALLOWLIST`` (CSV). Empty/unset disables the allowlist."""
    raw = os.environ.get("MULTIJ_SHELL_ALLOWLIST", "") if value is None else value
    items = [part.strip() for part in str(raw or "").split(",") if part.strip()]
    return items or None


def allowlist_violation(
    argv_or_cmd: str | list[str] | tuple[str, ...],
    allowlist: Iterable[str] | None,
    *,
    shell: bool = False,
) -> str | None:
    """Return the offending executable name when it is outside ``allowlist``."""
    allowed = parse_allowlist(allowlist)
    if not allowed:
        return None
    token = _first_token(argv_or_cmd, shell=shell)
    name = _basename_lower(token)
    if not name:
        return None
    if name in allowed:
        return None
    return name


def _pump_stream(
    stream: Any,
    parts: list[str],
    state: dict[str, Any],
    limit: int,
    proc: subprocess.Popen[Any],
) -> None:
    """Read a pipe line by line, capping total bytes and killing the tree on overflow."""
    consumed = 0
    lock: threading.Lock = state["lock"]
    try:
        while True:
            if state["truncated"]:
                break
            try:
                chunk = stream.readline()
            except Exception:  # noqa: BLE001
                break
            if not chunk:
                break
            if isinstance(chunk, bytes):  # pragma: no cover - defensive (text mode expected)
                chunk = chunk.decode("utf-8", errors="replace")
            chunk_bytes = len(chunk.encode("utf-8", errors="replace"))
            overflow = False
            with lock:
                if state["truncated"]:
                    break
                remaining = limit - consumed
                if chunk_bytes > remaining:
                    if remaining > 0:
                        parts.append(chunk[:remaining])
                        consumed += remaining
                    state["truncated"] = True
                    overflow = True
                else:
                    parts.append(chunk)
                    consumed += chunk_bytes
            if overflow:
                kill_process_tree(proc)
                break
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            pass


def _result(
    *,
    ok: bool,
    exit_code: int,
    stdout: str,
    stderr: str,
    timed_out: bool = False,
    output_truncated: bool = False,
    error: str | None = None,
    duration_ms: int = 0,
) -> dict[str, Any]:
    return {
        "ok": ok,
        "exit_code": int(exit_code),
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": bool(timed_out),
        "output_truncated": bool(output_truncated),
        "error": error,
        "duration_ms": int(duration_ms),
    }


def run_process(
    argv_or_cmd: str | list[str] | tuple[str, ...],
    *,
    cwd: str | Path,
    env: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    shell: bool = False,
    allowlist: Iterable[str] | None = None,
    text: bool = True,
) -> dict[str, Any]:
    """Run a child process with a hard timeout, tree kill and bounded output.

    ``argv_or_cmd`` may be an argv list or a command string (``shell=True`` when a
    shell string is intended). Output is always returned as text; ``text`` is kept
    for API compatibility.
    """
    started = time.monotonic()
    _ = text
    max_bytes = max(1, int(max_output_bytes or DEFAULT_MAX_OUTPUT_BYTES))
    timeout_seconds = max(0.1, float(timeout or 0.0))

    violation = allowlist_violation(argv_or_cmd, allowlist, shell=shell)
    if violation is not None:
        return _result(
            ok=False,
            exit_code=EXIT_ALLOWLIST_BLOCKED,
            stdout="",
            stderr="",
            error=f"可执行文件不在白名单: {violation}",
        )

    spawn_target: str | list[str]
    use_shell = bool(shell)
    if isinstance(argv_or_cmd, (list, tuple)):
        spawn_target = [str(part) for part in argv_or_cmd]
        use_shell = False
    else:
        spawn_target = str(argv_or_cmd or "")
        if not spawn_target.strip():
            return _result(
                ok=False,
                exit_code=EXIT_SPAWN_FAILED,
                stdout="",
                stderr="",
                error="命令为空，无法执行",
            )

    try:
        proc = subprocess.Popen(
            spawn_target,
            cwd=str(cwd),
            env=env,
            shell=use_shell,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_platform_spawn_kwargs(),
        )
    except FileNotFoundError as exc:
        return _result(
            ok=False,
            exit_code=EXIT_SPAWN_FAILED,
            stdout="",
            stderr="",
            error=f"无法启动子进程: {type(exc).__name__}: {exc}",
            duration_ms=round((time.monotonic() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001
        return _result(
            ok=False,
            exit_code=EXIT_SPAWN_FAILED,
            stdout="",
            stderr="",
            error=f"无法启动子进程: {type(exc).__name__}: {exc}",
            duration_ms=round((time.monotonic() - started) * 1000),
        )

    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    state: dict[str, Any] = {"truncated": False, "lock": threading.Lock()}
    out_thread = threading.Thread(
        target=_pump_stream,
        args=(proc.stdout, stdout_parts, state, max_bytes, proc),
        name="exec-core-stdout",
        daemon=True,
    )
    err_thread = threading.Thread(
        target=_pump_stream,
        args=(proc.stderr, stderr_parts, state, max_bytes, proc),
        name="exec-core-stderr",
        daemon=True,
    )
    out_thread.start()
    err_thread.start()

    timed_out = False
    exit_code: int | None = None
    try:
        exit_code = proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        exit_code = EXIT_TIMEOUT
        kill_process_tree(proc)
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        kill_process_tree(proc)
        exit_code = proc.poll()

    out_thread.join(timeout=5.0)
    err_thread.join(timeout=5.0)
    if exit_code is None:
        try:
            exit_code = proc.poll()
        except Exception:  # noqa: BLE001
            exit_code = None
    if exit_code is None:
        exit_code = -1

    try:
        if proc.poll() is None:
            kill_process_tree(proc)
    except Exception:  # noqa: BLE001
        pass

    stdout = "".join(stdout_parts)
    stderr = "".join(stderr_parts)
    truncated = bool(state.get("truncated"))
    error: str | None = None
    if timed_out:
        error = f"命令执行超时（{timeout_seconds:g}s），已终止进程树"
    elif truncated:
        error = f"输出超过上限（{max_bytes} 字节），已终止进程树"
    ok = bool(int(exit_code) == 0 and not timed_out and not truncated)
    return _result(
        ok=ok,
        exit_code=int(exit_code),
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        output_truncated=truncated,
        error=error,
        duration_ms=round((time.monotonic() - started) * 1000),
    )

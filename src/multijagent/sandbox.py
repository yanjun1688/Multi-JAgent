"""Hardened execution sandbox: secret scrubbing, Docker isolation wrapper, and security posture."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import Any

from .config import Settings

SENSITIVE_ENV_KEYS: frozenset[str] = frozenset(
    {
        "LLM_API_KEY",
        "MULTIJ_API_KEY",
        "MULTIJ_ACCESS_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DEEPSEEK_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "GITHUB_TOKEN",
    }
)
_SENSITIVE_SUFFIXES: tuple[str, ...] = ("_API_KEY", "_SECRET", "_TOKEN", "_PASSWORD")


def build_sanitized_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a child process environment with all sensitive credentials scrubbed."""
    src = base_env if base_env is not None else os.environ
    cleaned: dict[str, str] = {}
    for key, value in src.items():
        upper = key.upper()
        if upper in SENSITIVE_ENV_KEYS or upper.endswith(_SENSITIVE_SUFFIXES):
            continue
        cleaned[key] = value
    cleaned["PYTHONUTF8"] = "1"
    cleaned["PYTHONIOENCODING"] = "utf-8"
    return cleaned


class BoundedTextRing:
    """Thread-safe bounded character ring buffer to prevent OOM on chatty subprocesses."""

    def __init__(self, max_chars: int = 32_000) -> None:
        self._max_chars = max(1024, int(max_chars))
        self._lock = threading.Lock()
        self._chunks: deque[str] = deque()
        self._total = 0

    def append(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            if len(text) >= self._max_chars:
                self._chunks.clear()
                self._chunks.append(text[-self._max_chars :])
                self._total = self._max_chars
                return
            self._chunks.append(text)
            self._total += len(text)
            while self._total > self._max_chars and self._chunks:
                dropped = self._chunks.popleft()
                self._total -= len(dropped)

    def tail(self, limit: int | None = None) -> str:
        with self._lock:
            joined = "".join(self._chunks)
        if limit is not None and limit > 0:
            return joined[-limit:]
        return joined


def kill_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Terminate a subprocess and all of its descendant child processes."""
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                check=False,
            )
        except Exception:  # noqa: BLE001
            pass
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass


def wrap_sandbox_command(
    command: str,
    cwd: Path,
    *,
    sandbox_mode: str = "process",
    docker_image: str = "python:3.11-slim",
    read_only_rootfs: bool = True,
    writable_workspace: bool = True,
    allow_network: bool = False,
    pids_limit: int = 128,
    container_name: str | None = None,
    memory_limit: str = "512m",
    cpus: str = "1",
) -> tuple[str | list[str], bool]:
    """Wrap command for either hardened process execution or isolated Docker container.

    The Docker branch applies defense-in-depth flags: read-only root filesystem,
    all capabilities dropped, no privilege escalation, PID/memory/file-descriptor
    limits, no container logs kept on disk, and no network unless explicitly allowed.
    """
    if sandbox_mode != "docker":
        return command, True
    safe_pids = max(16, int(pids_limit or 128))
    argv: list[str] = ["docker", "run", "--rm", "--init"]
    if container_name:
        argv += ["--name", str(container_name)]
    argv += ["--network", "bridge" if allow_network else "none"]
    if read_only_rootfs:
        argv.append("--read-only")
    argv.append("--cap-drop=ALL")
    argv.append("--security-opt=no-new-privileges")
    argv.append(f"--pids-limit={safe_pids}")
    argv += ["--tmpfs", "/tmp:rw,noexec,nosuid,size=64m"]
    argv += ["--memory", memory_limit, "--memory-swap", memory_limit]
    argv += ["--ulimit", "nofile=512:512"]
    argv += ["--log-driver", "none"]
    argv += ["--stop-timeout", "2"]
    argv += ["-e", "HOME=/tmp"]
    argv += ["--cpus", cpus]
    mount_mode = "rw" if writable_workspace else "ro"
    argv += ["-v", f"{cwd.resolve()}:/workspace:{mount_mode}"]
    argv += ["-w", "/workspace"]
    argv.append(docker_image)
    argv += ["sh", "-c", command]
    return argv, False


def docker_kill_command(container_name: str) -> list[str]:
    """Return the argv used to forcibly remove a timed-out container."""
    return ["docker", "kill", str(container_name)]


def sandbox_status(settings: Settings) -> dict[str, Any]:
    return {
        "sandbox_mode": settings.sandbox_mode,
        "docker_available": shutil.which("docker") is not None,
        "docker_image": settings.docker_image,
        "secret_scrubbing": True,
        "ssrf_guard": True,
        "approval_gate": bool(settings.require_approval),
        "allowed_domains": list(settings.allowed_domains),
    }

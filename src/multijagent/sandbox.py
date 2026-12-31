"""Hardened execution sandbox: secret scrubbing, Docker isolation wrapper, and security posture."""

from __future__ import annotations

import os
import shutil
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


def wrap_sandbox_command(
    command: str,
    cwd: Path,
    *,
    sandbox_mode: str = "process",
    docker_image: str = "python:3.11-slim",
) -> tuple[str | list[str], bool]:
    """Wrap command for either hardened process execution or isolated Docker container."""
    if sandbox_mode == "docker":
        return (
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--memory",
                "512m",
                "--cpus",
                "1",
                "-v",
                f"{cwd.resolve()}:/workspace",
                "-w",
                "/workspace",
                docker_image,
                "sh",
                "-c",
                command,
            ],
            False,
        )
    return command, True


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

"""Environment-driven configuration.

Only plain environment variables and an optional ``.env`` file in the project
root are used. Secrets never enter the database or the HTTP API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    root: Path
    data_dir: Path
    runs_dir: Path
    provider: str = "demo"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    temperature: float = 0.2
    max_turns: int = 16
    max_rework_cycles: int = 2
    request_timeout: float = 180.0
    host: str = "127.0.0.1"
    port: int = 8787
    deploy_host: str = "127.0.0.1"
    deploy_port: int = 8765

    @property
    def db_path(self) -> Path:
        return self.data_dir / "multijagent.db"

    @property
    def is_demo(self) -> bool:
        return self.provider == "demo"

    def public_dict(self) -> dict:
        """Safe-to-display configuration; never includes the API key."""
        return {
            "provider": self.provider,
            "model": "scripted-deskflow-v1" if self.is_demo else self.model,
            "base_url": None if self.is_demo else self.base_url,
            "api_key_configured": bool(self.api_key),
            "temperature": self.temperature,
            "max_turns": self.max_turns,
            "max_rework_cycles": self.max_rework_cycles,
            "deploy_host": self.deploy_host,
            "deploy_port": self.deploy_port,
            "root": str(self.root),
        }

    def with_overrides(self, **values: object) -> Settings:
        return replace(self, **values)


def _read_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是整数，当前值: {raw!r}") from exc


def _read_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是数字，当前值: {raw!r}") from exc


def _resolve_dir(root: Path, env_name: str, default: str) -> Path:
    raw = os.getenv(env_name, "").strip() or default
    path = Path(raw).expanduser()
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def load_environment(root: Path) -> None:
    """Load ``<root>/.env`` without overriding variables already in the shell."""
    dotenv_path = root / ".env"
    if dotenv_path.is_file():
        load_dotenv(dotenv_path=dotenv_path, override=False)


def load_settings(root: str | Path | None = None) -> Settings:
    base = Path(root or os.getenv("MULTIJ_HOME") or os.getcwd()).expanduser().resolve()
    load_environment(base)

    provider = os.getenv("MULTIJ_PROVIDER", "demo").strip().lower() or "demo"
    if provider not in {"demo", "openai"}:
        raise ValueError("MULTIJ_PROVIDER 只支持 demo 或 openai")

    data_dir = _resolve_dir(base, "MULTIJ_DATA_DIR", "data")
    runs_dir = _resolve_dir(base, "MULTIJ_RUNS_DIR", "runs")
    settings = Settings(
        root=base,
        data_dir=data_dir,
        runs_dir=runs_dir,
        provider=provider,
        api_key=os.getenv("MULTIJ_API_KEY", "").strip(),
        base_url=os.getenv("MULTIJ_BASE_URL", "https://api.deepseek.com/v1").strip().rstrip("/"),
        model=os.getenv("MULTIJ_MODEL", "deepseek-chat").strip() or "deepseek-chat",
        temperature=_read_float("MULTIJ_TEMPERATURE", 0.2),
        max_turns=max(4, _read_int("MULTIJ_MAX_TURNS", 16)),
        max_rework_cycles=max(0, _read_int("MULTIJ_MAX_REWORK_CYCLES", 2)),
        request_timeout=max(5.0, _read_float("MULTIJ_REQUEST_TIMEOUT", 180.0)),
        host=os.getenv("MULTIJ_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_read_int("MULTIJ_PORT", 8787),
        deploy_host=os.getenv("MULTIJ_DEPLOY_HOST", "127.0.0.1").strip() or "127.0.0.1",
        deploy_port=_read_int("MULTIJ_DEPLOY_PORT", 8765),
    )
    if settings.provider == "openai" and not settings.base_url.startswith(("http://", "https://")):
        raise ValueError("MULTIJ_BASE_URL 必须以 http:// 或 https:// 开头")
    return settings

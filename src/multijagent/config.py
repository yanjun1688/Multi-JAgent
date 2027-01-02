"""Environment-driven configuration.

Only plain environment variables and an optional ``.env`` file in the project
root are used. Secrets never enter the database or the HTTP API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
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
    max_output_tokens: int = 8192
    history_char_budget: int = 120_000
    max_total_tokens: int = 2_000_000
    # DSH-style token-metered context compaction. See subagents/context_mgmt.py.
    context_window_tokens: int = 524_288
    context_threshold_ratio: float = 0.8
    context_headroom_tokens: int = 65_536
    context_retain_ratio: float = 0.16
    context_tool_prune_threshold_chars: int = 8_192
    context_tool_prune_head_chars: int = 4_096
    context_tool_prune_tail_chars: int = 1_024
    context_compaction_retries: int = 1
    context_overflow_retries: int = 1
    context_compaction_enabled: bool = True
    max_turns: int = 16
    request_timeout: float = 180.0
    host: str = "127.0.0.1"
    port: int = 8787
    deploy_host: str = "127.0.0.1"
    deploy_port: int = 8765
    access_token: str = ""
    max_subagent_depth: int = 1
    max_concurrent_subagents: int = 4
    max_concurrent_runs: int = 4
    run_queue_timeout_seconds: int = 30
    max_subagents_per_run: int = 20
    subagent_max_turns: int = 24
    main_agent_max_turns: int = 32
    allow_shell: bool = False
    planner_model: str = ""
    fast_model: str = ""
    # ---- 多模型 Fallback 链（PERF-03）：主模型可恢复失败时切到备用模型。
    # fallback_model 为空即关闭；fallback_base_url / fallback_api_key 为空时
    # 由 provider 层回落主 base_url / api_key。API key 绝不进 public_dict()。
    fallback_model: str = ""
    fallback_base_url: str = ""
    fallback_api_key: str = ""
    max_cost_usd: float = 0.0
    require_approval: bool = False
    sandbox_mode: str = "process"
    docker_image: str = "python:3.11-slim"
    allowed_domains: tuple[str, ...] = ()
    # ---- 用户模块（P3）：自注册 / 会话 / 登录锁定 / Cookie 安全开关
    allow_self_register: bool = True
    session_ttl_hours: int = 12
    lockout_threshold: int = 5
    lockout_minutes: int = 10
    cookie_secure: bool = False
    # ---- 自我迭代（可观测性 / SSE 可靠性）开关
    # 是否把每次 LLM 调用的 usage 记账到 llm_calls 表。
    record_usage: bool = True
    # SSE 首帧 `retry:` 毫秒。dataclass 默认 2000 是为了保持既有首帧契约
    # （tests/test_security_and_context_fixes.py 断言 `retry: 2000`）；
    # 生产路径 load_settings() 的默认值由 MULTIJ_SSE_RETRY_MS 提供（3000）。
    sse_retry_ms: int = 2000
    sse_heartbeat_seconds: int = 10
    sse_poll_running_ms: int = 150
    sse_poll_idle_ms: int = 450
    # 浏览器端跨域白名单（空 = 完全不注册 CORSMiddleware）。
    allowed_origins: list[str] = field(default_factory=list)
    # 登录失败限流（内存滑窗）：按失败次数计，<=0 表示关闭。
    login_rate_limit: int = 20
    login_rate_window_seconds: int = 60
    # 防虚报：finish_task 的三道确定性完成门禁（load_settings 默认：非 demo provider 开启）。
    completion_gates_enabled: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "multijagent.db"

    @property
    def is_demo(self) -> bool:
        return self.provider == "demo"

    @property
    def fallback_enabled(self) -> bool:
        """True when a fallback model is configured (empty string disables it)."""
        return bool(self.fallback_model.strip())

    def public_dict(self) -> dict:
        """Safe-to-display configuration; never includes the API key."""
        return {
            "provider": self.provider,
            "model": "scripted-subagent-v1" if self.is_demo else self.model,
            "base_url": None if self.is_demo else self.base_url,
            "api_key_configured": bool(self.api_key),
            # 多模型 fallback：只暴露模型名与 base_url（可为空串），绝不输出 api_key。
            "fallback_model": self.fallback_model,
            "fallback_base_url": self.fallback_base_url,
            "fallback_enabled": self.fallback_enabled,
            "fallback_api_key_configured": bool(self.fallback_api_key),
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
            "history_char_budget": self.history_char_budget,
            "context_window_tokens": self.context_window_tokens,
            "context_threshold_ratio": self.context_threshold_ratio,
            "context_headroom_tokens": self.context_headroom_tokens,
            "context_retain_ratio": self.context_retain_ratio,
            "context_tool_prune_threshold_chars": self.context_tool_prune_threshold_chars,
            "context_tool_prune_head_chars": self.context_tool_prune_head_chars,
            "context_tool_prune_tail_chars": self.context_tool_prune_tail_chars,
            "context_compaction_retries": self.context_compaction_retries,
            "context_overflow_retries": self.context_overflow_retries,
            "context_compaction_enabled": self.context_compaction_enabled,
            "max_total_tokens": self.max_total_tokens,
            "max_turns": self.max_turns,
            "deploy_host": self.deploy_host,
            "deploy_port": self.deploy_port,
            "auth_required": bool(self.access_token),
            "max_subagent_depth": self.max_subagent_depth,
            "max_concurrent_subagents": self.max_concurrent_subagents,
            "max_concurrent_runs": self.max_concurrent_runs,
            "run_queue_timeout_seconds": self.run_queue_timeout_seconds,
            "record_usage": self.record_usage,
            "sse_retry_ms": self.sse_retry_ms,
            "sse_heartbeat_seconds": self.sse_heartbeat_seconds,
            "sse_poll_running_ms": self.sse_poll_running_ms,
            "sse_poll_idle_ms": self.sse_poll_idle_ms,
            "allowed_origins": list(self.allowed_origins),
            "login_rate_limit": self.login_rate_limit,
            "login_rate_window_seconds": self.login_rate_window_seconds,
            "completion_gates_enabled": self.completion_gates_enabled,
            "max_subagents_per_run": self.max_subagents_per_run,
            "subagent_max_turns": self.subagent_max_turns,
            "main_agent_max_turns": self.main_agent_max_turns,
            "allow_shell": self.allow_shell,
            "planner_model": self.planner_model,
            "fast_model": self.fast_model,
            "max_cost_usd": self.max_cost_usd,
            "require_approval": self.require_approval,
            "sandbox_mode": self.sandbox_mode,
            "docker_image": self.docker_image,
            "allowed_domains": list(self.allowed_domains),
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


def _read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _read_int_alias(names: tuple[str, ...], default: int) -> int:
    for name in names:
        raw = os.getenv(name)
        if raw is not None and raw.strip():
            try:
                return int(raw)
            except ValueError as exc:
                raise ValueError(f"环境变量 {name} 必须是整数，当前值: {raw!r}") from exc
    return default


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

    # LLM_* names are the generic DeepSeek/Harness-style configuration. They take
    # precedence over MULTIJ_* aliases so operators can keep one shared .env.
    explicit_provider = os.getenv("MULTIJ_PROVIDER", "").strip().lower()
    llm_configured = any(
        os.getenv(name, "").strip() for name in ("LLM_API_KEY", "LLM_MODEL_NAME", "LLM_BASE_URL")
    )
    provider = explicit_provider or ("openai" if llm_configured else "demo")
    if provider not in {"demo", "openai"}:
        raise ValueError("MULTIJ_PROVIDER 只支持 demo 或 openai")

    data_dir = _resolve_dir(base, "MULTIJ_DATA_DIR", "data")
    runs_dir = _resolve_dir(base, "MULTIJ_RUNS_DIR", "runs")
    settings = Settings(
        root=base,
        data_dir=data_dir,
        runs_dir=runs_dir,
        provider=provider,
        api_key=(os.getenv("LLM_API_KEY", "").strip() or os.getenv("MULTIJ_API_KEY", "").strip()),
        base_url=(
            os.getenv("LLM_BASE_URL", "").strip()
            or os.getenv("MULTIJ_BASE_URL", "").strip()
            or "https://api.deepseek.com/v1"
        ).rstrip("/"),
        model=(
            os.getenv("LLM_MODEL_NAME", "").strip()
            or os.getenv("MULTIJ_MODEL", "").strip()
            or "deepseek-chat"
        ),
        temperature=_read_float("MULTIJ_TEMPERATURE", 0.2),
        max_output_tokens=max(
            256,
            _read_int_alias(("LLM_MAX_OUTPUT_TOKENS", "MULTIJ_MAX_OUTPUT_TOKENS"), 8192),
        ),
        history_char_budget=max(
            20_000,
            _read_int_alias(("LLM_HISTORY_CHAR_BUDGET", "MULTIJ_HISTORY_CHAR_BUDGET"), 120_000),
        ),
        max_total_tokens=max(
            0,
            _read_int_alias(("LLM_MAX_TOTAL_TOKENS", "MULTIJ_MAX_TOTAL_TOKENS"), 2_000_000),
        ),
        context_window_tokens=max(
            1,
            _read_int_alias(("LLM_CONTEXT_WINDOW", "MULTIJ_CONTEXT_WINDOW"), 524_288),
        ),
        context_threshold_ratio=_read_float("LLM_COMPACTION_THRESHOLD_RATIO", 0.8),
        context_headroom_tokens=max(0, _read_int("LLM_COMPACTION_HEADROOM_TOKENS", 65_536)),
        context_retain_ratio=_read_float("LLM_COMPACTION_RETAIN_RATIO", 0.16),
        context_tool_prune_threshold_chars=max(256, _read_int("LLM_TOOL_PRUNE_THRESHOLD_CHARS", 8_192)),
        context_tool_prune_head_chars=max(0, _read_int("LLM_TOOL_PRUNE_HEAD_CHARS", 4_096)),
        context_tool_prune_tail_chars=max(0, _read_int("LLM_TOOL_PRUNE_TAIL_CHARS", 1_024)),
        context_compaction_retries=max(0, _read_int("LLM_COMPACTION_RETRIES", 1)),
        context_overflow_retries=max(0, _read_int("LLM_CONTEXT_OVERFLOW_RETRIES", 1)),
        context_compaction_enabled=_read_bool("MULTIJ_CONTEXT_COMPACTION", True),
        max_turns=max(4, _read_int("MULTIJ_MAX_TURNS", 16)),
        request_timeout=max(5.0, _read_float("MULTIJ_REQUEST_TIMEOUT", 180.0)),
        host=os.getenv("MULTIJ_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_read_int("MULTIJ_PORT", 8787),
        deploy_host=os.getenv("MULTIJ_DEPLOY_HOST", "127.0.0.1").strip() or "127.0.0.1",
        deploy_port=_read_int("MULTIJ_DEPLOY_PORT", 8765),
        access_token=os.getenv("MULTIJ_ACCESS_TOKEN", "").strip(),
        max_subagent_depth=max(1, _read_int("MULTIJ_MAX_SUBAGENT_DEPTH", 1)),
        max_concurrent_subagents=max(1, _read_int("MULTIJ_MAX_CONCURRENT_SUBAGENTS", 4)),
        max_concurrent_runs=max(1, _read_int("MULTIJ_MAX_CONCURRENT_RUNS", 4)),
        run_queue_timeout_seconds=max(1, _read_int("MULTIJ_RUN_QUEUE_TIMEOUT_SECONDS", 30)),
        max_subagents_per_run=max(1, _read_int("MULTIJ_MAX_SUBAGENTS_PER_RUN", 20)),
        subagent_max_turns=max(4, _read_int("MULTIJ_SUBAGENT_MAX_TURNS", 24)),
        main_agent_max_turns=max(4, _read_int("MULTIJ_MAIN_AGENT_MAX_TURNS", 32)),
        allow_shell=_read_bool("MULTIJ_ALLOW_SHELL", False),
        planner_model=(os.getenv("LLM_PLANNER_MODEL", "").strip() or os.getenv("MULTIJ_PLANNER_MODEL", "").strip()),
        fast_model=(os.getenv("LLM_FAST_MODEL", "").strip() or os.getenv("MULTIJ_FAST_MODEL", "").strip()),
        # 多模型 Fallback 链（optional）：MULTIJ_FALLBACK_* 优先，回退 LLM_FALLBACK_*。
        fallback_model=(
            os.getenv("MULTIJ_FALLBACK_MODEL", "").strip()
            or os.getenv("LLM_FALLBACK_MODEL", "").strip()
        ),
        fallback_base_url=(
            os.getenv("MULTIJ_FALLBACK_BASE_URL", "").strip()
            or os.getenv("LLM_FALLBACK_BASE_URL", "").strip()
        ).rstrip("/"),
        fallback_api_key=(
            os.getenv("MULTIJ_FALLBACK_API_KEY", "").strip()
            or os.getenv("LLM_FALLBACK_API_KEY", "").strip()
        ),
        max_cost_usd=max(0.0, _read_float("LLM_MAX_COST_USD", _read_float("MULTIJ_MAX_COST_USD", 0.0))),
        # 除离线 DemoProvider 外默认开启审批（Demo 必须保持关闭，否则离线测试会卡在审批等待）。
        require_approval=_read_bool(
            "MULTIJ_REQUIRE_APPROVAL",
            (provider != "demo") and not _read_bool("MULTIJ_AUTO_APPROVE", False),
        ),
        sandbox_mode=(os.getenv("MULTIJ_SANDBOX_MODE", "process").strip().lower() or "process"),
        docker_image=(os.getenv("MULTIJ_DOCKER_IMAGE", "python:3.11-slim").strip() or "python:3.11-slim"),
        allowed_domains=tuple(
            d.strip().lower()
            for d in os.getenv("MULTIJ_ALLOWED_DOMAINS", "").split(",")
            if d.strip()
        ),
        allow_self_register=_read_bool("MULTIJ_ALLOW_SELF_REGISTER", True),
        session_ttl_hours=max(1, _read_int("MULTIJ_SESSION_TTL_HOURS", 12)),
        lockout_threshold=max(2, _read_int("MULTIJ_LOCKOUT_THRESHOLD", 5)),
        lockout_minutes=max(1, _read_int("MULTIJ_LOCKOUT_MINUTES", 10)),
        cookie_secure=_read_bool("MULTIJ_COOKIE_SECURE", False),
        record_usage=_read_bool("MULTIJ_RECORD_USAGE", True),
        sse_retry_ms=max(0, _read_int("MULTIJ_SSE_RETRY_MS", 3000)),
        sse_heartbeat_seconds=max(1, _read_int("MULTIJ_SSE_HEARTBEAT_SECONDS", 10)),
        sse_poll_running_ms=max(10, _read_int("MULTIJ_SSE_POLL_RUNNING_MS", 150)),
        sse_poll_idle_ms=max(10, _read_int("MULTIJ_SSE_POLL_IDLE_MS", 450)),
        # 浏览器跨域白名单：逗号分隔，去空去空格；绝不接受通配 `*`。
        allowed_origins=[
            origin
            for origin in (
                item.strip() for item in os.getenv("MULTIJ_ALLOWED_ORIGINS", "").split(",")
            )
            if origin and origin != "*"
        ],
        login_rate_limit=max(0, _read_int("MULTIJ_LOGIN_RATE_LIMIT", 20)),
        login_rate_window_seconds=max(1, _read_int("MULTIJ_LOGIN_RATE_WINDOW_SECONDS", 60)),
        completion_gates_enabled=_read_bool("MULTIJ_COMPLETION_GATES", provider != "demo"),
    )
    if settings.provider == "openai" and not settings.base_url.startswith(("http://", "https://")):
        raise ValueError("MULTIJ_BASE_URL 必须以 http:// 或 https:// 开头")
    return settings

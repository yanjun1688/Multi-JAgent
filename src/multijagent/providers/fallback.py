"""Multi-model fallback chain (PERF-03).

``FallbackProvider`` wraps a primary :class:`LLMProvider` and transparently
switches to a backup provider when the primary fails with a *recoverable*
transport / quota error (HTTP 429, 5xx, timeout, connection reset, rate limit).

Errors that must never be masked are re-raised untouched:

* :class:`ContextWindowExceeded` — the runtime must run its own context
  compaction / overflow recovery; swapping models would hide a context problem.
* :class:`StreamCancelled` — the run was cancelled by the operator.
* parameter / auth 4xx (400/401/403/404/413/422) — a different model will not fix
  a malformed request or a bad API key.

The classifier is deliberately conservative: anything it cannot prove to be a
transient failure is treated as fatal (fail loudly rather than silently degrade).
"""

from __future__ import annotations

import http.client
import logging
import re
import socket
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.error import URLError

from .base import (
    ContextWindowExceeded,
    LLMProvider,
    LLMResponse,
    ProviderError,
    StreamCancelled,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..config import Settings

logger = logging.getLogger(__name__)

#: Maximum length of the ``reason`` string sent to ``on_fallback`` (contract: <= 200).
_MAX_REASON_CHARS = 200

# HTTP status codes that mean "another provider/model may work right now".
_RECOVERABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 507, 509, 520, 522, 524})
# HTTP status codes that describe a broken request / bad credentials.
_FATAL_STATUS = frozenset({400, 401, 402, 403, 404, 405, 406, 410, 411, 413, 414, 415, 422})

_STATUS_IN_TEXT_RE = re.compile(r"\b([45]\d{2})\b")

# Context-window overflow wording (mirrors providers/openai_compat.py).
_OVERFLOW_MARKERS = (
    "context_length_exceeded",
    "maximum context length",
    "context window",
    "context length",
    "too many tokens",
    "prompt is too long",
    "input length",
    "上下文长度",
    "上下文窗口",
    "超出最大上下文",
)

# Request / credential wording -> never switch.
_FATAL_TEXT_MARKERS = (
    "invalid api key",
    "incorrect api key",
    "invalid_api_key",
    "api key is invalid",
    "unauthorized",
    "authentication failed",
    "permission denied",
    "invalid_request_error",
    "model not found",
    "unsupported model",
)

# Transient wording -> switch.
_RECOVERABLE_TEXT_MARKERS = (
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "temporarily unavailable",
    "service unavailable",
    "overloaded",
    "server_error",
    "internal server error",
    "bad gateway",
    "gateway timeout",
    "timed out",
    "timeout",
    "time out",
    "connection reset",
    "connection refused",
    "connection aborted",
    "connection error",
    "connection failed",
    "remote disconnected",
    "remotedisconnected",
    "模型服务连接失败",
    "限流",
    "服务不可用",
    "服务暂不可用",
    "超时",
)

# Class-name fragments used as a last-resort hint for third-party transport errors.
_NETWORK_NAME_HINTS = ("timeout", "connect", "transport", "network", "protocol", "unavailable")

_STDLIB_NETWORK_ERRORS: tuple[type[BaseException], ...] = (
    TimeoutError,
    socket.timeout,
    ConnectionError,
    URLError,
    socket.gaierror,
    socket.herror,
    http.client.HTTPException,
)


def _build_network_error_types() -> tuple[type[BaseException], ...]:
    """Add httpx transport error types when httpx is importable (it is a dependency)."""
    types: tuple[type[BaseException], ...] = _STDLIB_NETWORK_ERRORS
    try:  # pragma: no cover - depends on optional import
        import httpx
    except Exception:  # pragma: no cover
        return types
    for name in (
        "TimeoutException",
        "TransportError",
        "NetworkError",
        "ProtocolError",
        "ProxyError",
        "RemoteProtocolError",
        "ConnectError",
        "ConnectTimeout",
        "ReadError",
        "ReadTimeout",
        "WriteError",
        "WriteTimeout",
        "PoolTimeout",
    ):
        exc_type = getattr(httpx, name, None)
        if isinstance(exc_type, type) and issubclass(exc_type, BaseException):
            types = (*types, exc_type)
    return types


_NETWORK_ERROR_TYPES = _build_network_error_types()


def _exception_chain(exc: BaseException) -> list[BaseException]:
    """Return ``exc`` plus its ``__cause__``/``__context__`` chain (cycle-safe)."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return chain


def _extract_status_code(exc: BaseException) -> int | None:
    """Pull an HTTP status code off any exception in the chain, if present."""
    for item in _exception_chain(exc):
        for attr in ("status_code", "status", "statusCode"):
            raw = getattr(item, attr, None)
            if isinstance(raw, bool):
                continue
            if isinstance(raw, int) and 100 <= raw <= 599:
                return raw
        response = getattr(item, "response", None)
        raw = getattr(response, "status_code", None) if response is not None else None
        if isinstance(raw, int) and 100 <= raw <= 599:
            return raw
    return None


def _error_text(exc: BaseException) -> str:
    """Concatenate the messages of the whole exception chain."""
    parts: list[str] = []
    for item in _exception_chain(exc):
        text = str(item).strip()
        if text and text not in parts:
            parts.append(text)
    return " | ".join(parts)


def _summarize_error(exc: BaseException, limit: int = _MAX_REASON_CHARS) -> str:
    """One-line, length-bounded diagnostic string (never raises)."""
    try:
        text = " ".join(str(exc).split())
    except Exception:  # pragma: no cover - defensive
        text = ""
    if not text:
        text = type(exc).__name__
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def is_recoverable_error(exc: BaseException | None) -> bool:
    """Return True when ``exc`` looks like a transient provider failure.

    Conservative by design: unknown errors return ``False`` so the caller fails
    loudly instead of silently degrading to another model.
    """
    if exc is None or not isinstance(exc, BaseException):
        return False
    if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
        return False

    chain = _exception_chain(exc)
    # Context overflow and cancellation must never trigger a model switch.
    if any(isinstance(item, (ContextWindowExceeded, StreamCancelled)) for item in chain):
        return False

    status = _extract_status_code(exc)
    if status is not None:
        if status in _RECOVERABLE_STATUS:
            return True
        if status in _FATAL_STATUS or 400 <= status < 500:
            return False

    text = _error_text(exc)
    lowered = text.lower()

    codes = {int(match) for match in _STATUS_IN_TEXT_RE.findall(text)}
    if codes & _FATAL_STATUS:
        return False
    if any(marker in lowered for marker in _OVERFLOW_MARKERS):
        return False
    if any(marker in lowered for marker in _FATAL_TEXT_MARKERS):
        return False
    if codes & _RECOVERABLE_STATUS:
        return True
    if any(marker in lowered for marker in _RECOVERABLE_TEXT_MARKERS):
        return True

    for item in chain:
        if isinstance(item, _NETWORK_ERROR_TYPES):
            return True
        name = type(item).__name__.lower()
        if any(hint in name for hint in _NETWORK_NAME_HINTS):
            return True
    return False


class FallbackProvider(LLMProvider):
    """Primary/backup provider pair with recoverable-error failover.

    ``name``/``model`` keep reporting the **primary** model so billing, labels
    (``provider_model_label``) and transcripts stay stable; ``last_model`` and
    ``last_used_fallback`` tell the caller which model actually answered.
    """

    name = "fallback"

    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider,
        *,
        on_fallback: Callable[[dict[str, Any]], None] | None = None,
        recoverable: Callable[[BaseException], bool] | None = None,
    ) -> None:
        if primary is None or fallback is None:
            raise ValueError("FallbackProvider 需要 primary 与 fallback 两个 provider")
        self.primary = primary
        self.fallback = fallback
        self._on_fallback = on_fallback
        self._recoverable = recoverable or is_recoverable_error
        self._lock = threading.Lock()
        self._last_model = self._model_of(primary)
        self._last_used_fallback = False
        self._fallback_used_count = 0

    # ---- introspection -----------------------------------------------------
    @staticmethod
    def _model_of(provider: LLMProvider) -> str:
        return str(getattr(provider, "model", "") or "unknown")

    @property
    def model(self) -> str:
        """Primary model name (kept stable for labels/billing)."""
        return self._model_of(self.primary)

    @property
    def fallback_model(self) -> str:
        """Backup model name."""
        return self._model_of(self.fallback)

    @property
    def last_model(self) -> str:
        """Model that served the most recent successful call."""
        with self._lock:
            return self._last_model

    @property
    def last_used_fallback(self) -> bool:
        """Whether the most recent successful call used the backup provider."""
        with self._lock:
            return self._last_used_fallback

    @property
    def fallback_used_count(self) -> int:
        """How many times this provider switched to the backup model."""
        with self._lock:
            return self._fallback_used_count

    # ---- hooks -------------------------------------------------------------
    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        for provider in (self.primary, self.fallback):
            try:
                provider.begin_agent(agent_id, agent_type, role)
            except Exception:  # noqa: BLE001 - hooks must not break the turn
                logger.debug("begin_agent 透传失败: %s", type(provider).__name__, exc_info=True)

    def close(self) -> None:
        for provider in (self.primary, self.fallback):
            try:
                provider.close()
            except Exception:  # noqa: BLE001 - closing both is best-effort
                logger.debug("provider 关闭失败: %s", type(provider).__name__, exc_info=True)

    # ---- internals ---------------------------------------------------------
    def _record_success(self, *, used_fallback: bool) -> None:
        model = self._model_of(self.fallback if used_fallback else self.primary)
        with self._lock:
            self._last_model = model
            self._last_used_fallback = used_fallback
            if used_fallback:
                self._fallback_used_count += 1

    def _notify(self, *, stage: str, exc: BaseException) -> None:
        payload: dict[str, Any] = {
            "from_model": self._model_of(self.primary),
            "to_model": self._model_of(self.fallback),
            "reason": _summarize_error(exc),
            "error_type": type(exc).__name__,
            "stage": stage,
        }
        logger.warning(
            "多模型 fallback 切换 [%s]: %s -> %s (%s: %s)",
            stage,
            payload["from_model"],
            payload["to_model"],
            payload["error_type"],
            payload["reason"],
        )
        callback = self._on_fallback
        if callback is None:
            return
        try:
            callback(dict(payload))
        except Exception:  # noqa: BLE001 - observability must not break failover
            logger.debug("on_fallback 回调抛错已忽略", exc_info=True)

    def _both_failed(self, primary_exc: BaseException, fallback_exc: BaseException) -> ProviderError:
        return ProviderError(
            "主模型与备用模型均调用失败："
            f"主模型 {self._model_of(self.primary)} {type(primary_exc).__name__}: "
            f"{_summarize_error(primary_exc)}；"
            f"备用模型 {self._model_of(self.fallback)} {type(fallback_exc).__name__}: "
            f"{_summarize_error(fallback_exc)}"
        )

    # ---- LLMProvider API ---------------------------------------------------
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        try:
            response = self.primary.chat(messages, tools)
        except BaseException as exc:  # noqa: BLE001 - classified below
            if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
                raise
            if not self._recoverable(exc):
                raise
            self._notify(stage="chat", exc=exc)
            try:
                response = self.fallback.chat(messages, tools)
            except BaseException as fallback_exc:  # noqa: BLE001
                if isinstance(fallback_exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
                    raise
                # Chain the *primary* failure so the root cause stays diagnosable.
                raise self._both_failed(exc, fallback_exc) from exc
            self._record_success(used_fallback=True)
            return response
        self._record_success(used_fallback=False)
        return response

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> LLMResponse:
        emitted = False

        def _sink(delta: dict[str, Any]) -> None:
            nonlocal emitted
            emitted = True
            if on_delta is not None:
                on_delta(delta)

        try:
            response = self.primary.chat_stream(
                messages, tools, on_delta=_sink, is_cancelled=is_cancelled
            )
        except BaseException as exc:  # noqa: BLE001 - classified below
            if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
                raise
            if not self._recoverable(exc):
                raise
            if emitted:
                # Content already reached the sink: switching would duplicate it.
                logger.warning(
                    "流式响应已输出 %s 的 delta 后失败，放弃 fallback 切换: %s: %s",
                    self._model_of(self.primary),
                    type(exc).__name__,
                    _summarize_error(exc),
                )
                raise
            self._notify(stage="chat_stream", exc=exc)
            try:
                response = self.fallback.chat_stream(
                    messages, tools, on_delta=on_delta, is_cancelled=is_cancelled
                )
            except BaseException as fallback_exc:  # noqa: BLE001
                if isinstance(fallback_exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
                    raise
                raise self._both_failed(exc, fallback_exc) from exc
            self._record_success(used_fallback=True)
            return response
        self._record_success(used_fallback=False)
        return response


def build_fallback_provider(
    settings: Settings,
    *,
    primary: LLMProvider | None = None,
    model_override: str | None = None,
    on_fallback: Callable[[dict[str, Any]], None] | None = None,
    recoverable: Callable[[BaseException], bool] | None = None,
) -> FallbackProvider | None:
    """Build a :class:`FallbackProvider` from ``settings``; ``None`` when disabled.

    ``settings.fallback_model`` empty (or whitespace) disables the chain.
    ``fallback_base_url`` / ``fallback_api_key`` fall back to the primary
    ``base_url`` / ``api_key`` so a same-gateway backup model only needs one env var.
    """
    from .openai_compat import OpenAICompatibleProvider  # local: keeps import graph acyclic

    fallback_model = str(getattr(settings, "fallback_model", "") or "").strip()
    if not fallback_model:
        return None

    if primary is None:
        primary = OpenAICompatibleProvider(
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=(model_override or settings.model),
            temperature=settings.temperature,
            timeout=settings.request_timeout,
            max_tokens=settings.max_output_tokens,
        )

    fallback_base_url = str(getattr(settings, "fallback_base_url", "") or "").strip()
    fallback_api_key = str(getattr(settings, "fallback_api_key", "") or "").strip()
    fallback = OpenAICompatibleProvider(
        api_key=(fallback_api_key or settings.api_key),
        base_url=(fallback_base_url or settings.base_url),
        model=fallback_model,
        temperature=settings.temperature,
        timeout=settings.request_timeout,
        max_tokens=settings.max_output_tokens,
    )
    return FallbackProvider(
        primary=primary,
        fallback=fallback,
        on_fallback=on_fallback,
        recoverable=recoverable,
    )


__all__ = [
    "FallbackProvider",
    "build_fallback_provider",
    "is_recoverable_error",
]

"""PERF-03: multi-model fallback chain (providers/fallback.py + config + factory).

Covers:
1. primary success never touches the fallback
2. recoverable failures (429 / 5xx / timeout / connection / rate-limit text) switch
3. ContextWindowExceeded / StreamCancelled / 400 / 401 never switch
4. both providers failing -> ProviderError chained to the primary error
5. chat_stream only fails over when nothing was emitted yet
6. is_recoverable_error truth table
7. configuration + provider factory wiring
"""

from __future__ import annotations

import copy
import socket
from typing import Any
from urllib.error import URLError

import pytest

from multijagent.config import load_settings
from multijagent.providers import FallbackProvider, create_provider, create_subagent_provider
from multijagent.providers.base import (
    ContextWindowExceeded,
    LLMProvider,
    LLMResponse,
    ProviderError,
    StreamCancelled,
)
from multijagent.providers.fallback import build_fallback_provider, is_recoverable_error
from multijagent.providers.openai_compat import OpenAICompatibleProvider


# --------------------------------------------------------------------------- #
# test doubles
# --------------------------------------------------------------------------- #
class FakeProvider(LLMProvider):
    """Minimal LLMProvider double that records calls and can be told to fail."""

    name = "fake"

    def __init__(
        self,
        model: str,
        *,
        error: BaseException | None = None,
        content: str = "ok",
        stream_deltas: tuple[str, ...] = (),
        stream_error: BaseException | None = None,
        stream_error_after_deltas: bool = False,
    ) -> None:
        self.model = model
        self._error = error
        self._content = content
        self._stream_deltas = stream_deltas
        self._stream_error = stream_error
        self._stream_error_after_deltas = stream_error_after_deltas
        self.chat_calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []
        self.begin_agent_calls: list[tuple[str, str, str]] = []
        self.close_calls = 0

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        # Snapshot the inputs so tests can prove the payload was not rewritten.
        self.chat_calls.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        if self._error is not None:
            raise self._error
        return LLMResponse(
            content=f"{self.model}:{self._content}",
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        )

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_delta=None,
        is_cancelled=None,
    ) -> LLMResponse:
        self.stream_calls.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        if self._stream_error is not None and not self._stream_error_after_deltas:
            raise self._stream_error
        emitted: list[str] = []
        for text in self._stream_deltas:
            if on_delta is not None:
                on_delta({"kind": "content", "text": text})
            emitted.append(text)
        if self._stream_error is not None and self._stream_error_after_deltas:
            raise self._stream_error
        return LLMResponse(content="".join(emitted) or f"{self.model}:stream-ok")

    def begin_agent(self, agent_id: str, agent_type: str, role: str) -> None:
        self.begin_agent_calls.append((agent_id, agent_type, role))

    def close(self) -> None:
        self.close_calls += 1


class StatusError(ProviderError):
    """Custom error carrying an HTTP status code attribute."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


MESSAGES = [
    {"role": "system", "content": "你是工程师"},
    {"role": "user", "content": "实现功能"},
]
TOOLS = [
    {
        "type": "function",
        "function": {"name": "write_file", "description": "写文件", "parameters": {"type": "object"}},
    }
]


def _pair(**primary_kwargs) -> tuple[FakeProvider, FakeProvider]:
    primary = FakeProvider("primary-model", **primary_kwargs)
    fallback = FakeProvider("backup-model", content="backup")
    return primary, fallback


# --------------------------------------------------------------------------- #
# 1. happy path
# --------------------------------------------------------------------------- #
def test_primary_success_does_not_touch_fallback(make_settings) -> None:
    primary, fallback = _pair()
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    response = provider.chat(MESSAGES, TOOLS)

    assert response.content == "primary-model:ok"
    assert len(primary.chat_calls) == 1
    assert fallback.chat_calls == []
    assert provider.last_model == "primary-model"
    assert provider.last_used_fallback is False
    assert provider.fallback_used_count == 0
    assert events == []
    # `model` keeps pointing at the primary for labels/billing.
    assert provider.model == "primary-model"
    assert provider.fallback_model == "backup-model"
    assert provider.name == "fallback"
    assert isinstance(provider, LLMProvider)


# --------------------------------------------------------------------------- #
# 2. recoverable failures switch to the backup model
# --------------------------------------------------------------------------- #
RECOVERABLE_ERRORS = [
    pytest.param(StatusError("模型服务 HTTP 429: 请求被限流", 429), id="status-429"),
    pytest.param(StatusError("模型服务 HTTP 503: 模型返回了错误", 503), id="status-503"),
    pytest.param(ProviderError("模型服务 HTTP 502: bad gateway"), id="text-502"),
    pytest.param(ProviderError("模型服务 HTTP 500: internal error"), id="text-500"),
    pytest.param(ProviderError("upstream temporarily unavailable"), id="text-unavailable"),
    pytest.param(TimeoutError("请求超时"), id="timeout"),
    pytest.param(socket.timeout("socket timed out"), id="socket-timeout"),  # noqa: UP041 - 显式覆盖 socket.timeout 别名
    pytest.param(ConnectionError("connection reset by peer"), id="connection-error"),
    pytest.param(ProviderError("模型服务连接失败: ConnectError: connect failed"), id="connect-wrapped"),
]


@pytest.mark.parametrize("error", RECOVERABLE_ERRORS)
def test_recoverable_error_switches_to_fallback(error: BaseException) -> None:
    primary, fallback = _pair(error=error)
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    response = provider.chat(MESSAGES, TOOLS)

    assert response.content == "backup-model:backup"
    assert len(primary.chat_calls) == 1
    assert len(fallback.chat_calls) == 1
    assert provider.last_model == "backup-model"
    assert provider.last_used_fallback is True
    assert provider.fallback_used_count == 1
    # `model` still reports the primary model so labels/billing stay stable.
    assert provider.model == "primary-model"

    assert len(events) == 1
    payload = events[0]
    assert payload["from_model"] == "primary-model"
    assert payload["to_model"] == "backup-model"
    assert payload["error_type"] == type(error).__name__
    assert payload["stage"] == "chat"
    assert payload["reason"]
    assert len(payload["reason"]) <= 200

    # The backup received byte-identical messages/tools (nothing rewritten).
    assert fallback.chat_calls[0]["messages"] == MESSAGES
    assert fallback.chat_calls[0]["tools"] == TOOLS
    assert primary.chat_calls[0]["messages"] == MESSAGES


def test_repeated_switches_accumulate_counter() -> None:
    primary, fallback = _pair(error=StatusError("HTTP 503", 503))
    provider = FallbackProvider(primary, fallback)

    provider.chat(MESSAGES, TOOLS)
    provider.chat(MESSAGES, TOOLS)
    provider.chat(MESSAGES, TOOLS)

    assert provider.fallback_used_count == 3
    assert len(fallback.chat_calls) == 3


def test_reason_is_truncated_to_200_chars() -> None:
    huge = ProviderError("HTTP 503 " + "x" * 5_000)
    primary, fallback = _pair(error=huge)
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    provider.chat(MESSAGES, TOOLS)

    assert len(events[0]["reason"]) == 200


# --------------------------------------------------------------------------- #
# 3. never switch on non-recoverable errors
# --------------------------------------------------------------------------- #
def test_context_window_exceeded_is_never_switched() -> None:
    error = ContextWindowExceeded("模型上下文窗口溢出: maximum context length exceeded")
    primary, fallback = _pair(error=error)
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    with pytest.raises(ContextWindowExceeded) as excinfo:
        provider.chat(MESSAGES, TOOLS)

    assert excinfo.value is error  # re-raised untouched
    assert fallback.chat_calls == []
    assert events == []
    assert provider.fallback_used_count == 0
    assert provider.last_used_fallback is False


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(StreamCancelled("运行已取消"), id="stream-cancelled"),
        pytest.param(StatusError("模型服务 HTTP 400: 请求未被模型接受", 400), id="status-400"),
        pytest.param(StatusError("模型服务 HTTP 401: 请检查 LLM_API_KEY", 401), id="status-401"),
        pytest.param(StatusError("模型服务 HTTP 403: forbidden", 403), id="status-403"),
        pytest.param(StatusError("模型服务 HTTP 404: model not found", 404), id="status-404"),
        pytest.param(StatusError("模型服务 HTTP 422: unprocessable", 422), id="status-422"),
        pytest.param(ProviderError("模型服务 HTTP 401: invalid api key"), id="text-401"),
        pytest.param(ProviderError("模型服务 HTTP 400: bad request"), id="text-400"),
        pytest.param(ProviderError("模型响应缺少 choices: {}"), id="unknown-provider-error"),
        pytest.param(ValueError("随便一个未知错误"), id="unknown-error"),
    ],
)
def test_non_recoverable_errors_are_not_switched(error: BaseException) -> None:
    primary, fallback = _pair(error=error)
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    with pytest.raises(type(error)) as excinfo:
        provider.chat(MESSAGES, TOOLS)

    assert excinfo.value is error
    assert fallback.chat_calls == []
    assert events == []
    assert provider.fallback_used_count == 0


def test_context_overflow_text_inside_generic_provider_error_is_not_switched() -> None:
    # A gateway may return 400 with overflow text; openai_compat maps it to
    # ContextWindowExceeded, but a hand-built ProviderError must behave the same.
    error = ProviderError("模型的 maximum context length 超出限制")
    primary, fallback = _pair(error=error)
    provider = FallbackProvider(primary, fallback)

    with pytest.raises(ProviderError):
        provider.chat(MESSAGES, TOOLS)

    assert fallback.chat_calls == []


# --------------------------------------------------------------------------- #
# 4. both providers fail
# --------------------------------------------------------------------------- #
def test_both_fail_raises_provider_error_chained_to_primary() -> None:
    primary_error = StatusError("模型服务 HTTP 503: primary down", 503)
    primary, fallback = _pair(error=primary_error)
    fallback._error = StatusError("模型服务 HTTP 500: backup down", 500)
    provider = FallbackProvider(primary, fallback)

    with pytest.raises(ProviderError) as excinfo:
        provider.chat(MESSAGES, TOOLS)

    raised = excinfo.value
    assert not isinstance(raised, ContextWindowExceeded)
    assert raised.__cause__ is primary_error
    assert "primary-model" in str(raised)
    assert "backup-model" in str(raised)
    assert "503" in str(raised)
    # Failure must not be counted as a successful failover.
    assert provider.fallback_used_count == 0
    assert provider.last_used_fallback is False
    assert provider.last_model == "primary-model"


def test_custom_recoverable_predicate_overrides_default() -> None:
    primary, fallback = _pair(error=ValueError("custom"))
    provider = FallbackProvider(
        primary,
        fallback,
        recoverable=lambda exc: isinstance(exc, ValueError),
    )

    response = provider.chat(MESSAGES, TOOLS)

    assert response.content == "backup-model:backup"
    assert provider.last_used_fallback is True


# --------------------------------------------------------------------------- #
# 5. chat_stream failover rules
# --------------------------------------------------------------------------- #
def test_chat_stream_switches_when_nothing_was_emitted() -> None:
    primary = FakeProvider(
        "primary-model",
        stream_error=StatusError("模型服务 HTTP 502: bad gateway", 502),
    )
    fallback = FakeProvider("backup-model", stream_deltas=("备", "用"))
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    collected: list[dict[str, Any]] = []
    response = provider.chat_stream(MESSAGES, TOOLS, on_delta=collected.append)

    assert response.content == "备用"
    assert collected == [
        {"kind": "content", "text": "备"},
        {"kind": "content", "text": "用"},
    ]
    assert len(primary.stream_calls) == 1
    assert len(fallback.stream_calls) == 1
    assert provider.last_model == "backup-model"
    assert provider.last_used_fallback is True
    assert provider.fallback_used_count == 1
    assert events[0]["stage"] == "chat_stream"
    assert events[0]["from_model"] == "primary-model"
    assert events[0]["to_model"] == "backup-model"
    assert fallback.stream_calls[0]["messages"] == MESSAGES
    assert fallback.stream_calls[0]["tools"] == TOOLS


def test_chat_stream_does_not_switch_after_deltas_were_emitted() -> None:
    error = StatusError("流式响应中断 HTTP 503", 503)
    primary = FakeProvider(
        "primary-model",
        stream_deltas=("半截", "内容"),
        stream_error=error,
        stream_error_after_deltas=True,
    )
    fallback = FakeProvider("backup-model", stream_deltas=("备",))
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    collected: list[dict[str, Any]] = []
    with pytest.raises(StatusError) as excinfo:
        provider.chat_stream(MESSAGES, TOOLS, on_delta=collected.append)

    assert excinfo.value is error
    # Backup must never be called: that would duplicate already-streamed content.
    assert fallback.stream_calls == []
    assert fallback.chat_calls == []
    assert events == []
    assert provider.fallback_used_count == 0
    assert provider.last_used_fallback is False
    assert [d["text"] for d in collected] == ["半截", "内容"]


def test_chat_stream_passthrough_primary_success() -> None:
    primary = FakeProvider("primary-model", stream_deltas=("主", "模型"))
    fallback = FakeProvider("backup-model", stream_deltas=("备",))
    events: list[dict[str, Any]] = []
    provider = FallbackProvider(primary, fallback, on_fallback=events.append)

    collected: list[dict[str, Any]] = []
    response = provider.chat_stream(MESSAGES, TOOLS, on_delta=collected.append)

    assert response.content == "主模型"
    assert fallback.stream_calls == []
    assert events == []
    assert provider.last_model == "primary-model"
    assert provider.last_used_fallback is False
    assert provider.fallback_used_count == 0


def test_chat_stream_both_fail_chains_primary_error() -> None:
    primary_error = StatusError("模型服务 HTTP 503: primary down", 503)
    primary = FakeProvider("primary-model", stream_error=primary_error)
    fallback = FakeProvider(
        "backup-model",
        stream_error=StatusError("模型服务 HTTP 500: backup down", 500),
    )
    provider = FallbackProvider(primary, fallback)

    with pytest.raises(ProviderError) as excinfo:
        provider.chat_stream(MESSAGES, TOOLS)

    assert excinfo.value.__cause__ is primary_error


# --------------------------------------------------------------------------- #
# 6. is_recoverable_error truth table
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # --- recoverable -------------------------------------------------
        (StatusError("429", 429), True),
        (StatusError("503", 503), True),
        (StatusError("500", 500), True),
        (StatusError("502", 502), True),
        (StatusError("504", 504), True),
        (ProviderError("模型服务 HTTP 429: 请求被限流，请稍后重试"), True),
        (ProviderError("模型服务 HTTP 502: 模型返回了错误"), True),
        (ProviderError("模型服务 HTTP 504: gateway timeout"), True),
        (ProviderError("rate limit exceeded"), True),
        (ProviderError("Too Many Requests"), True),
        (ProviderError("upstream temporarily unavailable"), True),
        (ProviderError("模型服务连接失败: TimeoutException: timed out"), True),
        (TimeoutError("timed out"), True),
        (socket.timeout("timed out"), True),  # noqa: UP041 - 显式覆盖 socket.timeout 别名
        (ConnectionError("connection reset by peer"), True),
        (ConnectionResetError("reset"), True),
        (URLError("tunnel unreachable host"), True),  # urllib connection error type
        # --- never recoverable -------------------------------------------
        (ContextWindowExceeded("maximum context length exceeded"), False),
        (StreamCancelled("运行已取消"), False),
        (StatusError("bad request", 400), False),
        (StatusError("unauthorized", 401), False),
        (StatusError("forbidden", 403), False),
        (StatusError("not found", 404), False),
        (StatusError("unprocessable", 422), False),
        (ProviderError("模型服务 HTTP 400: 请求未被模型接受"), False),
        (ProviderError("模型服务 HTTP 401: 请检查 LLM_API_KEY"), False),
        (ProviderError("模型服务 HTTP 404: 模型不存在"), False),
        (ProviderError("模型服务 HTTP 422: 参数错误"), False),
        (ProviderError("模型响应不是合法 JSON"), False),
        (ProviderError("模型响应缺少 choices: {}"), False),
        (ValueError("随便一个未知错误"), False),
        (RuntimeError(""), False),
        (None, False),
    ],
)
def test_is_recoverable_error_truth_table(error: BaseException | None, expected: bool) -> None:
    assert is_recoverable_error(error) is expected


def test_is_recoverable_error_reads_status_from_cause_chain() -> None:
    try:
        try:
            raise TimeoutError("socket timed out")
        except TimeoutError as inner:
            raise ProviderError("模型服务连接失败") from inner
    except ProviderError as wrapped:
        assert is_recoverable_error(wrapped) is True

    try:
        try:
            raise ContextWindowExceeded("maximum context length")
        except ContextWindowExceeded as inner:
            raise ProviderError("包装错误") from inner
    except ProviderError as wrapped_ctx:
        # Never mask a context overflow, even when it is wrapped.
        assert is_recoverable_error(wrapped_ctx) is False


def test_is_recoverable_error_handles_exception_with_status_attribute() -> None:
    class FakeGatewayError(Exception):
        def __init__(self) -> None:
            super().__init__("gateway blew up")
            self.status = 429

    class FakeGateway400(Exception):
        def __init__(self) -> None:
            super().__init__("gateway says no")
            self.status = 400

    assert is_recoverable_error(FakeGatewayError()) is True
    assert is_recoverable_error(FakeGateway400()) is False


# --------------------------------------------------------------------------- #
# hooks
# --------------------------------------------------------------------------- #
def test_begin_agent_and_close_pass_through_to_both_providers() -> None:
    primary, fallback = _pair()
    provider = FallbackProvider(primary, fallback)

    provider.begin_agent("sa-01", "coder", "工程师")
    provider.close()

    assert primary.begin_agent_calls == [("sa-01", "coder", "工程师")]
    assert fallback.begin_agent_calls == [("sa-01", "coder", "工程师")]
    assert primary.close_calls == 1
    assert fallback.close_calls == 1


def test_close_ignores_single_provider_failure() -> None:
    class ExplodingProvider(FakeProvider):
        def close(self) -> None:
            raise RuntimeError("close failed")

    primary = ExplodingProvider("primary-model")
    fallback = FakeProvider("backup-model")
    provider = FallbackProvider(primary, fallback)

    provider.close()  # must not raise

    assert fallback.close_calls == 1


def test_on_fallback_callback_failure_does_not_break_failover() -> None:
    primary, fallback = _pair(error=StatusError("HTTP 503", 503))

    def boom(_payload: dict[str, Any]) -> None:
        raise RuntimeError("callback exploded")

    provider = FallbackProvider(primary, fallback, on_fallback=boom)

    response = provider.chat(MESSAGES, TOOLS)

    assert response.content == "backup-model:backup"
    assert provider.last_used_fallback is True


# --------------------------------------------------------------------------- #
# 7. configuration + factory
# --------------------------------------------------------------------------- #
_FALLBACK_ENV = (
    "MULTIJ_PROVIDER",
    "MULTIJ_MODEL",
    "MULTIJ_BASE_URL",
    "MULTIJ_API_KEY",
    "LLM_MODEL_NAME",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "MULTIJ_FALLBACK_MODEL",
    "MULTIJ_FALLBACK_BASE_URL",
    "MULTIJ_FALLBACK_API_KEY",
    "LLM_FALLBACK_MODEL",
    "LLM_FALLBACK_BASE_URL",
    "LLM_FALLBACK_API_KEY",
)


@pytest.fixture
def clean_fallback_env(monkeypatch):
    for name in _FALLBACK_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_settings_load_fallback_env(clean_fallback_env, tmp_path) -> None:
    monkeypatch = clean_fallback_env
    monkeypatch.setenv("MULTIJ_FALLBACK_MODEL", "deepseek-chat")
    monkeypatch.setenv("MULTIJ_FALLBACK_BASE_URL", "https://backup.example/v1/")
    monkeypatch.setenv("MULTIJ_FALLBACK_API_KEY", "backup-secret-key")

    settings = load_settings(tmp_path)

    assert settings.fallback_model == "deepseek-chat"
    assert settings.fallback_base_url == "https://backup.example/v1"
    assert settings.fallback_api_key == "backup-secret-key"
    assert settings.fallback_enabled is True

    public = settings.public_dict()
    assert public["fallback_model"] == "deepseek-chat"
    assert public["fallback_base_url"] == "https://backup.example/v1"
    assert public["fallback_enabled"] is True
    assert "backup-secret-key" not in repr(public)
    assert "fallback_api_key" not in public


def test_settings_fallback_defaults_to_disabled(clean_fallback_env, tmp_path) -> None:
    settings = load_settings(tmp_path)

    assert settings.fallback_model == ""
    assert settings.fallback_base_url == ""
    assert settings.fallback_api_key == ""
    assert settings.fallback_enabled is False
    assert settings.public_dict()["fallback_model"] == ""


def test_settings_fallback_supports_llm_aliases(clean_fallback_env, tmp_path) -> None:
    monkeypatch = clean_fallback_env
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("LLM_FALLBACK_BASE_URL", "https://openai.example/v1")
    monkeypatch.setenv("LLM_FALLBACK_API_KEY", "alias-key")

    settings = load_settings(tmp_path)

    assert settings.fallback_model == "gpt-4o-mini"
    assert settings.fallback_base_url == "https://openai.example/v1"
    assert settings.fallback_api_key == "alias-key"

    # MULTIJ_* wins over the LLM_* alias.
    monkeypatch.setenv("MULTIJ_FALLBACK_MODEL", "deepseek-flash")
    assert load_settings(tmp_path).fallback_model == "deepseek-flash"


def test_settings_fallback_whitespace_only_disables(make_settings) -> None:
    settings = make_settings(fallback_model="   ")
    assert settings.fallback_enabled is False


def test_demo_provider_is_never_wrapped(make_settings) -> None:
    settings = make_settings(provider="demo", fallback_model="deepseek-chat")

    provider = create_provider(settings)

    assert not isinstance(provider, FallbackProvider)
    assert provider.name != "fallback"


def test_openai_provider_without_fallback_model_is_plain(make_settings) -> None:
    settings = make_settings(
        provider="openai",
        api_key="k",
        base_url="https://main.example/v1",
        model="deepseek-flash",
    )

    provider = create_provider(settings)
    try:
        assert isinstance(provider, OpenAICompatibleProvider)
        assert not isinstance(provider, FallbackProvider)
    finally:
        provider.close()


def test_openai_provider_with_fallback_model_is_wrapped(make_settings) -> None:
    settings = make_settings(
        provider="openai",
        api_key="main-key",
        base_url="https://main.example/v1",
        model="deepseek-flash",
        fallback_model="deepseek-chat",
        fallback_base_url="https://backup.example/v1",
        fallback_api_key="backup-key",
    )
    events: list[dict[str, Any]] = []

    provider = create_provider(settings, on_fallback=events.append)

    assert isinstance(provider, FallbackProvider)
    assert provider.name == "fallback"
    assert provider.model == "deepseek-flash"
    assert provider.fallback_model == "deepseek-chat"
    assert isinstance(provider.primary, OpenAICompatibleProvider)
    assert isinstance(provider.fallback, OpenAICompatibleProvider)
    assert provider.primary.base_url == "https://main.example/v1"
    assert provider.primary.api_key == "main-key"
    assert provider.fallback.base_url == "https://backup.example/v1"
    assert provider.fallback.api_key == "backup-key"
    provider.close()


def test_fallback_base_url_and_key_default_to_primary(make_settings) -> None:
    settings = make_settings(
        provider="openai",
        api_key="main-key",
        base_url="https://main.example/v1",
        model="deepseek-flash",
        fallback_model="deepseek-chat",
    )

    provider = create_provider(settings)

    assert isinstance(provider, FallbackProvider)
    assert provider.fallback.base_url == "https://main.example/v1"
    assert provider.fallback.api_key == "main-key"
    provider.close()


def test_model_override_does_not_change_fallback_model(make_settings) -> None:
    settings = make_settings(
        provider="openai",
        api_key="main-key",
        base_url="https://main.example/v1",
        model="deepseek-flash",
        fallback_model="deepseek-chat",
    )

    sub = create_subagent_provider(settings, model_override="deepseek-reasoner")

    assert isinstance(sub, FallbackProvider)
    assert sub.model == "deepseek-reasoner"
    assert sub.fallback_model == "deepseek-chat"
    sub.close()


def test_create_subagent_provider_forwards_on_fallback(make_settings) -> None:
    settings = make_settings(
        provider="openai",
        api_key="main-key",
        base_url="https://main.example/v1",
        model="deepseek-flash",
        fallback_model="deepseek-chat",
    )
    events: list[dict[str, Any]] = []

    sub = create_subagent_provider(settings, on_fallback=events.append)

    assert isinstance(sub, FallbackProvider)
    assert sub._on_fallback == events.append
    sub.close()


def test_build_fallback_provider_returns_none_when_disabled(make_settings) -> None:
    settings = make_settings(provider="openai", api_key="k", base_url="https://main.example/v1")

    assert build_fallback_provider(settings) is None


def test_build_fallback_provider_is_exported_from_package() -> None:
    from multijagent import providers

    assert providers.FallbackProvider is FallbackProvider
    assert "FallbackProvider" in providers.__all__
    assert "build_fallback_provider" in providers.__all__
    assert "is_recoverable_error" in providers.__all__

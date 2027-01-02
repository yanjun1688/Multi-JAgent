"""OpenAI-compatible ``/chat/completions`` provider with tool calling.

Works with DeepSeek, OpenAI, OpenRouter, vLLM, Ollama's OpenAI endpoint and any
other gateway implementing the same function-calling protocol.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx

from .base import ContextWindowExceeded, LLMProvider, LLMResponse, ProviderError, StreamCancelled, ToolCall

_RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


class OpenAICompatibleProvider(LLMProvider):
    name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float = 0.2,
        timeout: float = 180.0,
        max_tokens: int = 8192,
        max_retries: int = 3,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        if self.base_url.endswith("/chat/completions"):
            self.endpoint = self.base_url
        else:
            self.endpoint = f"{self.base_url}/chat/completions"
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.max_tokens = max(256, int(max_tokens))
        self.max_retries = max(0, max_retries)
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)
        self._sleep = sleep

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        response: httpx.Response | None = None
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.post(self.endpoint, headers=self._headers(), json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    self._sleep(min(2.0**attempt, 8.0))
                    continue
                raise ProviderError(f"模型服务连接失败: {type(exc).__name__}: {exc}") from exc

            if response.status_code in _RETRYABLE_STATUS and attempt < self.max_retries:
                self._sleep(self._retry_delay(attempt, response))
                continue
            if response.status_code >= 400:
                raise self._http_error(response)
            break

        if response is None:  # pragma: no cover - loop always returns or raises
            raise ProviderError(f"模型服务没有响应: {last_error}")
        return self._parse_response(response)

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_delta: Callable[[dict[str, Any]], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_buffers: dict[int, dict[str, str]] = {}
        finish_reason = ""
        raw_usage: dict[str, Any] = {}
        emitted_any = False

        for attempt in range(self.max_retries + 1):
            if is_cancelled is not None and is_cancelled():
                raise StreamCancelled("运行已取消")
            try:
                with self._client.stream("POST", self.endpoint, headers=self._headers(), json=payload) as response:
                    if response.status_code in {400, 422} and not emitted_any:
                        # Gateway may not support stream_options or streaming; fall back cleanly.
                        return self.chat(messages, tools)
                    if response.status_code in _RETRYABLE_STATUS and attempt < self.max_retries and not emitted_any:
                        response.read()
                        if is_cancelled is not None and is_cancelled():
                            raise StreamCancelled("运行已取消")
                        self._sleep(self._retry_delay(attempt, response))
                        continue
                    if response.status_code >= 400:
                        response.read()
                        raise self._http_error(response)

                    for line in response.iter_lines():
                        if is_cancelled is not None and is_cancelled():
                            raise StreamCancelled("运行已取消")
                        if not line:
                            continue
                        text_line = line.strip()
                        if not text_line.startswith("data:"):
                            continue
                        data_str = text_line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except ValueError:
                            continue
                        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                            raw_usage = chunk["usage"]
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        if choice.get("finish_reason"):
                            finish_reason = str(choice["finish_reason"])
                        delta = choice.get("delta") or {}
                        r_chunk = delta.get("reasoning_content")
                        if isinstance(r_chunk, str) and r_chunk:
                            reasoning_parts.append(r_chunk)
                            emitted_any = True
                            if on_delta is not None:
                                on_delta({"kind": "reasoning", "text": r_chunk})
                        c_chunk = delta.get("content")
                        if isinstance(c_chunk, str) and c_chunk:
                            content_parts.append(c_chunk)
                            emitted_any = True
                            if on_delta is not None:
                                on_delta({"kind": "content", "text": c_chunk})
                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            buf = tool_buffers.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                            if tc.get("id"):
                                buf["id"] = str(tc["id"])
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                buf["name"] += str(fn["name"])
                            if fn.get("arguments"):
                                buf["arguments"] += str(fn["arguments"])
                            emitted_any = True
                            if on_delta is not None:
                                on_delta(
                                    {
                                        "kind": "tool_call_delta",
                                        "tool_name": buf["name"],
                                        "text": str(fn.get("arguments") or ""),
                                    }
                                )
                break
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < self.max_retries:
                    if is_cancelled is not None and is_cancelled():
                        raise StreamCancelled("运行已取消") from exc
                    content_parts.clear()
                    reasoning_parts.clear()
                    tool_buffers.clear()
                    finish_reason = ""
                    raw_usage = {}
                    emitted_any = False
                    self._sleep(min(2.0**attempt, 8.0))
                    continue
                if emitted_any:
                    raise ProviderError(f"流式响应中断: {type(exc).__name__}: {exc}") from exc
                return self.chat(messages, tools)

        raw_calls = [
            {
                "id": tool_buffers[idx]["id"] or f"call_{idx}",
                "function": {
                    "name": tool_buffers[idx]["name"],
                    "arguments": tool_buffers[idx]["arguments"] or "{}",
                },
            }
            for idx in sorted(tool_buffers)
        ]
        return LLMResponse(
            content="".join(content_parts),
            tool_calls=self._parse_tool_calls(raw_calls),
            usage=self._normalize_usage(raw_usage),
            reasoning_content="".join(reasoning_parts),
            finish_reason=finish_reason,
        )

    @staticmethod
    def _retry_delay(attempt: int, response: httpx.Response) -> float:
        raw = response.headers.get("retry-after", "").strip()
        if raw:
            try:
                return max(0.0, min(float(raw), 30.0))
            except ValueError:
                pass
        return float(min(2.0**attempt, 8.0))

    @staticmethod
    def _http_error(response: httpx.Response) -> ProviderError:
        detail = response.text[:800].strip()
        lowered = detail.lower()
        overflow_markers = (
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
        if response.status_code in {400, 413, 422} and any(marker in lowered for marker in overflow_markers):
            return ContextWindowExceeded(f"模型上下文窗口溢出: {detail[:600]}")
        if response.status_code == 401:
            hint = "请检查 LLM_API_KEY（或 MULTIJ_API_KEY）与 LLM_BASE_URL（或 MULTIJ_BASE_URL）"
        elif response.status_code == 404:
            hint = "请检查 LLM_BASE_URL 是否包含正确的 API 版本前缀，以及 LLM_MODEL_NAME 是否可用"
        elif response.status_code == 429:
            hint = "请求被限流，请稍后重试或降低并发"
        elif response.status_code in {400, 413, 422}:
            hint = "请求未被模型接受（检查上下文长度、max_tokens 或模型能力）"
        else:
            hint = "模型返回了错误"
        return ProviderError(f"模型服务 HTTP {response.status_code}: {hint}. {detail}")

    @staticmethod
    def _parse_tool_calls(raw_calls: list[dict[str, Any]]) -> list[ToolCall]:
        calls: list[ToolCall] = []
        for index, raw_call in enumerate(raw_calls):
            function = raw_call.get("function") or {}
            name = function.get("name") or ""
            raw_arguments = function.get("arguments") or "{}"
            call_id = raw_call.get("id") or f"call_{index}"
            try:
                if isinstance(raw_arguments, str):
                    cleaned = raw_arguments.strip()
                    if cleaned.startswith("```"):
                        cleaned = cleaned.strip("`").lstrip("json").strip()
                    arguments = json.loads(cleaned)
                else:
                    arguments = raw_arguments
                if not isinstance(arguments, dict):
                    raise ValueError("工具参数必须是 JSON 对象")
                calls.append(ToolCall(id=call_id, name=name, arguments=arguments))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                calls.append(
                    ToolCall(
                        id=call_id,
                        name=name,
                        arguments={},
                        parse_error=f"工具参数解析失败: {exc}",
                    )
                )
        return calls

    @staticmethod
    def _normalize_usage(usage: dict[str, Any]) -> dict[str, int]:
        prompt_tokens = max(0, int(usage.get("prompt_tokens") or 0))
        completion_tokens = max(0, int(usage.get("completion_tokens") or 0))
        details = usage.get("prompt_tokens_details") or {}
        raw_cached = int(
            usage.get("prompt_cache_hit_tokens")
            or (details.get("cached_tokens") if isinstance(details, dict) else 0)
            or usage.get("cache_read_input_tokens")
            or 0
        )
        cached_tokens = max(0, min(prompt_tokens, raw_cached))
        cache_miss_tokens = prompt_tokens - cached_tokens
        completion_details = usage.get("completion_tokens_details") or {}
        raw_reasoning = (
            (completion_details.get("reasoning_tokens") if isinstance(completion_details, dict) else 0)
            or usage.get("reasoning_tokens")
            or 0
        )
        raw_cache_write = (
            usage.get("cache_creation_input_tokens")
            or (details.get("cache_write_tokens") if isinstance(details, dict) else 0)
            or 0
        )
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": max(prompt_tokens + completion_tokens, int(usage.get("total_tokens") or 0)),
            "cached_tokens": cached_tokens,
            "cache_miss_tokens": cache_miss_tokens,
            "reasoning_tokens": max(0, int(raw_reasoning)),
            "cache_write_tokens": max(0, int(raw_cache_write)),
        }

    def _parse_response(self, response: httpx.Response) -> LLMResponse:
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError(f"模型响应不是合法 JSON: {response.text[:300]}") from exc
        choices = body.get("choices") or []
        if not choices:
            message = body.get("error") or body
            raise ProviderError(f"模型响应缺少 choices: {str(message)[:600]}")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            # Some gateways return typed content parts.
            content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        calls = self._parse_tool_calls(message.get("tool_calls") or [])
        normalized_usage = self._normalize_usage(body.get("usage") or {})
        return LLMResponse(
            content=str(content),
            tool_calls=calls,
            usage=normalized_usage,
            reasoning_content=str(message.get("reasoning_content") or ""),
            finish_reason=str(choices[0].get("finish_reason") or ""),
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

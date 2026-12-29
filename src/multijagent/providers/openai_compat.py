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

from .base import LLMProvider, LLMResponse, ProviderError, ToolCall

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
        max_retries: int = 2,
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
        calls: list[ToolCall] = []
        for index, raw_call in enumerate(message.get("tool_calls") or []):
            function = raw_call.get("function") or {}
            name = function.get("name") or ""
            raw_arguments = function.get("arguments") or "{}"
            call_id = raw_call.get("id") or f"call_{index}"
            try:
                arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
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
        usage = body.get("usage") or {}
        normalized_usage = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
        }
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

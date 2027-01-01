from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.base import Completion, ModelProvider
from aeh.providers.errors import RetryableProviderError, UnsupportedResponseError
from aeh.providers.health import probe_http_json
from aeh.providers.retry import (
    ERR_EMPTY_RESPONSE,
    execute_with_retry,
    sanitize_error_message,
)


def _request_json(request: urllib.request.Request, timeout_s: float) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096).decode("utf-8", errors="replace")
            request_headers = {name.lower(): value for name, value in request.header_items()}
            for name in ("authorization", "x-api-key", "x-goog-api-key"):
                secret = request_headers.get(name)
                if secret:
                    body = body.replace(secret, "[REDACTED]")
                    if secret.lower().startswith("bearer "):
                        body = body.replace(secret[7:], "[REDACTED]")
            exc.provider_body = REDACTOR.mask(body)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            exc.provider_body = ""  # type: ignore[attr-defined]
        raise
    if not isinstance(payload, dict):
        raise TypeError("Expected a JSON object response")
    return payload


def post_json(
    url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
) -> dict[str, Any]:
    request_headers = {"content-type": "application/json", **headers}
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=request_headers,
        method="POST",
    )
    return _request_json(request, timeout_s)


def get_json(url: str, headers: dict[str, str], timeout_s: float) -> dict[str, Any]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    return _request_json(request, timeout_s)


def _string_value(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"Invalid {label} in response")
    return value


def _token_value(value: Any) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("Invalid token count in response")
    return value


class OpenAICompatProvider(ModelProvider):
    def __init__(
        self,
        *,
        provider_name: str,
        model: str,
        base_url: str,
        api_key: str | None = None,
        timeout_s: float = 60.0,
        retries: int = 2,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key or None
        self.timeout_s = timeout_s
        self.retries = retries
        self.extra_headers = dict(extra_headers or {})
        if self._api_key:
            REDACTOR.register(self._api_key)

    def _headers(self) -> dict[str, str]:
        headers = dict(self.extra_headers)
        if self._api_key:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers

    def complete(
        self,
        messages: Sequence[Any],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        seed: int | None = 42,
    ) -> Completion:
        prompt_text = "\n".join(getattr(message, "content", "") for message in messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": getattr(message, "role", "user"), "content": getattr(message, "content", "")}
                for message in messages
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if seed is not None:
            payload["seed"] = seed

        def call() -> tuple[str, int | None, int | None, str | None]:
            response = post_json(
                f"{self.base_url}/chat/completions",
                payload,
                self._headers(),
                self.timeout_s,
            )
            choices = response.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise TypeError("Missing choices in response")
            choice = choices[0]
            message = choice.get("message")
            if not isinstance(message, dict):
                raise TypeError("Missing message in response")
            if message.get("tool_calls") or message.get("function_call"):
                raise UnsupportedResponseError(
                    "Native tool/function calls are unsupported. Configure the model/server "
                    "to return EVAN's text protocol: ACTION: <tool> {json} or FINAL: <answer>."
                )
            content = message.get("content", "")
            if content is None:
                content = ""
            text = _string_value(content, "message content")
            usage = response.get("usage")
            if usage is not None and not isinstance(usage, dict):
                raise TypeError("Invalid usage in response")
            usage = usage or {}
            finish_reason = choice.get("finish_reason")
            if finish_reason is not None and not isinstance(finish_reason, str):
                raise TypeError("Invalid finish reason in response")
            if not text.strip():
                if message.get("reasoning_content") or message.get("reasoning"):
                    raise UnsupportedResponseError(
                        "Provider returned reasoning without a final text response. "
                        "Disable thinking for the EVAN baseline, or check the model's "
                        "output token budget and server configuration."
                    )
                raise RetryableProviderError(
                    "Provider returned empty text response",
                    code=ERR_EMPTY_RESPONSE,
                    finish_reason=finish_reason,
                )
            return (
                text,
                _token_value(usage.get("prompt_tokens")),
                _token_value(usage.get("completion_tokens")),
                finish_reason,
            )

        return execute_with_retry(
            call,
            model=self.model,
            prompt_text_for_fallback=prompt_text,
            retries=self.retries,
            secrets=(self._api_key,) if self._api_key else (),
        )

    def list_available_models(self) -> tuple[list[str], str | None]:
        try:
            response = get_json(f"{self.base_url}/models", self._headers(), self.timeout_s)
            data = response.get("data")
            if not isinstance(data, list):
                raise TypeError("Invalid models response")
            models = [
                item["id"]
                for item in data
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            ]
            return models, None
        except urllib.error.HTTPError as exc:
            msg = f"Authentication failed (HTTP {exc.code})" if exc.code in (401, 403) else str(exc)
            return [], sanitize_error_message(msg, (self._api_key,) if self._api_key else ())
        except Exception as exc:  # noqa: BLE001
            return [], sanitize_error_message(str(exc), (self._api_key,) if self._api_key else ())

    def health(self) -> bool:
        _models, error = self.list_available_models()
        if error is None:
            return True
        if "HTTP 404" not in error and "HTTP Error 404" not in error:
            return False
        health_url = f"{self.base_url.rsplit('/v1', 1)[0]}/health"
        data, probe_error = probe_http_json(
            health_url,
            self._headers(),
            timeout_s=min(self.timeout_s, 5.0),
        )
        return data is not None and probe_error is None

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model": self.model,
            "base_url": self.base_url,
            "auth_configured": bool(self._api_key),
        }

from __future__ import annotations

import os
import threading
import urllib.error
from collections.abc import Sequence
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.base import Completion, ModelProvider
from aeh.providers.normalize import get_json, post_json
from aeh.providers.retry import (
    ERR_AUTH,
    error_completion,
    execute_with_retry,
    sanitize_error_message,
)
from aeh.providers.revision import (
    ModelRevision,
    extract_anthropic_revision,
    merge_observed_revision,
)

DEFAULT_BASE_URL = "https://api.anthropic.com/v1"


class AnthropicProvider(ModelProvider):
    def __init__(
        self,
        *,
        model: str,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        timeout_s: float = 60.0,
        retries: int = 2,
        retry_backoff_s: float = 2.0,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY")
        self.timeout_s = timeout_s
        self.retries = retries
        self.retry_backoff_s = retry_backoff_s
        self._observed_revision: ModelRevision | None = None
        self._revision_lock = threading.Lock()
        if self._api_key:
            REDACTOR.register(self._api_key)

    def _secrets(self) -> tuple[str, ...]:
        return (self._api_key,) if self._api_key else ()

    def _observe_revision(self, observed: ModelRevision | None) -> None:
        if observed is None:
            return
        with self._revision_lock:
            self._observed_revision = merge_observed_revision(
                self._observed_revision, observed
            )

    def observed_model_revision(self) -> ModelRevision | None:
        with self._revision_lock:
            return self._observed_revision

    def _headers(self) -> dict[str, str]:
        headers = {"anthropic-version": "2023-06-01"}
        if self._api_key:
            headers["x-api-key"] = self._api_key
        return headers

    def complete(
        self,
        messages: Sequence[Any],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        seed: int | None = 42,
    ) -> Completion:
        if not self._api_key:
            return error_completion(
                self.model,
                ERR_AUTH,
                "Missing API key for provider 'anthropic'",
            )
        del seed  # Anthropic does not support seed; seed is not honored.
        try:
            system_text = "\n\n".join(
                getattr(m, "content", "") for m in messages if getattr(m, "role", None) == "system"
            )
            conversation = [
                {"role": getattr(m, "role", ""), "content": getattr(m, "content", "")}
                for m in messages
                if getattr(m, "role", None) != "system"
            ]
            prompt_text = "\n".join(getattr(m, "content", "") for m in messages)
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": conversation,
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if system_text:
                payload["system"] = system_text

            def call() -> tuple[str, int | None, int | None, str | None]:
                response = post_json(
                    f"{self.base_url}/messages", payload, self._headers(), self.timeout_s
                )
                content = response.get("content")
                if not isinstance(content, list):
                    raise TypeError("Invalid content in response")
                text = "".join(
                    block["text"]
                    for block in content
                    if isinstance(block, dict)
                    and block.get("type") == "text"
                    and isinstance(block.get("text"), str)
                )
                usage = response.get("usage")
                if usage is not None and not isinstance(usage, dict):
                    raise ValueError("Invalid usage in response")
                usage = usage or {}
                token_counts = (
                    _optional_count(usage.get("input_tokens")),
                    _optional_count(usage.get("output_tokens")),
                )
                finish_reason = _optional_string(response.get("stop_reason"))
                self._observe_revision(
                    extract_anthropic_revision(
                        response, secrets=self._secrets()
                    )
                )
                return (
                    text,
                    token_counts[0],
                    token_counts[1],
                    finish_reason,
                )

            return execute_with_retry(
                call,
                model=self.model,
                prompt_text_for_fallback=prompt_text,
                retries=self.retries,
                backoff_base_s=self.retry_backoff_s,
                secrets=(self._api_key,) if self._api_key else (),
            )
        except Exception as exc:  # noqa: BLE001
            return error_completion(self.model, "INVALID_RESPONSE", str(exc))

    def list_available_models(self) -> tuple[list[str], str | None]:
        if not self._api_key:
            return [], "Missing API key for provider 'anthropic'"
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
            message = (
                f"Authentication failed (HTTP {exc.code})" if exc.code in (401, 403) else str(exc)
            )
            return [], sanitize_error_message(message, (self._api_key,) if self._api_key else ())
        except Exception as exc:  # noqa: BLE001
            return [], sanitize_error_message(str(exc), (self._api_key,) if self._api_key else ())

    def health(self) -> bool:
        _models, error = self.list_available_models()
        return bool(self._api_key) and error is None

    def describe(self) -> dict[str, Any]:
        return {
            "provider": "anthropic",
            "model": self.model,
            "base_url": self.base_url,
            "auth_configured": bool(self._api_key),
            "seed_honored": False,
        }


def _optional_count(value: Any) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("Invalid token count in response")
    return value


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Invalid finish reason in response")
    return value

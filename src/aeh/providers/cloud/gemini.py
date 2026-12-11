import os
import urllib.error
from typing import Any
from urllib.parse import quote

from aeh.core.redaction import REDACTOR
from aeh.providers.base import ChatMessage, Completion, ModelProvider
from aeh.providers.normalize import get_json, post_json
from aeh.providers.retry import (
    ERR_AUTH,
    error_completion,
    execute_with_retry,
    sanitize_error_message,
)

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiProvider(ModelProvider):
    def __init__(
        self,
        *,
        model: str,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        timeout_s: float = 60.0,
        retries: int = 2,
    ) -> None:
        self.model = model.removeprefix("models/")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
        self.timeout_s = timeout_s
        self.retries = retries
        if self._api_key:
            REDACTOR.register(self._api_key)

    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if self._api_key:
            headers["x-goog-api-key"] = self._api_key
        return headers

    def complete(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        seed: int | None = 42,
    ) -> Completion:
        if not self._api_key:
            return error_completion(
                self.model,
                ERR_AUTH,
                "Missing API key for provider 'gemini'",
            )
        systems = [message.content for message in messages if message.role == "system"]
        contents = [
            {
                "role": "model" if message.role == "assistant" else "user",
                "parts": [{"text": message.content}],
            }
            for message in messages
            if message.role != "system"
        ]
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
        }
        if systems:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(systems)}]}
        if seed is not None:
            payload["generationConfig"]["seed"] = _gemini_seed(seed)
        prompt_text = "\n".join(message.content for message in messages)

        def call() -> tuple[str, int | None, int | None, str | None]:
            response = post_json(
                f"{self.base_url}/models/{quote(self.model, safe='-._')}:generateContent",
                payload,
                self._headers(),
                self.timeout_s,
            )
            candidates = response.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                raise ValueError("Missing candidates in response")
            candidate = candidates[0]
            if not isinstance(candidate, dict):
                raise TypeError("Invalid candidate in response")
            content = candidate.get("content")
            if not isinstance(content, dict) or not isinstance(content.get("parts"), list):
                raise TypeError("Invalid content in response")
            text = "".join(
                part["text"]
                for part in content["parts"]
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
            usage = response.get("usageMetadata")
            if usage is not None and not isinstance(usage, dict):
                raise ValueError("Invalid usage in response")
            usage = usage or {}
            return (
                text,
                _optional_count(usage.get("promptTokenCount")),
                _optional_count(usage.get("candidatesTokenCount")),
                _optional_string(candidate.get("finishReason")),
            )

        return execute_with_retry(
            call,
            model=self.model,
            prompt_text_for_fallback=prompt_text,
            retries=self.retries,
            secrets=(self._api_key,) if self._api_key else (),
        )

    def list_available_models(self) -> tuple[list[str], str | None]:
        if not self._api_key:
            return [], "Missing API key for provider 'gemini'"
        try:
            response = get_json(f"{self.base_url}/models", self._headers(), self.timeout_s)
            models = response.get("models")
            if not isinstance(models, list):
                raise TypeError("Invalid models response")
            return [
                item["name"].removeprefix("models/")
                for item in models
                if isinstance(item, dict) and isinstance(item.get("name"), str)
                and (
                    "supportedGenerationMethods" not in item
                    or (
                        isinstance(item["supportedGenerationMethods"], list)
                        and "generateContent" in item["supportedGenerationMethods"]
                    )
                )
            ], None
        except urllib.error.HTTPError as exc:
            message = (
                f"Authentication failed (HTTP {exc.code})" if exc.code in (401, 403) else str(exc)
            )
            return [], sanitize_error_message(message, (self._api_key,) if self._api_key else ())
        except Exception as exc:  # noqa: BLE001
            return [], sanitize_error_message(str(exc), (self._api_key,) if self._api_key else ())

    def health(self) -> bool:
        _, error = self.list_available_models()
        return bool(self._api_key) and error is None

    def describe(self) -> dict[str, Any]:
        return {
            "provider": "gemini",
            "model": self.model,
            "base_url": self.base_url,
            "auth_configured": bool(self._api_key),
        }


def _optional_count(value: Any) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("Invalid token count in response")
    return value


def _gemini_seed(seed: int) -> int:
    return ((seed + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Invalid finish reason in response")
    return value

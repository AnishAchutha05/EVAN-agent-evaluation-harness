from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from aeh.core.redaction import REDACTOR
from aeh.providers.base import Completion, ModelProvider
from aeh.providers.errors import RetryableProviderError
from aeh.providers.normalize import get_json
from aeh.providers.retry import (
    ERR_AUTH,
    ERR_EMPTY_RESPONSE,
    error_completion,
    execute_with_retry,
    sanitize_error_message,
)
from aeh.providers.revision import (
    ModelRevision,
    extract_gemini_revision,
    merge_observed_revision,
)

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_EXCLUDED_MODEL_TERMS = ("tts", "image", "audio", "live", "embedding", "veo", "imagen")


class GeminiProvider(ModelProvider):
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
        self.model = model.removeprefix("models/")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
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
        headers = {"content-type": "application/json"}
        if self._api_key:
            headers["x-goog-api-key"] = self._api_key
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
            return error_completion(self.model, ERR_AUTH, "Missing API key for provider 'gemini'")
        try:
            systems = [
                getattr(m, "content", "") for m in messages if getattr(m, "role", None) == "system"
            ]
            contents = [
                {
                    "role": "model" if getattr(m, "role", None) == "assistant" else "user",
                    "parts": [{"text": getattr(m, "content", "")}],
                }
                for m in messages
                if getattr(m, "role", None) != "system"
            ]
            payload: dict[str, Any] = {
                "contents": contents,
                "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperature},
            }
            if systems:
                payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(systems)}]}
            if seed is not None:
                payload["generationConfig"]["seed"] = _gemini_seed(seed)
            prompt_text = "\n".join(getattr(m, "content", "") for m in messages)
            lowered_thinking = False

            def call() -> tuple[str, int | None, int | None, str | None]:
                nonlocal lowered_thinking
                request = urllib.request.Request(
                    f"{self.base_url}/models/{quote(self.model, safe='-._')}:generateContent",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=self._headers(),
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                        status = getattr(response, "status", 200)
                        raw = json.loads(response.read().decode("utf-8"))
                except urllib.error.HTTPError as exc:
                    try:
                        body = exc.read(4096).decode("utf-8", errors="replace")
                        if self._api_key:
                            body = body.replace(self._api_key, "[REDACTED]")
                        exc.provider_body = REDACTOR.mask(body)  # type: ignore[attr-defined]
                    except Exception:  # noqa: BLE001
                        exc.provider_body = ""  # type: ignore[attr-defined]
                    raise
                if not isinstance(raw, dict):
                    raise TypeError("Gemini response root was not an object")

                candidates = raw.get("candidates")
                candidate = candidates[0] if isinstance(candidates, list) and candidates else None
                candidate = candidate if isinstance(candidate, dict) else {}
                content = candidate.get("content")
                content = content if isinstance(content, dict) else {}
                parts = content.get("parts")
                parts = parts if isinstance(parts, list) else []
                text = "".join(
                    part["text"]
                    for part in parts
                    if isinstance(part, dict)
                    and not part.get("thought", False)
                    and isinstance(part.get("text"), str)
                )
                finish_reason = candidate.get("finishReason")
                finish_reason = str(finish_reason) if finish_reason is not None else None
                usage = raw.get("usageMetadata")
                usage = usage if isinstance(usage, dict) else {}

                if not text.strip():
                    diagnostic = _no_text_diagnostic(status, raw, self.model)
                    # For thinking models, MAX_TOKENS with no text: lower thinking once.
                    if finish_reason == "MAX_TOKENS" and not lowered_thinking:
                        generation = payload.setdefault("generationConfig", {})
                        if isinstance(generation, dict):
                            generation["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
                            lowered_thinking = True
                    raise RetryableProviderError(
                        diagnostic,
                        code=ERR_EMPTY_RESPONSE,
                        finish_reason=finish_reason,
                    )

                token_counts = (
                    _optional_count(usage.get("promptTokenCount")),
                    _optional_count(usage.get("candidatesTokenCount")),
                )
                self._observe_revision(
                    extract_gemini_revision(response=raw, secrets=self._secrets())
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
            return [], "Missing API key for provider 'gemini'"
        try:
            response = get_json(f"{self.base_url}/models", self._headers(), self.timeout_s)
            models = response.get("models")
            if not isinstance(models, list):
                raise TypeError("Invalid models response")
            result: list[str] = []
            for item in models:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if not isinstance(name, str):
                    continue
                methods = item.get("supportedGenerationMethods")
                if isinstance(methods, list) and "generateContent" not in methods:
                    continue
                lowered = name.casefold()
                if any(term in lowered for term in _EXCLUDED_MODEL_TERMS):
                    continue
                result.append(name.removeprefix("models/"))
            return result, None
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
    # Gemini requires a signed 32-bit integer.
    return ((int(seed) + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Invalid finish reason in response")
    return value


def _no_text_diagnostic(status: int, response: dict[str, Any], model: str) -> str:
    candidates = response.get("candidates")
    candidate = candidates[0] if isinstance(candidates, list) and candidates else None
    candidate = candidate if isinstance(candidate, dict) else {}
    content = candidate.get("content", {})
    parts = content.get("parts", []) if isinstance(content, dict) else []
    part_types: list[str] = []
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict):
                if part.get("thought"):
                    part_types.append("thought")
                elif "text" in part:
                    part_types.append("text")
                elif "functionCall" in part:
                    part_types.append("functionCall")
                else:
                    part_types.append("other")
            else:
                part_types.append(type(part).__name__)
    feedback = response.get("promptFeedback", {})
    block_reason = feedback.get("blockReason") if isinstance(feedback, dict) else None
    usage = response.get("usageMetadata", {})
    if not isinstance(usage, dict):
        usage = {}
    token_counts = {
        "promptTokenCount": usage.get("promptTokenCount"),
        "candidatesTokenCount": usage.get("candidatesTokenCount"),
        "thoughtsTokenCount": usage.get("thoughtsTokenCount"),
        "totalTokenCount": usage.get("totalTokenCount"),
    }
    message = (
        "Gemini response contained no non-thought text: "
        f"HTTP status={status}; finishReason={candidate.get('finishReason')!r}; "
        f"part types={part_types!r}; promptFeedback.blockReason={block_reason!r}; "
        f"usageMetadata={token_counts!r}; model={model!r}"
    )
    return REDACTOR.mask(message)

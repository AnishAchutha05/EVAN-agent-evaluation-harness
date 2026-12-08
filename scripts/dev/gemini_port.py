"""Throwaway stdlib Gemini ModelPort adapter for local smoke tests only."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from aeh.architectures.base import Message
from aeh.core.redaction import REDACTOR
from aeh.runner.ports import ModelPort
from scripts.dev.try_gemini import read_local_settings

_API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
_DEFAULT_MODEL = "gemini-3.5-flash-lite"


@dataclass(frozen=True)
class GeminiCompletion:
    """Result object matching the runner's ModelCompletion protocol."""

    text: str = ""
    latency_s: float = 0.0
    total_latency_s: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    attempts: int = 0
    model: str = ""
    finish_reason: str | None = None
    error: bool | str | None = None
    error_message: str | None = None


class GeminiPort(ModelPort):
    """Local-only Gemini adapter; all request failures become error completions."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        sleep_seconds: float = 0.0,
        timeout_s: float = 60.0,
        request_observer: Callable[[dict[str, object]], None] | None = None,
    ) -> None:
        self._configuration_error: str | None = None
        try:
            if api_key is None or model is None:
                local_key, local_model = read_local_settings()
            else:
                local_key, local_model = "", None
            self.api_key = (api_key if api_key is not None else local_key).strip()
            self.model = (model or local_model or _DEFAULT_MODEL).removeprefix("models/")
        except Exception as exc:  # noqa: BLE001 - construction failures are surfaced by complete()
            self.api_key = api_key or ""
            self.model = model or _DEFAULT_MODEL
            self._configuration_error = REDACTOR.mask(f"could not read Gemini settings: {exc}")
        if self.api_key:
            REDACTOR.register(self.api_key)
        self.sleep_seconds = max(0.0, sleep_seconds)
        self.timeout_s = timeout_s
        self.request_observer = request_observer
        self._calls = 0

    def complete(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        temperature: float,
        seed: int,
    ) -> GeminiCompletion:
        """Generate one completion without raising errors to the executor."""

        self._calls += 1
        total_started = time.monotonic()
        try:
            if self._configuration_error:
                return self._failure(self._configuration_error, total_started)
            if not self.api_key:
                return self._failure("GEMINI_API_KEY is not configured", total_started)
            if self.sleep_seconds and self._calls > 1:
                time.sleep(self.sleep_seconds)
            system_parts, contents = _map_messages(messages)
            if not contents:
                return self._failure("no non-system messages were provided", total_started)
            payload: dict[str, object] = {
                "contents": contents,
                "generationConfig": {
                    "temperature": temperature,
                    "maxOutputTokens": max_tokens,
                    "seed": _gemini_seed(seed),
                },
            }
            if system_parts:
                payload["systemInstruction"] = {"parts": [{"text": text} for text in system_parts]}
            if self.request_observer is not None:
                self.request_observer(payload)
            url = f"{_API_ROOT}/models/{quote(self.model, safe='-._')}:generateContent"
            request = Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={
                    "x-goog-api-key": self.api_key,
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            attempts = 0
            while attempts < 3:
                attempts += 1
                request_started = time.monotonic()
                try:
                    with urlopen(request, timeout=self.timeout_s) as response:
                        http_status = _response_status(response)
                        response_data = json.loads(response.read().decode("utf-8"))
                except HTTPError as exc:
                    if exc.code in (429, 503) and attempts < 3:
                        time.sleep(_retry_backoff(attempts))
                        continue
                    return self._failure(_http_error(exc), total_started, attempts=attempts)
                except TimeoutError as exc:
                    if attempts < 3:
                        time.sleep(_retry_backoff(attempts))
                        continue
                    return self._failure(f"TimeoutError: {exc or 'request timed out'}", total_started,
                                         attempts=attempts)
                except URLError as exc:
                    if _is_timeout(exc.reason) and attempts < 3:
                        time.sleep(_retry_backoff(attempts))
                        continue
                    if _is_timeout(exc.reason):
                        return self._failure(f"TimeoutError: {exc.reason}", total_started,
                                             attempts=attempts)
                    return self._failure(f"URL error: {exc.reason}", total_started, attempts=attempts)
                except Exception as exc:  # noqa: BLE001 - ModelPort must never raise
                    return self._failure(f"{type(exc).__name__}: {exc}", total_started,
                                         attempts=attempts)

                latency = time.monotonic() - request_started
                if not isinstance(response_data, dict):
                    return self._failure("TypeError: Gemini response root was not an object",
                                         total_started, attempts=attempts)
                text = _response_text(response_data)
                finish_reason = _finish_reason(response_data)
                if not text:
                    diagnostic = _no_text_diagnostic(http_status, response_data, self.model)
                    if finish_reason == "MALFORMED_FUNCTION_CALL" and attempts < 3:
                        time.sleep(_retry_backoff(attempts))
                        continue
                    return self._failure(diagnostic, total_started, attempts=attempts)
                usage = response_data.get("usageMetadata", {})
                if not isinstance(usage, dict):
                    usage = {}
                return GeminiCompletion(
                    text=REDACTOR.mask(text),
                    latency_s=latency,
                    total_latency_s=time.monotonic() - total_started,
                    prompt_tokens=_optional_int(usage.get("promptTokenCount")),
                    completion_tokens=_optional_int(usage.get("candidatesTokenCount")),
                    attempts=attempts,
                    model=self.model,
                    finish_reason=REDACTOR.mask(finish_reason) if finish_reason else None,
                )
            return self._failure("Gemini request retries exhausted", total_started, attempts=3)
        except Exception as exc:  # noqa: BLE001 - ModelPort must never raise
            return self._failure(f"{type(exc).__name__}: {exc}", total_started)

    def _failure(self, message: str, started: float, *, attempts: int = 0) -> GeminiCompletion:
        safe_message = REDACTOR.mask(message)
        return GeminiCompletion(
            total_latency_s=max(0.0, time.monotonic() - started),
            attempts=attempts,
            model=REDACTOR.mask(self.model),
            error=True,
            error_message=safe_message,
        )


def _map_messages(messages: Sequence[Message]) -> tuple[list[str], list[dict[str, object]]]:
    system_parts: list[str] = []
    contents: list[dict[str, object]] = []
    for message in messages:
        text = REDACTOR.mask(message.content)
        if message.role == "system":
            system_parts.append(text)
            continue
        role = "model" if message.role == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": text}]})
    return system_parts, contents


def _response_text(response: dict[str, Any]) -> str:
    candidates = response.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        return ""
    content = candidates[0].get("content", {})
    parts = content.get("parts", []) if isinstance(content, dict) else []
    if not isinstance(parts, list):
        return ""
    text = "".join(
        part["text"]
        for part in parts
        if isinstance(part, dict)
        and not part.get("thought", False)
        and isinstance(part.get("text"), str)
    )
    return text


def _finish_reason(response: dict[str, Any]) -> str | None:
    candidates = response.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        return None
    reason = candidates[0].get("finishReason")
    return str(reason) if reason is not None else None


def _retry_backoff(attempt: int) -> float:
    return 2.0 if attempt == 1 else 4.0


def _is_timeout(reason: object) -> bool:
    return isinstance(reason, TimeoutError) or "timed out" in str(reason).casefold()


def _no_text_diagnostic(status: int, response: dict[str, Any], model: str) -> str:
    candidates = response.get("candidates")
    candidate = candidates[0] if isinstance(candidates, list) and candidates else None
    candidate = candidate if isinstance(candidate, dict) else {}
    content = candidate.get("content", {})
    parts = content.get("parts", []) if isinstance(content, dict) else []
    part_types = [_part_type(part) for part in parts] if isinstance(parts, list) else []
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


def _part_type(part: object) -> str:
    if not isinstance(part, dict):
        return type(part).__name__
    content_fields = (
        "text", "inlineData", "fileData", "functionCall", "functionResponse",
        "executableCode", "codeExecutionResult", "videoMetadata", "thought",
    )
    return "+".join(field for field in content_fields if field in part) or "unknown"


def _response_status(response: object) -> int:
    status = getattr(response, "status", None)
    if isinstance(status, int):
        return status
    getcode = getattr(response, "getcode", None)
    code = getcode() if callable(getcode) else None
    return code if isinstance(code, int) else 200


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _gemini_seed(seed: int) -> int:
    """Convert AEH's unsigned 32-bit seed to Gemini's signed int32 range."""

    return ((seed + (1 << 31)) & 0xFFFFFFFF) - (1 << 31)


def _http_error(error: HTTPError) -> str:
    try:
        body = error.read().decode("utf-8", errors="replace")
        parsed = json.loads(body)
        if isinstance(parsed, dict):
            detail = parsed.get("error", {})
            if isinstance(detail, dict) and isinstance(detail.get("message"), str):
                return REDACTOR.mask(f"HTTP {error.code}: {detail['message']}")
        return REDACTOR.mask(f"HTTP {error.code}: {body or error.reason}")
    except Exception as exc:  # noqa: BLE001 - preserve no-raise port contract
        return REDACTOR.mask(f"HTTP {error.code}: {error.reason}; error body unavailable: {exc}")

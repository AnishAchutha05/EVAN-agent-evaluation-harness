from __future__ import annotations

import json
import socket
import time
import urllib.error
from collections.abc import Callable, Sequence

from aeh.core.redaction import REDACTOR
from aeh.providers.base import Completion
from aeh.providers.errors import RetryableProviderError, UnsupportedResponseError

ERR_TIMEOUT = "TIMEOUT"
ERR_AUTH = "AUTH_ERROR"
ERR_RATE_LIMIT = "RATE_LIMIT"
ERR_HTTP = "HTTP_ERROR"
ERR_CONNECTION = "CONNECTION_ERROR"
ERR_INVALID_RESPONSE = "INVALID_RESPONSE"
ERR_EMPTY_RESPONSE = "EMPTY_RESPONSE"


def estimate_tokens(text: str) -> int:
    return max(0, len(text) // 4)


def sanitize_error_message(message: str, secrets: Sequence[str] = ()) -> str:
    masked = str(message)
    for secret in secrets:
        if secret:
            masked = masked.replace(secret, "[REDACTED]")
            if secret.lower().startswith("bearer "):
                masked = masked.replace(secret[7:], "[REDACTED]")
    return REDACTOR.mask(masked)


def error_completion(model: str, error: str, message: str) -> Completion:
    return Completion(
        text="",
        latency_s=0.0,
        total_latency_s=0.0,
        prompt_tokens=0,
        completion_tokens=0,
        attempts=0,
        model=model,
        finish_reason=None,
        error=error,
        error_message=sanitize_error_message(message),
    )


def _classify_exception(exc: Exception) -> tuple[str, bool]:
    if isinstance(exc, UnsupportedResponseError):
        return exc.code, False
    if isinstance(exc, RetryableProviderError):
        code = str(exc.context.get("code") or ERR_INVALID_RESPONSE)
        return code, True
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return ERR_AUTH, False
        if exc.code in (400, 404, 422):
            return ERR_HTTP, False
        if exc.code == 429 or 500 <= exc.code <= 599:
            return (ERR_RATE_LIMIT if exc.code == 429 else ERR_HTTP), True
        return ERR_HTTP, False
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ERR_TIMEOUT, True
    if isinstance(exc, urllib.error.URLError):
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            return ERR_TIMEOUT, True
        return ERR_CONNECTION, True
    if isinstance(exc, (OSError, ConnectionError)):
        return ERR_CONNECTION, True
    if isinstance(exc, (json.JSONDecodeError, KeyError, TypeError, ValueError)):
        return ERR_INVALID_RESPONSE, False
    return ERR_INVALID_RESPONSE, False


def execute_with_retry(
    call_fn: Callable[[], tuple[str, int | None, int | None, str | None]],
    *,
    model: str,
    prompt_text_for_fallback: str,
    retries: int = 2,
    backoff_base_s: float = 2.0,
    secrets: Sequence[str] = (),
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.perf_counter,
) -> Completion:
    try:
        overall_start = clock_fn()
    except Exception:  # noqa: BLE001
        overall_start = time.perf_counter()
        clock_fn = time.perf_counter

    max_attempts = 1 + max(0, retries)
    last_code = ERR_INVALID_RESPONSE
    last_msg = "Provider call failed"
    attempts_used = 0

    for attempt_num in range(1, max_attempts + 1):
        attempts_used = attempt_num
        try:
            attempt_start = clock_fn()
            text, prompt_tokens, completion_tokens, finish_reason = call_fn()
            finished_at = clock_fn()
            latency_s = max(0.0, finished_at - attempt_start)
            total_latency_s = max(latency_s, finished_at - overall_start, 0.0)
            return Completion(
                text=sanitize_error_message(text, secrets),
                latency_s=latency_s,
                total_latency_s=total_latency_s,
                prompt_tokens=(
                    prompt_tokens
                    if isinstance(prompt_tokens, int) and not isinstance(prompt_tokens, bool)
                    else estimate_tokens(prompt_text_for_fallback)
                ),
                completion_tokens=(
                    completion_tokens
                    if isinstance(completion_tokens, int)
                    and not isinstance(completion_tokens, bool)
                    else estimate_tokens(text)
                ),
                attempts=attempt_num,
                model=model,
                finish_reason=(
                    sanitize_error_message(finish_reason, secrets)
                    if isinstance(finish_reason, str)
                    else finish_reason
                ),
            )
        except Exception as exc:  # noqa: BLE001
            last_code, retryable = _classify_exception(exc)
            last_msg = sanitize_error_message(str(exc), secrets)
            if not retryable or attempt_num >= max_attempts:
                break
            try:
                sleep_fn(backoff_base_s * (2 ** (attempt_num - 1)))
            except Exception as sleep_exc:  # noqa: BLE001
                last_code = ERR_INVALID_RESPONSE
                last_msg = sanitize_error_message(str(sleep_exc), secrets)
                break

    try:
        total_latency_s = max(0.0, clock_fn() - overall_start)
    except Exception:  # noqa: BLE001
        total_latency_s = 0.0
    return Completion(
        text="",
        latency_s=0.0,
        total_latency_s=total_latency_s,
        prompt_tokens=0,
        completion_tokens=0,
        attempts=attempts_used,
        model=model,
        finish_reason=None,
        error=last_code,
        error_message=sanitize_error_message(last_msg, secrets),
    )

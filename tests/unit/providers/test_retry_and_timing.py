from __future__ import annotations

import io
import json
import urllib.error

import pytest

from aeh.providers.retry import (
    ERR_AUTH,
    ERR_CONNECTION,
    ERR_HTTP,
    ERR_INVALID_RESPONSE,
    ERR_RATE_LIMIT,
    ERR_TIMEOUT,
    estimate_tokens,
    execute_with_retry,
)


class Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def http_error(status: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://provider.test/v1",
        status,
        "provider error",
        {},
        io.BytesIO(body),
    )


def test_retry_success_measures_last_attempt_and_total_time() -> None:
    clock = Clock()
    attempts = 0
    sleeps: list[float] = []

    def call() -> tuple[str, int | None, int | None, str | None]:
        nonlocal attempts
        attempts += 1
        clock.advance(0.25)
        if attempts < 3:
            raise TimeoutError("request timed out")
        return "response text", None, None, "stop"

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock.advance(seconds)

    result = execute_with_retry(
        call,
        model="test-model",
        prompt_text_for_fallback="12345678",
        sleep_fn=sleep,
        clock_fn=clock,
    )

    assert result.ok
    assert result.attempts == 3
    assert result.latency_s == pytest.approx(0.25)
    assert result.total_latency_s == pytest.approx(2.25)
    assert sleeps == [0.5, 1.0]
    assert result.prompt_tokens == 2
    assert result.completion_tokens == len("response text") // 4
    assert result.finish_reason == "stop"


@pytest.mark.parametrize(
    ("exception", "expected_code", "attempts"),
    [
        (TimeoutError("timeout"), ERR_TIMEOUT, 3),
        (urllib.error.URLError(TimeoutError("timeout")), ERR_TIMEOUT, 3),
        (urllib.error.URLError("disconnected"), ERR_CONNECTION, 3),
        (OSError("disconnected"), ERR_CONNECTION, 3),
        (http_error(429), ERR_RATE_LIMIT, 3),
        (http_error(503), ERR_HTTP, 3),
        (http_error(302), ERR_HTTP, 1),
        (http_error(401), ERR_AUTH, 1),
        (http_error(403), ERR_AUTH, 1),
        (http_error(400), ERR_HTTP, 1),
        (http_error(404), ERR_HTTP, 1),
        (http_error(422), ERR_HTTP, 1),
        (json.JSONDecodeError("bad json", "{", 0), ERR_INVALID_RESPONSE, 1),
        (KeyError("choices"), ERR_INVALID_RESPONSE, 1),
        (TypeError("wrong type"), ERR_INVALID_RESPONSE, 1),
        (ValueError("bad response"), ERR_INVALID_RESPONSE, 1),
    ],
)
def test_failures_are_classified_and_never_raised(
    exception: Exception, expected_code: str, attempts: int
) -> None:
    result = execute_with_retry(
        lambda: (_ for _ in ()).throw(exception),
        model="test-model",
        prompt_text_for_fallback="prompt",
        retries=2,
        sleep_fn=lambda _: None,
    )
    assert result.error == expected_code
    assert result.attempts == attempts
    assert result.text == ""
    assert result.latency_s == 0.0


def test_error_message_masks_registered_and_explicit_secrets() -> None:
    secret = "lumina-token-canary-1234"
    result = execute_with_retry(
        lambda: (_ for _ in ()).throw(RuntimeError(f"server echoed {secret}")),
        model="test-model",
        prompt_text_for_fallback="prompt",
        secrets=(secret,),
    )
    assert secret not in (result.error_message or "")
    assert "[REDACTED]" in (result.error_message or "")


def test_negative_retries_and_missing_counts_use_deterministic_fallback() -> None:
    result = execute_with_retry(
        lambda: ("123456789", None, None, None),
        model="test-model",
        prompt_text_for_fallback="prompt prompt",
        retries=-1,
        clock_fn=lambda: 1.0,
    )
    assert result.attempts == 1
    assert result.prompt_tokens == len("prompt prompt") // 4
    assert result.completion_tokens == len("123456789") // 4
    assert estimate_tokens("123456789") == 2

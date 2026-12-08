from __future__ import annotations

import io
import json
from typing import Self
from urllib.error import HTTPError

import pytest

from aeh.architectures.base import Message
from aeh.core.redaction import REDACTOR
from scripts.dev import gemini_port


class FakeResponse:
    def __init__(self, value: dict[str, object]) -> None:
        self.body = json.dumps(value).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def test_gemini_port_maps_roles_generation_settings_and_response(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        seen["request"] = request
        seen["timeout"] = timeout
        return FakeResponse(
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "ACTION: calculator {}"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 21, "candidatesTokenCount": 6},
            }
        )

    monkeypatch.setattr(gemini_port, "urlopen", fake_urlopen)
    port = gemini_port.GeminiPort(api_key="header-secret-key", model="gemini-test")
    completion = port.complete(
        [
            Message("system", "System instructions"),
            Message("assistant", "ACTION: kb_search {}"),
            Message("tool", "search result"),
        ],
        max_tokens=77,
        temperature=0.25,
        seed=3334661188,
    )

    request = seen["request"]
    body = json.loads(request.data)
    assert request.full_url.endswith("/models/gemini-test:generateContent")
    assert "header-secret-key" not in request.full_url
    assert request.get_header("X-goog-api-key") == "header-secret-key"
    assert body["systemInstruction"] == {"parts": [{"text": "System instructions"}]}
    assert [item["role"] for item in body["contents"]] == ["model", "user"]
    assert body["generationConfig"] == {
        "temperature": 0.25,
        "maxOutputTokens": 77,
        "seed": -960306108,
    }
    assert completion.text == "ACTION: calculator {}"
    assert completion.prompt_tokens == 21
    assert completion.completion_tokens == 6
    assert completion.finish_reason == "STOP"
    assert completion.error is None
    assert completion.attempts == 1
    assert seen["timeout"] == 60.0


def test_gemini_port_throttles_between_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(gemini_port.time, "sleep", waits.append)
    monkeypatch.setattr(
        gemini_port,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse(
            {"candidates": [{"content": {"parts": [{"text": "FINAL: ok"}]}}]}
        ),
    )
    port = gemini_port.GeminiPort(api_key="throttle-test-key", model="gemini-test", sleep_seconds=2.5)

    first = port.complete([Message("user", "hi")], max_tokens=10, temperature=0, seed=1)
    second = port.complete([Message("user", "hi")], max_tokens=10, temperature=0, seed=2)

    assert first.error is None and second.error is None
    assert waits == [2.5]


def test_gemini_port_never_raises_and_masks_http_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "AIzaSyUnitTestSecret123456789"
    REDACTOR.register(secret)

    def fail_request(*_args: object, **_kwargs: object) -> FakeResponse:
        body = json.dumps({"error": {"message": f"rejected credential {secret}"}}).encode()
        raise HTTPError("https://example.test", 403, "denied", {}, io.BytesIO(body))

    monkeypatch.setattr(gemini_port, "urlopen", fail_request)
    port = gemini_port.GeminiPort(api_key=secret, model="gemini-test")
    result = port.complete([Message("user", "hi")], max_tokens=10, temperature=0, seed=1)

    assert result.error is True
    assert result.error_message is not None
    assert "HTTP 403" in result.error_message
    assert secret not in result.error_message
    assert "***" in result.error_message


def test_gemini_port_handles_missing_key_and_malformed_response(monkeypatch: pytest.MonkeyPatch) -> None:
    no_key = gemini_port.GeminiPort(api_key="", model="gemini-test")
    failure = no_key.complete([Message("user", "hi")], max_tokens=10, temperature=0, seed=1)
    assert failure.error is True
    assert "GEMINI_API_KEY" in (failure.error_message or "")

    monkeypatch.setattr(gemini_port, "urlopen", lambda *_args, **_kwargs: FakeResponse({"candidates": []}))
    malformed = gemini_port.GeminiPort(api_key="present-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )
    assert malformed.error is True
    assert "no non-thought text" in (malformed.error_message or "")


def test_gemini_empty_text_diagnostic_includes_response_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response_body = {
        "candidates": [{
            "content": {"parts": [{"inlineData": {"mimeType": "audio/wav"}}]},
            "finishReason": "MAX_TOKENS",
        }],
        "promptFeedback": {"blockReason": "SAFETY"},
        "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 42,
                          "thoughtsTokenCount": 40, "totalTokenCount": 53},
    }
    monkeypatch.setattr(gemini_port, "urlopen", lambda *_args, **_kwargs: FakeResponse(response_body))

    result = gemini_port.GeminiPort(api_key="present-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )

    message = result.error_message or ""
    for evidence in (
        "HTTP status=200", "finishReason='MAX_TOKENS'", "part types=['inlineData']",
        "blockReason='SAFETY'", "promptTokenCount': 11", "candidatesTokenCount': 42",
        "thoughtsTokenCount': 40", "model='gemini-test'",
    ):
        assert evidence in message
    assert result.error is True


def test_gemini_skips_thought_text_and_joins_user_facing_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        gemini_port,
        "urlopen",
        lambda *_args, **_kwargs: FakeResponse({
            "candidates": [{"content": {"parts": [
                {"text": "internal reasoning", "thought": True},
                {"text": "ACTION: "},
                {"text": "calculator {}"},
            ]}}]
        }),
    )

    result = gemini_port.GeminiPort(api_key="present-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )

    assert result.error is None
    assert result.text == "ACTION: calculator {}"


def test_gemini_port_reads_settings_through_existing_env_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gemini_port, "read_local_settings", lambda: ("local-env-key", "local-model"))

    port = gemini_port.GeminiPort()

    assert port.api_key == "local-env-key"
    assert port.model == "local-model"


def test_gemini_retries_503_then_succeeds_with_success_latency_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[object] = []
    waits: list[float] = []
    response = FakeResponse({"candidates": [{"content": {"parts": [{"text": "FINAL: ok"}]}}]})
    response.sequence = [
        HTTPError("https://example.test", 503, "busy", {}, io.BytesIO(b'{"error":{"message":"busy"}}')),
        response,
    ]

    def fake_urlopen(*_args: object, timeout: float) -> object:
        events.append(timeout)
        outcome = response.sequence.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(gemini_port, "urlopen", fake_urlopen)
    monkeypatch.setattr(gemini_port.time, "sleep", waits.append)
    result = gemini_port.GeminiPort(api_key="retry-secret-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )

    assert result.error is None
    assert result.attempts == 2
    assert result.latency_s >= 0
    assert result.total_latency_s >= result.latency_s
    assert waits == [2.0]
    assert events == [60.0, 60.0]


def test_gemini_retries_429_then_503_then_timeout_and_stops_after_two_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []
    sequence: list[object] = [
        HTTPError("https://example.test", 429, "quota", {}, io.BytesIO(b"quota")),
        HTTPError("https://example.test", 503, "busy", {}, io.BytesIO(b"busy")),
        TimeoutError("read timed out"),
    ]

    def fake_urlopen(*_args: object, **_kwargs: object) -> object:
        outcome = sequence.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(gemini_port, "urlopen", fake_urlopen)
    monkeypatch.setattr(gemini_port.time, "sleep", waits.append)
    result = gemini_port.GeminiPort(api_key="retry-secret-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )

    assert result.error is True
    assert result.attempts == 3
    assert result.latency_s == 0
    assert waits == [2.0, 4.0]
    assert "TimeoutError" in (result.error_message or "")


def test_gemini_retries_timeout_and_malformed_function_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []
    sequence: list[object] = [
        TimeoutError("read timed out"),
        FakeResponse({"candidates": [{"finishReason": "MALFORMED_FUNCTION_CALL",
                                     "content": {"parts": []}}]}),
        FakeResponse({"candidates": [{"finishReason": "STOP",
                                     "content": {"parts": [{"text": "FINAL: ok"}]}}]}),
    ]

    def fake_urlopen(*_args: object, **_kwargs: object) -> object:
        outcome = sequence.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(gemini_port, "urlopen", fake_urlopen)
    monkeypatch.setattr(gemini_port.time, "sleep", waits.append)
    result = gemini_port.GeminiPort(api_key="retry-secret-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )

    assert result.error is None
    assert result.text == "FINAL: ok"
    assert result.attempts == 3
    assert waits == [2.0, 4.0]


def test_malformed_function_call_error_after_retries_names_finish_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[float] = []

    def fake_urlopen(*_args: object, **_kwargs: object) -> FakeResponse:
        return FakeResponse({"candidates": [{"finishReason": "MALFORMED_FUNCTION_CALL",
                                             "content": {"parts": []}}]})

    monkeypatch.setattr(gemini_port, "urlopen", fake_urlopen)
    monkeypatch.setattr(gemini_port.time, "sleep", waits.append)
    result = gemini_port.GeminiPort(api_key="retry-secret-key", model="gemini-test").complete(
        [Message("user", "hi")], max_tokens=10, temperature=0, seed=1
    )

    assert result.error is True
    assert result.attempts == 3
    assert "MALFORMED_FUNCTION_CALL" in (result.error_message or "")
    assert waits == [2.0, 4.0]

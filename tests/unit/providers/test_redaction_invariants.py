from __future__ import annotations

import io
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, Self

import pytest

from aeh.providers import (
    AnthropicProvider,
    ChatMessage,
    GeminiProvider,
    OpenAIProvider,
)
from aeh.providers.local.lumina_edge import LuminaEdgeProvider

SECRET = "sk-test-secret-canary-998877"


class Response:
    def __init__(self, payload: dict[str, Any] | bytes) -> None:
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def provider_cases() -> list[tuple[str, Callable[[], Any]]]:
    return [
        ("openai", lambda: OpenAIProvider(model="gpt-test", api_key=SECRET, retries=0)),
        (
            "anthropic",
            lambda: AnthropicProvider(model="claude-test", api_key=SECRET, retries=0),
        ),
        ("gemini", lambda: GeminiProvider(model="gemini-test", api_key=SECRET, retries=0)),
        (
            "lumina_edge",
            lambda: LuminaEdgeProvider(model="edge-test", api_key=SECRET, retries=0),
        ),
    ]


@pytest.mark.parametrize(("name", "provider_factory"), provider_cases())
@pytest.mark.parametrize("failure", [401, 403, 500, "connection", "malformed"])
def test_provider_keys_do_not_leak_in_descriptions_requests_or_errors(
    name: str,
    provider_factory: Callable[[], Any],
    failure: int | str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, **_: Any) -> Response:
        requests.append(request)
        if request.full_url.endswith("/health") or "/config" in request.full_url:
            return Response({"backend": "test backend"})
        if failure == "malformed":
            return Response(b"<html>502 Bad Gateway</html>")
        if failure == "connection":
            raise urllib.error.URLError(f"connection failed with {SECRET}")
        raise urllib.error.HTTPError(
            request.full_url,
            failure,
            "unauthorized",
            {},
            io.BytesIO(f"provider reflected {SECRET}".encode()),
        )

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    provider = provider_factory()
    caplog.set_level(logging.DEBUG)

    description = json.dumps(provider.describe())
    result = provider.complete([ChatMessage("user", "hello")])

    assert SECRET not in description
    assert not result.ok
    assert SECRET not in (result.error_message or "")
    assert SECRET not in caplog.text
    assert all(SECRET not in request.full_url for request in requests)
    if name == "gemini":
        completion_request = next(request for request in requests if request.method == "POST")
        assert completion_request.get_header("X-goog-api-key") == SECRET
        assert SECRET not in completion_request.full_url


def test_gemini_list_models_keeps_key_out_of_url(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, **_: Any) -> Response:
        requests.append(request)
        return Response({"models": []})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    provider = GeminiProvider(model="gemini-test", api_key=SECRET)
    assert provider.list_available_models() == ([], None)
    assert SECRET not in requests[0].full_url
    assert requests[0].get_header("X-goog-api-key") == SECRET

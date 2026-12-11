from __future__ import annotations

import http.client
import io
import json
import urllib.error
import urllib.request
from typing import Any, Self

import pytest

from aeh.providers import (
    AnthropicProvider,
    ChatMessage,
    GeminiProvider,
    OpenAIProvider,
)
from aeh.providers.base import ModelProvider
from aeh.providers.factory import build_provider, list_models_checked, register_provider
from aeh.providers.health import check_endpoint_reachable, probe_http_json
from aeh.providers.normalize import OpenAICompatProvider, get_json, post_json
from aeh.providers.retry import ERR_INVALID_RESPONSE, execute_with_retry


class Response:
    def __init__(self, value: Any) -> None:
        self.body = value if isinstance(value, bytes) else json.dumps(value).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def install(monkeypatch: pytest.MonkeyPatch, payload: Any) -> None:
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_args, **_kwargs: Response(payload))


@pytest.mark.parametrize(
    ("provider_factory", "payload"),
    [
        (
            lambda: OpenAIProvider(model="m", api_key="openai-error-token", retries=0),
            {"choices": [{"message": {"content": 1}}]},
        ),
        (
            lambda: OpenAIProvider(model="m", api_key="openai-error-token", retries=0),
            {"choices": [{"message": None}]},
        ),
        (
            lambda: OpenAIProvider(model="m", api_key="openai-error-token", retries=0),
            {"choices": [{"message": {"content": "x"}, "finish_reason": 1}]},
        ),
        (
            lambda: OpenAIProvider(model="m", api_key="openai-error-token", retries=0),
            {"choices": [{"message": {"content": "x"}}], "usage": []},
        ),
        (
            lambda: OpenAIProvider(model="m", api_key="openai-error-token", retries=0),
            {"choices": [{"message": {"content": "x"}}], "usage": {"prompt_tokens": True}},
        ),
        (
            lambda: AnthropicProvider(model="m", api_key="anthropic-error-token", retries=0),
            {"content": None},
        ),
        (
            lambda: AnthropicProvider(model="m", api_key="anthropic-error-token", retries=0),
            {"content": [], "usage": []},
        ),
        (
            lambda: AnthropicProvider(model="m", api_key="anthropic-error-token", retries=0),
            {"content": [], "usage": {"input_tokens": -1}},
        ),
        (
            lambda: AnthropicProvider(model="m", api_key="anthropic-error-token", retries=0),
            {"content": [], "stop_reason": 3},
        ),
        (
            lambda: GeminiProvider(model="m", api_key="gemini-error-token", retries=0),
            {"candidates": []},
        ),
        (
            lambda: GeminiProvider(model="m", api_key="gemini-error-token", retries=0),
            {"candidates": [None]},
        ),
        (
            lambda: GeminiProvider(model="m", api_key="gemini-error-token", retries=0),
            {"candidates": [{"content": None}]},
        ),
        (
            lambda: GeminiProvider(model="m", api_key="gemini-error-token", retries=0),
            {"candidates": [{"content": {"parts": []}, "finishReason": 2}]},
        ),
        (
            lambda: GeminiProvider(model="m", api_key="gemini-error-token", retries=0),
            {"candidates": [{"content": {"parts": []}}], "usageMetadata": []},
        ),
        (
            lambda: GeminiProvider(model="m", api_key="gemini-error-token", retries=0),
            {"candidates": [{"content": {"parts": []}}], "usageMetadata": {"promptTokenCount": -2}},
        ),
    ],
)
def test_malformed_provider_responses_return_invalid_completion(
    monkeypatch: pytest.MonkeyPatch,
    provider_factory: Any,
    payload: dict[str, Any],
) -> None:
    install(monkeypatch, payload)
    completion = provider_factory().complete([ChatMessage("user", "prompt")])
    assert completion.error in {ERR_INVALID_RESPONSE, "EMPTY_RESPONSE"}
    assert completion.text == ""


@pytest.mark.parametrize(
    ("provider_name", "key", "base_url", "payload"),
    [
        ("openai", "openai-discovery-token", "https://api.test/v1", {"data": {}}),
        ("anthropic", "anthropic-discovery-token", "https://api.test/v1", {"data": {}}),
        ("gemini", "gemini-discovery-token", "https://api.test/v1beta", {"models": {}}),
    ],
)
def test_model_discovery_returns_safe_errors_for_invalid_payloads(
    monkeypatch: pytest.MonkeyPatch,
    provider_name: str,
    key: str,
    base_url: str,
    payload: dict[str, Any],
) -> None:
    install(monkeypatch, payload)
    models, reason = list_models_checked(provider_name, key, base_url)
    assert models == []
    assert reason == "Invalid models response"


def test_cloud_model_discovery_classifies_auth_and_network_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = AnthropicProvider(model="claude-test", api_key="anthropic-network-token")
    unauthorized = urllib.error.HTTPError(
        "https://api.test/models", 403, "denied", {}, io.BytesIO(b"")
    )
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(unauthorized)
    )
    models, reason = provider.list_available_models()
    assert models == []
    assert reason == "Authentication failed (HTTP 403)"
    assert not provider.health()

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(urllib.error.URLError("offline")),
    )
    assert provider.list_available_models() == ([], "<urlopen error offline>")
    assert not provider.health()


@pytest.mark.parametrize(
    ("provider_factory", "message"),
    [
        (lambda: OpenAIProvider(model="gpt-test", api_key=""), "openai"),
        (lambda: AnthropicProvider(model="claude-test", api_key=""), "anthropic"),
        (lambda: GeminiProvider(model="gemini-test", api_key=""), "gemini"),
    ],
)
def test_cloud_completion_without_key_fails_before_network(
    monkeypatch: pytest.MonkeyPatch,
    provider_factory: Any,
    message: str,
) -> None:
    def unexpected_request(*_: Any, **__: Any) -> None:
        raise AssertionError("cloud completion must not send prompts without an API key")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_request)

    completion = provider_factory().complete([ChatMessage("user", "private prompt")])

    assert completion.error == "AUTH_ERROR"
    assert completion.error_message == f"Missing API key for provider '{message}'"
    assert completion.attempts == 0


def test_provider_health_and_openai_health_route_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def with_models(request: urllib.request.Request, **_: object) -> Response:
        return Response({"models": [], "data": []})

    monkeypatch.setattr(urllib.request, "urlopen", with_models)
    assert OpenAIProvider(model="gpt", api_key="openai-health-token").health()
    assert not OpenAIProvider(model="gpt").health()
    assert AnthropicProvider(model="claude", api_key="anthropic-health-token").health()
    assert GeminiProvider(model="gemini", api_key="gemini-health-token").health()

    def fallback(request: urllib.request.Request, **_: object) -> Response:
        if request.full_url.endswith("/models"):
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return Response({"status": "ok"})

    monkeypatch.setattr(urllib.request, "urlopen", fallback)
    compatible = OpenAICompatProvider(
        provider_name="test", model="m", base_url="http://server.test/v1"
    )
    assert compatible.health()

    def denied(*_: object, **__: object) -> None:
        raise urllib.error.HTTPError("url", 403, "denied", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", denied)
    assert not compatible.health()


def test_json_helpers_reject_invalid_json_and_non_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch, {"status": "ok"})
    assert check_endpoint_reachable("http://local.test/models")

    install(monkeypatch, b"not-json")
    with pytest.raises(json.JSONDecodeError):
        get_json("http://local.test/models", {}, 1.0)
    data, error = probe_http_json("http://local.test/models")
    assert data is None and error

    install(monkeypatch, [])
    with pytest.raises(TypeError, match="JSON object"):
        post_json("http://local.test/chat", {}, {}, 1.0)
    assert not check_endpoint_reachable("http://local.test/models")


def test_json_helpers_preserve_http_status_and_sanitize_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "header-token-canary"
    error = urllib.error.HTTPError(
        "http://local.test/chat",
        500,
        "failed",
        {},
        io.BytesIO(f"reflected Bearer {secret}".encode()),
    )
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(error)
    )
    with pytest.raises(urllib.error.HTTPError) as caught:
        post_json(
            "http://local.test/chat",
            {},
            {"authorization": f"Bearer {secret}"},
            1.0,
        )
    assert caught.value.code == 500
    assert secret not in caught.value.provider_body


def test_json_helper_preserves_http_error_when_body_read_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class BrokenBody:
        def read(self, *_: object) -> bytes:
            raise http.client.IncompleteRead(b"partial response")

        def close(self) -> None:
            return None

    error = urllib.error.HTTPError(
        "http://local.test/models",
        503,
        "unavailable",
        {},
        BrokenBody(),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(error),
    )

    with pytest.raises(urllib.error.HTTPError) as caught:
        get_json("http://local.test/models", {}, 1.0)

    assert caught.value.code == 503
    assert caught.value.provider_body == ""


def test_retry_tolerates_clock_and_sleep_failures() -> None:
    clock_values = iter([0.0, 0.1])
    result = execute_with_retry(
        lambda: (_ for _ in ()).throw(TimeoutError("timeout")),
        model="m",
        prompt_text_for_fallback="",
        retries=1,
        clock_fn=lambda: next(clock_values),
        sleep_fn=lambda _: (_ for _ in ()).throw(RuntimeError("sleep failed")),
    )
    assert result.error == ERR_INVALID_RESPONSE
    assert result.attempts == 1


def test_retry_uses_fallback_clock_if_injected_clock_fails() -> None:
    calls = 0

    def clock() -> float:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("clock failure")
        return 1.0

    result = execute_with_retry(
        lambda: ("ok", 1, 1, None),
        model="m",
        prompt_text_for_fallback="",
        clock_fn=clock,
    )
    assert result.ok


def test_registry_validation_fake_build_and_legacy_shim() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        register_provider("   ")(lambda **_: None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Duplicate provider"):
        register_provider("extra", aliases=("EXTRA",))(lambda **_: None)  # type: ignore[arg-type]
    assert build_provider("fake", "custom-model").describe()["model"] == "custom-model"

    from aeh.providers.llama_cpp import LlamaCppProvider, LuminaEdgeProvider

    assert LlamaCppProvider is LuminaEdgeProvider


def test_fake_provider_without_user_message_echoes_empty() -> None:
    fake = build_provider("fake", "fake-model")
    assert fake.complete([]).text == "FAKE_RESPONSE: "


def test_abstract_provider_contract_methods_are_abstract() -> None:
    with pytest.raises(NotImplementedError):
        ModelProvider.complete(None, [])
    with pytest.raises(NotImplementedError):
        ModelProvider.health(None)
    with pytest.raises(NotImplementedError):
        ModelProvider.describe(None)

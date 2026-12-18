from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from typing import Any, Self

import pytest

from aeh.providers import (
    available_providers,
    build_provider,
    factory,
    list_models,
    list_models_checked,
)
from aeh.providers.factory import register_provider
from aeh.providers.local.lumina_edge import LuminaEdgeProvider


class Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.body = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def test_registry_and_legacy_alias() -> None:
    providers = available_providers()
    for name in ["anthropic", "deepseek", "fake", "gemini", "groq", "lumina_edge", "openai", "openrouter", "together"]:
        assert name in providers
    assert isinstance(build_provider("llama_cpp", "test"), LuminaEdgeProvider)
    assert isinstance(build_provider("LLAMA-CPP", "test"), LuminaEdgeProvider)
    with pytest.raises(ValueError, match="Unknown provider"):
        build_provider("not-registered", "test")


def test_plugin_registration_is_atomic_when_alias_conflicts() -> None:
    with pytest.raises(ValueError, match="already registered"):
        register_provider("new-plugin", aliases=("fake",))(lambda **_: None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown provider"):
        build_provider("new-plugin", "test")


def test_model_discovery_reports_unsupported_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(factory, "_REGISTRY", factory._REGISTRY.copy())
    factory.register_provider("plugin_without_discovery")(lambda **_: object())  # type: ignore[arg-type]

    assert factory.list_models_checked("plugin_without_discovery") == (
        [],
        "Provider 'plugin_without_discovery' does not support model discovery",
    )


def test_cloud_model_discovery_requires_key_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_request(_: Any, **kwargs: Any) -> None:
        raise AssertionError(
            "model discovery must not make an unauthenticated request "
            f"(options: {tuple(kwargs)})"
        )

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_request)
    models, error = list_models_checked("openai", api_key="")
    assert models == []
    assert error == "Missing API key for provider 'openai'"
    assert list_models("anthropic", api_key="") == []
    assert list_models_checked("google", api_key="") == (
        [],
        "Missing API key for provider 'gemini'",
    )


def test_models_are_discovered_and_gemini_prefix_is_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def urlopen(request: urllib.request.Request, **_: Any) -> Response:
        if "gemini.test" in request.full_url:
            return Response(
                {
                    "models": [
                        {
                            "name": "models/gemini-one",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/text-embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                }
            )
        if "anthropic.test" in request.full_url:
            return Response({"data": [{"id": "claude-one"}]})
        return Response({"data": [{"id": "gpt-one"}, {"id": "gpt-two"}]})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert list_models_checked("openai", "openai-token-canary")[0] == [
        "gpt-one",
        "gpt-two",
    ]
    assert list_models_checked(
        "anthropic",
        "anthropic-token-canary",
        "https://anthropic.test/v1",
    )[0] == ["claude-one"]
    assert list_models_checked(
        "gemini",
        "gemini-token-canary",
        "https://gemini.test/v1beta",
    )[0] == ["gemini-one"]
    assert list_models_checked(
        "google",
        "gemini-token-canary",
        "https://gemini.test/v1beta",
    )[0] == ["gemini-one"]
    assert list_models("fake") == ["fake-model"]


def test_auth_error_returns_safe_reason_and_lumina_allows_empty_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "lumina-token-canary"

    def urlopen(request: urllib.request.Request, **_: Any) -> Response:
        if "cloud.test" in request.full_url:
            raise urllib.error.HTTPError(
                request.full_url,
                401,
                "unauthorized",
                {},
                io.BytesIO(f"echo {secret}".encode()),
            )
        return Response({"data": []})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    models, error = list_models_checked(
        "openai",
        secret,
        "https://cloud.test/v1",
    )
    assert models == []
    assert "401" in (error or "")
    assert secret not in (error or "")
    assert list_models_checked("lumina_edge", base_url="http://lumina.test/v1") == (
        [],
        None,
    )


def test_environment_key_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LUMINA_API_TOKEN", "env-lumina-token-canary")
    provider = build_provider("lumina_edge", "edge-model")
    assert provider.describe()["auth_configured"] is True

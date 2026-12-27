from __future__ import annotations

import json
import urllib.request
from typing import Any, Self

import pytest

from aeh.services.providers import ProviderService


class _Resp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def test_list_providers_exposes_safe_metadata_and_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-1234567890")
    service = ProviderService()

    providers = service.list_providers()
    openai = next(item for item in providers if item["id"] == "openai")
    fake = next(item for item in providers if item["id"] == "fake")

    assert openai["auth_env_var"] == "OPENAI_API_KEY"
    assert openai["auth_configured"] is True
    assert openai["requires_api_key"] is True
    assert openai["default_base_url"] == "https://api.openai.com/v1"
    assert "sk-secret-1234567890" not in json.dumps(openai)

    assert fake["requires_api_key"] is False
    assert fake["auth_configured"] is False


def test_resolve_settings_precedence() -> None:
    service = ProviderService()
    resolved = service.resolve_settings(
        {"timeout_s": 30, "retries": 1, "retry_backoff_s": 5},
        cli_timeout_s=10.0,
        cli_retries=0,
    )

    assert resolved["timeout_s"] == 10.0
    assert resolved["retries"] == 0
    assert resolved["retry_backoff_s"] == 5.0
    assert resolved["sources"] == {
        "timeout_s": "cli",
        "retries": "cli",
        "retry_backoff_s": "yaml",
    }


def test_list_models_fake_provider() -> None:
    service = ProviderService()
    result = service.list_models("fake")

    assert result["provider"] == "fake"
    assert result["ok"] is True
    assert result["models"] == ["fake-model"]
    assert result["error"] is None


def test_check_health_fake_provider() -> None:
    service = ProviderService()
    result = service.check_health("fake", model="fake-model")

    assert result["provider"] == "fake"
    assert result["ok"] is True
    assert result["healthy"] is True
    assert result["error"] is None
    assert result["details"]["provider"] == "fake"


def test_list_models_redacts_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-secret-list-models-1234567890"
    monkeypatch.setenv("OPENAI_API_KEY", secret)

    def _boom(*_: Any, **__: Any) -> Any:
        raise urllib.error.URLError(f"boom {secret}")

    monkeypatch.setattr(urllib.request, "urlopen", _boom)
    service = ProviderService()
    result = service.list_models("openai")

    assert result["provider"] == "openai"
    assert result["ok"] is False
    assert result["models"] == []
    assert secret not in json.dumps(result)
    assert result["error"] is not None


def test_build_provider_returns_instance_without_exposing_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-secret-build-1234567890"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    service = ProviderService()
    provider = service.build_provider("openai", "gpt-test", base_url="https://api.openai.com/v1")

    description = provider.describe()
    assert description["provider"] == "openai"
    assert description["auth_configured"] is True
    assert secret not in json.dumps(description)

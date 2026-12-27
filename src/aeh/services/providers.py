"""Provider configuration, health, and model discovery services."""

from __future__ import annotations

import os
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.base import ModelProvider
from aeh.providers.factory import (
    _REGISTRY,
    _registration,
    available_providers,
    build_provider,
    list_models_checked,
)
from aeh.providers.settings import (
    ResolvedProviderSettings,
    resolve_provider_settings,
)
from aeh.services.types import jsonable


def _safe_provider_metadata(canonical_name: str) -> dict[str, Any]:
    registration = _REGISTRY.get(canonical_name)
    if registration is None:
        # Fallback for unexpected registry state.
        _, registration = _registration(canonical_name)
    env_var = registration.env_var
    configured = bool(env_var and os.environ.get(env_var))
    return {
        "id": registration.canonical_name,
        "name": registration.canonical_name,
        "default_base_url": registration.default_base_url,
        "auth_env_var": env_var,
        "auth_configured": configured,
        "requires_api_key": env_var is not None,
    }


class ProviderService:
    """Safe provider metadata and connectivity operations."""

    def list_providers(self) -> list[dict[str, Any]]:
        return [_safe_provider_metadata(name) for name in available_providers()]

    def get_provider(self, provider: str) -> dict[str, Any]:
        _, registration = _registration(provider)
        return _safe_provider_metadata(registration.canonical_name)

    def resolve_settings(
        self,
        config: dict[str, Any] | None = None,
        *,
        cli_timeout_s: float | None = None,
        cli_retries: int | None = None,
        cli_retry_backoff_s: float | None = None,
        cli_timeout: float | None = None,
        cli_retry_backoff: float | None = None,
    ) -> dict[str, Any]:
        resolved = resolve_provider_settings(
            config or {},
            cli_timeout_s=cli_timeout_s,
            cli_retries=cli_retries,
            cli_retry_backoff_s=cli_retry_backoff_s,
            cli_timeout=cli_timeout,
            cli_retry_backoff=cli_retry_backoff,
        )
        return self._settings_dict(resolved)

    @staticmethod
    def _settings_dict(resolved: ResolvedProviderSettings) -> dict[str, Any]:
        return {
            "timeout_s": resolved.timeout_s,
            "retries": resolved.retries,
            "retry_backoff_s": resolved.retry_backoff_s,
            "sources": resolved.metadata_sources(),
        }

    def list_models(
        self,
        provider: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        _, registration = _registration(provider)
        canonical = registration.canonical_name
        models, reason = list_models_checked(
            canonical,
            api_key=api_key,
            base_url=base_url,
        )
        return {
            "provider": canonical,
            "base_url": base_url or registration.default_base_url,
            "models": list(models),
            "ok": reason is None,
            "error": REDACTOR.mask(reason) if reason else None,
        }

    def check_health(
        self,
        provider: str,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_s: float = 5.0,
        retries: int = 0,
        retry_backoff_s: float = 0.0,
    ) -> dict[str, Any]:
        _, registration = _registration(provider)
        canonical = registration.canonical_name
        model_name = model or "model-health-check"
        try:
            instance = build_provider(
                canonical,
                model=model_name,
                api_key=api_key,
                base_url=base_url,
                timeout_s=timeout_s,
                retries=retries,
                retry_backoff_s=retry_backoff_s,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "provider": canonical,
                "model": model_name,
                "ok": False,
                "healthy": False,
                "error": REDACTOR.mask(str(exc)),
                "details": {},
            }

        describe: dict[str, Any] = {}
        try:
            raw = instance.describe()
            if isinstance(raw, dict):
                describe = jsonable(raw)
        except Exception:  # noqa: BLE001
            describe = {}

        try:
            healthy = bool(instance.health())
            return {
                "provider": canonical,
                "model": model_name,
                "ok": healthy,
                "healthy": healthy,
                "error": None,
                "details": describe,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "provider": canonical,
                "model": model_name,
                "ok": False,
                "healthy": False,
                "error": REDACTOR.mask(str(exc)),
                "details": describe,
            }

    def build_provider(
        self,
        provider: str,
        model: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_s: float = 60.0,
        retries: int = 2,
        retry_backoff_s: float = 2.0,
        **kwargs: Any,
    ) -> ModelProvider:
        """Build a provider instance for internal execution use.

        The returned object may hold credentials internally; callers must not
        serialize or expose it.
        """
        return build_provider(
            provider,
            model,
            api_key=api_key,
            base_url=base_url,
            timeout_s=timeout_s,
            retries=retries,
            retry_backoff_s=retry_backoff_s,
            **kwargs,
        )

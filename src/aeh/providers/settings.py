"""Resolved provider execution settings and provenance.

The existing provider defaults (60 s timeout, 2 retries, 2 s retry backoff)
remain the legacy defaults.  Resolution records where each effective value
came from so manifests and fingerprints can reproduce execution behaviour
without storing credentials or provider secrets.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from aeh.config.modes import ValueSource
from aeh.core.errors import ConfigError

DEFAULT_PROVIDER_TIMEOUT_S = 60.0
DEFAULT_PROVIDER_RETRIES = 2
DEFAULT_PROVIDER_RETRY_BACKOFF_S = 2.0

# Backwards-friendly short aliases.
DEFAULT_TIMEOUT_S = DEFAULT_PROVIDER_TIMEOUT_S
DEFAULT_RETRIES = DEFAULT_PROVIDER_RETRIES
DEFAULT_RETRY_BACKOFF_S = DEFAULT_PROVIDER_RETRY_BACKOFF_S

PROVIDER_SETTING_FIELDS: tuple[str, ...] = ("timeout_s", "retries", "retry_backoff_s")

_CONFIG_ALIASES: dict[str, tuple[str, ...]] = {
    "timeout_s": ("timeout_s", "timeout"),
    "retries": ("retries",),
    "retry_backoff_s": ("retry_backoff_s", "retry_backoff"),
}


def _validated_timeout(value: object, *, name: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or float(value) <= 0.0
    ):
        raise ConfigError(f"config key '{name}' must be a finite number > 0", key=name)
    return float(value)


def _validated_retries(value: object, *, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ConfigError(f"config key '{name}' must be an integer >= 0", key=name)
    return value


def _validated_backoff(value: object, *, name: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or float(value) < 0.0
    ):
        raise ConfigError(f"config key '{name}' must be a finite number >= 0", key=name)
    return float(value)


def validate_provider_settings_config(data: Mapping[str, Any]) -> None:
    """Validate provider settings keys in a raw config mapping."""

    if not isinstance(data, Mapping):
        return
    for field_name, aliases in _CONFIG_ALIASES.items():
        present = [alias for alias in aliases if alias in data]
        if len(present) > 1:
            raise ConfigError(
                "config provider setting is specified using multiple aliases: "
                f"{', '.join(present)}",
                key=present[1],
            )
        if not present:
            continue
        alias = present[0]
        value = data[alias]
        if field_name == "timeout_s":
            _validated_timeout(value, name=alias)
        elif field_name == "retries":
            _validated_retries(value, name=alias)
        else:
            _validated_backoff(value, name=alias)


@dataclass(frozen=True)
class ResolvedProviderSettings:
    """Effective provider timeout/retry settings plus value provenance."""

    timeout_s: float = DEFAULT_PROVIDER_TIMEOUT_S
    retries: int = DEFAULT_PROVIDER_RETRIES
    retry_backoff_s: float = DEFAULT_PROVIDER_RETRY_BACKOFF_S
    sources: Mapping[str, ValueSource] = field(
        default_factory=lambda: {
            "timeout_s": ValueSource.LEGACY_DEFAULT,
            "retries": ValueSource.LEGACY_DEFAULT,
            "retry_backoff_s": ValueSource.LEGACY_DEFAULT,
        }
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "timeout_s",
            _validated_timeout(self.timeout_s, name="timeout_s"),
        )
        object.__setattr__(
            self,
            "retries",
            _validated_retries(self.retries, name="retries"),
        )
        object.__setattr__(
            self,
            "retry_backoff_s",
            _validated_backoff(self.retry_backoff_s, name="retry_backoff_s"),
        )
        if not isinstance(self.sources, Mapping):
            raise ConfigError("provider settings sources must be a mapping")
        normalized_sources: dict[str, ValueSource] = {}
        for field_name in PROVIDER_SETTING_FIELDS:
            raw = self.sources.get(field_name, ValueSource.LEGACY_DEFAULT)
            try:
                normalized_sources[field_name] = (
                    raw if isinstance(raw, ValueSource) else ValueSource(str(raw))
                )
            except ValueError as exc:
                raise ConfigError(
                    f"provider settings source is invalid for {field_name}: {raw!r}",
                    key=field_name,
                ) from exc
        object.__setattr__(self, "sources", normalized_sources)

    def source_for(self, field_name: str) -> ValueSource:
        if field_name not in self.sources:
            raise KeyError(field_name)
        return self.sources[field_name]

    def values(self) -> dict[str, float | int]:
        return {
            "timeout_s": self.timeout_s,
            "retries": self.retries,
            "retry_backoff_s": self.retry_backoff_s,
        }

    def metadata_sources(self) -> dict[str, str]:
        return {
            field_name: self.sources[field_name].value
            for field_name in PROVIDER_SETTING_FIELDS
        }

    def metadata_snapshot(self) -> dict[str, Any]:
        return {
            **self.values(),
            "sources": self.metadata_sources(),
        }


# A convenient shorter alias for callers/tests.
ProviderSettings = ResolvedProviderSettings


def default_provider_settings() -> ResolvedProviderSettings:
    return ResolvedProviderSettings()


def _cli_override(
    field_name: str,
    primary: object | None,
    alias: object | None,
    *,
    alias_name: str,
) -> object | None:
    if primary is not None and alias is not None:
        raise ConfigError(
            f"provider setting {field_name} was specified more than once by CLI",
            key=field_name,
        )
    return primary if primary is not None else alias


def resolve_provider_settings(
    config: Mapping[str, Any] | None = None,
    *,
    cli_timeout_s: float | None = None,
    cli_retries: int | None = None,
    cli_retry_backoff_s: float | None = None,
    cli_timeout: float | None = None,
    cli_retry_backoff: float | None = None,
    timeout_s: float | None = None,
    retries: int | None = None,
    retry_backoff_s: float | None = None,
    timeout: float | None = None,
    retry_backoff: float | None = None,
) -> ResolvedProviderSettings:
    """Resolve provider settings with precedence CLI > YAML > legacy default."""

    data: Mapping[str, Any] = config if isinstance(config, Mapping) else {}
    validate_provider_settings_config(data)

    def _yaml_value(field_name: str) -> Any | None:
        for alias in _CONFIG_ALIASES[field_name]:
            if alias in data:
                return data[alias]
        return None

    timeout_primary = next(
        (
            candidate
            for candidate in (cli_timeout_s, timeout_s, timeout)
            if candidate is not None
        ),
        None,
    )
    timeout_cli = _cli_override(
        "timeout_s",
        timeout_primary,
        cli_timeout,
        alias_name="--timeout",
    )
    retries_cli = cli_retries if cli_retries is not None else retries
    backoff_primary = next(
        (
            candidate
            for candidate in (cli_retry_backoff_s, retry_backoff_s, retry_backoff)
            if candidate is not None
        ),
        None,
    )
    backoff_cli = _cli_override(
        "retry_backoff_s",
        backoff_primary,
        cli_retry_backoff,
        alias_name="--retry-backoff",
    )

    yaml_timeout = _yaml_value("timeout_s")
    yaml_retries = _yaml_value("retries")
    yaml_backoff = _yaml_value("retry_backoff_s")

    if timeout_cli is not None:
        timeout_value = _validated_timeout(timeout_cli, name="--timeout")
        timeout_source = ValueSource.CLI
    elif yaml_timeout is not None:
        timeout_value = _validated_timeout(yaml_timeout, name="timeout_s")
        timeout_source = ValueSource.YAML
    else:
        timeout_value = DEFAULT_PROVIDER_TIMEOUT_S
        timeout_source = ValueSource.LEGACY_DEFAULT

    if retries_cli is not None:
        retries_value = _validated_retries(retries_cli, name="--retries")
        retries_source = ValueSource.CLI
    elif yaml_retries is not None:
        retries_value = _validated_retries(yaml_retries, name="retries")
        retries_source = ValueSource.YAML
    else:
        retries_value = DEFAULT_PROVIDER_RETRIES
        retries_source = ValueSource.LEGACY_DEFAULT

    if backoff_cli is not None:
        backoff_value = _validated_backoff(backoff_cli, name="--retry-backoff")
        backoff_source = ValueSource.CLI
    elif yaml_backoff is not None:
        backoff_value = _validated_backoff(yaml_backoff, name="retry_backoff_s")
        backoff_source = ValueSource.YAML
    else:
        backoff_value = DEFAULT_PROVIDER_RETRY_BACKOFF_S
        backoff_source = ValueSource.LEGACY_DEFAULT

    return ResolvedProviderSettings(
        timeout_s=timeout_value,
        retries=retries_value,
        retry_backoff_s=backoff_value,
        sources={
            "timeout_s": timeout_source,
            "retries": retries_source,
            "retry_backoff_s": backoff_source,
        },
    )


def normalize_provider_settings_values(
    metadata: Mapping[str, Any],
) -> dict[str, float | int]:
    """Extract canonical effective provider values from experiment metadata."""

    result: dict[str, float | int] = {
        "timeout_s": DEFAULT_PROVIDER_TIMEOUT_S,
        "retries": DEFAULT_PROVIDER_RETRIES,
        "retry_backoff_s": DEFAULT_PROVIDER_RETRY_BACKOFF_S,
    }
    sources: list[Mapping[str, Any]] = []
    for key in ("provider_settings", "execution_settings"):
        value = metadata.get(key)
        if isinstance(value, Mapping):
            sources.append(value)
    for field_name in PROVIDER_SETTING_FIELDS:
        raw_value: Any = None
        found = False
        for source in sources:
            if field_name in source:
                candidate = source[field_name]
                if isinstance(candidate, Mapping) and "value" in candidate:
                    candidate = candidate["value"]
                raw_value = candidate
                found = True
                break
        if not found or raw_value is None:
            continue
        if field_name == "timeout_s":
            result[field_name] = _validated_timeout(raw_value, name=field_name)
        elif field_name == "retries":
            result[field_name] = _validated_retries(raw_value, name=field_name)
        else:
            result[field_name] = _validated_backoff(raw_value, name=field_name)
    return result


__all__ = [
    "DEFAULT_PROVIDER_RETRIES",
    "DEFAULT_PROVIDER_RETRY_BACKOFF_S",
    "DEFAULT_PROVIDER_TIMEOUT_S",
    "DEFAULT_RETRIES",
    "DEFAULT_RETRY_BACKOFF_S",
    "DEFAULT_TIMEOUT_S",
    "PROVIDER_SETTING_FIELDS",
    "ProviderSettings",
    "ResolvedProviderSettings",
    "default_provider_settings",
    "normalize_provider_settings_values",
    "resolve_provider_settings",
    "validate_provider_settings_config",
]

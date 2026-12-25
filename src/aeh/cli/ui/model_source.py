"""Model/provider adapter for UI (thin, no network calls)."""

from __future__ import annotations

from typing import Any


def list_provider_options() -> list[dict[str, Any]]:
    """Return the provider names registered by ``aeh.providers.factory``."""

    try:
        from aeh.providers.factory import available_providers

        names = available_providers()
    except Exception as exc:  # noqa: BLE001
        return [
            {
                "provider": "unavailable",
                "status": "error",
                "models": [],
                "note": f"provider factory could not be loaded: {exc}",
            }
        ]
    return [
        {
            "provider": name,
            "status": "available",
            "models": [],
            "note": f"use --provider {name}"
            + ("" if name == "fake" else " --model <model-id>"),
        }
        for name in names
    ]

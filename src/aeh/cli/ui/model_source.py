"""Model/provider adapter for UI (thin)."""

from __future__ import annotations

from typing import Any


def list_provider_options() -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    try:
        # Do not guess API shape; expose presence only.
        options.append({"provider": "aeh.providers.factory", "status": "available", "models": []})
    except Exception:  # noqa: BLE001,S110
        pass
    # Dev fallback
    options.append({
        "provider": "dev-gemini-port",
        "status": "fallback",
        "port": "scripts.dev.gemini_port:GeminiPort",
        "models": [],
        "note": "providers not merged; use --port scripts.dev.gemini_port:GeminiPort",
    })
    return options

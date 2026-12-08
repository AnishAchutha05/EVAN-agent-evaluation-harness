"""Throwaway stdlib-only Gemini API check; this is deliberately not an AEH provider.

Run from the repository with ``python scripts/dev/try_gemini.py``. Configure
GEMINI_API_KEY and optionally GEMINI_MODEL in the ignored repository .env file.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

_REPO_ROOT = Path(__file__).resolve().parents[2]
_API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
_SOURCE_ROOT = _REPO_ROOT / "src"
_EXCLUDED_MODEL_TERMS = ("tts", "image", "audio", "live", "embedding", "veo", "imagen")
if _SOURCE_ROOT.is_dir() and str(_SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SOURCE_ROOT))


def parse_env(text: str) -> dict[str, str]:
    """Parse simple KEY=VALUE lines, comments, and optionally quoted values."""

    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", maxsplit=1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            value = value.split(" #", maxsplit=1)[0].rstrip()
        if key:
            values[key] = value
    return values


def read_local_settings(repo_root: Path = _REPO_ROOT) -> tuple[str, str | None]:
    """Read the API key and optional model without ever printing the key."""

    env_values: dict[str, str] = {}
    env_path = repo_root / ".env"
    try:
        env_values = parse_env(env_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        pass
    api_key = os.environ.get("GEMINI_API_KEY") or env_values.get("GEMINI_API_KEY", "")
    model = os.environ.get("GEMINI_MODEL") or env_values.get("GEMINI_MODEL")
    return api_key.strip(), model.strip() if model else None


def request_json(url: str, api_key: str, payload: dict[str, object] | None = None) -> dict[str, Any]:
    """Issue one HTTPS JSON request with the secret only in the API-key header."""

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"x-goog-api-key": api_key, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise TypeError("API response was not a JSON object")
    return result


def main() -> int:
    """List available models and run one short generateContent request."""

    from aeh.core.redaction import REDACTOR

    api_key, configured_model = read_local_settings()
    REDACTOR.register(api_key)
    if not api_key:
        safe_print("HTTP status: unavailable", "Message: GEMINI_API_KEY is not configured")
        return 2

    try:
        model_response = request_json(f"{_API_ROOT}/models", api_key)
        model_entries = model_response.get("models", [])
        if not isinstance(model_entries, list):
            raise TypeError("models response did not contain a model list")
        models = [
            entry for entry in model_entries
            if isinstance(entry, dict) and _is_text_generation_model(entry)
        ]

        selected = _choose_model(models, configured_model)
        if not selected:
            raise ValueError("no generateContent model found; set GEMINI_MODEL in .env")
        model_path = quote(selected, safe="-")
        url = f"{_API_ROOT}/models/{model_path}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": "Reply with exactly: Gemini connection OK."}]}],
            "generationConfig": {"maxOutputTokens": 64, "temperature": 0},
        }
        started = time.perf_counter()
        generated = request_json(url, api_key, payload)
        latency_s = time.perf_counter() - started
        reply = _extract_reply(generated)
        usage = generated.get("usageMetadata", {})
        if not isinstance(usage, dict):
            usage = {}
        prompt_tokens = usage.get("promptTokenCount", 0)
        completion_tokens = usage.get("candidatesTokenCount", 0)
        safe_print("First 10 available models:")
        for entry in models[:10]:
            safe_print(f"- {entry.get('name', '<unnamed model>')}")
        safe_print(f"Selected model: {selected}")
        safe_print(f"Reply: {reply}")
        safe_print(f"Latency: {latency_s:.3f}s")
        safe_print(f"Tokens: prompt={prompt_tokens}, completion={completion_tokens}")
        return 0
    except HTTPError as exc:
        message = _http_error_message(exc)
        safe_print(f"HTTP status: {exc.code}", f"Message: {message}")
        return 1
    except Exception as exc:  # noqa: BLE001 - prevent tracebacks from exposing unmasked API data
        safe_print("HTTP status: unavailable", f"Message: {exc}")
        return 1


def _choose_model(models: list[dict[str, Any]], configured: str | None) -> str | None:
    if configured:
        return configured.removeprefix("models/")
    for entry in models:
        methods = entry.get("supportedGenerationMethods", [])
        if isinstance(methods, list) and "generateContent" in methods:
            name = entry.get("name")
            if isinstance(name, str) and name:
                return name.removeprefix("models/")
    return None


def _is_text_generation_model(model: dict[str, Any]) -> bool:
    name = model.get("name")
    methods = model.get("supportedGenerationMethods", [])
    return (
        isinstance(name, str)
        and isinstance(methods, list)
        and "generateContent" in methods
        and not any(term in name.casefold() for term in _EXCLUDED_MODEL_TERMS)
    )


def _extract_reply(response: dict[str, Any]) -> str:
    candidates = response.get("candidates", [])
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("generateContent response contained no candidates")
    content = candidates[0].get("content", {})
    parts = content.get("parts", []) if isinstance(content, dict) else []
    if not isinstance(parts, list):
        raise TypeError("generateContent response contained no text parts")
    texts = [part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)]
    if not texts:
        raise ValueError("generateContent response contained no text")
    return "".join(texts)


def _http_error_message(error: HTTPError) -> str:
    try:
        body = error.read().decode("utf-8", errors="replace")
        parsed = json.loads(body)
        if isinstance(parsed, dict):
            error_data = parsed.get("error", {})
            if isinstance(error_data, dict) and isinstance(error_data.get("message"), str):
                return error_data["message"]
        return body or str(error.reason)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return str(error.reason)


def safe_print(*values: object) -> None:
    """Mask every emitted string, including model output and API error details."""

    from aeh.core.redaction import REDACTOR

    print(REDACTOR.mask(" ".join(str(value) for value in values)))


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Self

import pytest

from aeh.core.redaction import REDACTOR
from aeh.providers import ChatMessage, OpenAIProvider
from aeh.providers.health import check_endpoint_reachable, probe_http_json


def test_health_probes_are_non_raising_and_mask_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    REDACTOR.register("safe-test-token")

    def timeout(*_: object, **__: object) -> None:
        raise TimeoutError("safe-test-token error")

    monkeypatch.setattr("urllib.request.urlopen", timeout)
    payload, error = probe_http_json("http://local.test/health")
    assert payload is None
    assert error is not None
    assert "safe-test-token" not in error
    assert not check_endpoint_reachable("http://local.test/health")


def test_lumina_provenance_enrichment_and_standard_server_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aeh.providers.local.lumina_edge import LuminaEdgeProvider

    class Response:
        def __init__(self, value: dict[str, object]) -> None:
            self.body = json.dumps(value).encode()

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return self.body

    def enriched(request: object, **_: object) -> object:
        url = request.full_url  # type: ignore[attr-defined]
        if url.endswith("/health"):
            return Response(
                {
                    "status": "ok",
                    "runtime": {
                        "backend": "mlx",
                        "quantization": "Q4_K_M",
                        "ctx_size": 8192,
                        "cache": [{"n_gpu_layers": 12}],
                    },
                }
            )
        raise AssertionError(f"unexpected route: {url}")

    monkeypatch.setattr("urllib.request.urlopen", enriched)
    provider = LuminaEdgeProvider(model="edge-test", base_url="http://local.test/v1")
    assert provider.describe()["edge_runtime"] == {
        "backend": "mlx",
        "quantization": "Q4_K_M",
        "ctx_size": 8192,
        "n_gpu_layers": 12,
    }
    assert provider.health()

    def standard_server(request: object, **_: object) -> object:
        import urllib.error

        raise urllib.error.HTTPError(
            request.full_url,  # type: ignore[attr-defined]
            404,
            "not found",
            {},
            None,
        )

    monkeypatch.setattr("urllib.request.urlopen", standard_server)
    standard = LuminaEdgeProvider(model="edge-test", base_url="http://local.test/v1")
    assert "edge_runtime" not in standard.describe()
    assert not standard.health()


def test_complete_does_not_raise_on_non_json_or_truncated_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NonJsonResponse:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return b"<html>502 Bad Gateway</html>"

    monkeypatch.setattr("urllib.request.urlopen", lambda *_args, **_kwargs: NonJsonResponse())
    result = OpenAIProvider(model="gpt-test", api_key="openai-token", retries=0).complete(
        [ChatMessage("user", "hello")]
    )
    assert result.error == "INVALID_RESPONSE"
    assert result.text == ""


def test_layer_import_boundaries() -> None:
    root = Path(__file__).parents[3] / "src" / "aeh" / "providers"
    forbidden = {
        "aeh.runner",
        "aeh.metrics",
        "aeh.detectors",
        "aeh.reporting",
        "aeh.tools",
        "aeh.cli",
        "httpx",
        "openai",
        "anthropic",
        "google",
        "langchain",
    }
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imports = [node.module or ""]
            else:
                continue
            assert not any(
                imported == banned or imported.startswith(f"{banned}.")
                for imported in imports
                for banned in forbidden
            ), f"forbidden provider import in {path}: {imports}"

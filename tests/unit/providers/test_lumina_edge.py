from __future__ import annotations

import json
import urllib.request
from typing import Any

from aeh.providers import build_provider
from aeh.providers.local.lumina_edge import LuminaEdgeProvider


class _Resp:
    def __init__(self, payload: dict[str, Any]):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return self._body


def test_lumina_lists_models_without_key(monkeypatch):
    def urlopen(request: urllib.request.Request, **kwargs):
        assert request.full_url.endswith("/v1/models")
        return _Resp({"data": [{"id": "local-model"}]})

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    provider = LuminaEdgeProvider(model="local-model", base_url="http://127.0.0.1:8090/v1")
    models, reason = provider.list_available_models()
    assert models == ["local-model"]
    assert reason is None


def test_lumina_alias_registered():
    provider = build_provider("llama_cpp", "local-model")
    assert isinstance(provider, LuminaEdgeProvider)

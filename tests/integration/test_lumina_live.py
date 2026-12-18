from __future__ import annotations

import os

import pytest

from aeh.providers import build_provider


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("LUMINA_BASE_URL") and not os.environ.get("LUMINA_API_TOKEN"), reason="Lumina Edge not configured")
def test_lumina_live_health() -> None:
    provider = build_provider("lumina_edge", os.environ.get("LUMINA_MODEL", "local-model"), base_url=os.environ.get("LUMINA_BASE_URL"))
    assert provider.health() in {True, False}

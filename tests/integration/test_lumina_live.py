from __future__ import annotations

import os

import pytest

from aeh.architectures.base import Message
from aeh.architectures.parsing import parse
from aeh.providers import build_provider


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("LUMINA_BASE_URL") and not os.environ.get("LUMINA_API_TOKEN"), reason="Lumina Edge not configured")
def test_lumina_live_health_and_text_completion() -> None:
    provider = build_provider(
        "lumina_edge", os.environ.get("LUMINA_MODEL", "local-model"),
        base_url=os.environ.get("LUMINA_BASE_URL"),
    )
    assert provider.health(), "Configured model endpoint failed its health check"
    completion = provider.complete(
        [Message("user", "Reply exactly: FINAL: OK")],
        max_tokens=32, temperature=0.0, seed=42,
    )
    assert not completion.error, completion.error_message
    parsed = parse(completion.text)
    assert parsed[0] == "final"
    assert parsed[1].strip().casefold() == "ok"

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass
class _Completion:
    text: str = "FINAL: 42"
    latency_s: float = 0.0
    total_latency_s: float = 0.0
    prompt_tokens: int | None = 1
    completion_tokens: int | None = 1
    attempts: int = 1
    model: str = "dummy"
    finish_reason: str | None = "stop"
    error: bool | str | None = None
    error_message: str | None = None


class DummyPort:
    def complete(self, messages: Sequence[Any], *, max_tokens: int, temperature: float, seed: int) -> _Completion:
        return _Completion()

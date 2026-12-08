"""Provider-independent ports consumed by the shared execution loop."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from aeh.architectures.base import Message


class ModelCompletion(Protocol):
    """The fields the executor reads from any model implementation."""

    text: str
    latency_s: float
    total_latency_s: float
    prompt_tokens: int | None
    completion_tokens: int | None
    attempts: int
    model: str
    finish_reason: str | None
    error: bool | str | None
    error_message: str | None


class ModelPort(Protocol):
    """Minimal model interface; implementation is independent of providers/."""

    def complete(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        temperature: float,
        seed: int,
    ) -> ModelCompletion:
        """Generate one model reply with the supplied architecture-agnostic seed."""

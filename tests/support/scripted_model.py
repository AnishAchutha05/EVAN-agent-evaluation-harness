"""Deterministic ModelPort fake with per-call reply and error injection."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from aeh.architectures.base import Message


@dataclass(frozen=True)
class ScriptedCompletion:
    """Test completion implementing all fields consumed by ModelPort."""

    text: str = ""
    latency_s: float = 0.01
    total_latency_s: float = 0.01
    prompt_tokens: int | None = 12
    completion_tokens: int | None = 4
    attempts: int = 1
    model: str = "scripted-model"
    finish_reason: str | None = "stop"
    error: bool | str | None = None
    error_message: str | None = None


class ScriptedModel:
    """Return scripted replies in order and expose observed seeds/prompts."""

    def __init__(
        self,
        replies: Sequence[str | ScriptedCompletion],
        *,
        errors: dict[int, str] | None = None,
    ) -> None:
        self.replies = list(replies)
        self.errors = dict(errors or {})
        self.calls: list[dict[str, object]] = []
        self._reply_index = 0

    def complete(
        self,
        messages: Sequence[Message],
        *,
        max_tokens: int,
        temperature: float,
        seed: int,
    ) -> ScriptedCompletion:
        """Return the next scripted result; ``errors`` keys are zero-based calls."""

        self.calls.append(
            {
                "messages": list(messages),
                "max_tokens": max_tokens,
                "temperature": temperature,
                "seed": seed,
            }
        )
        index = self._reply_index
        self._reply_index += 1
        if index in self.errors:
            message = self.errors[index]
            return ScriptedCompletion(error=True, error_message=message)
        if index >= len(self.replies):
            return ScriptedCompletion(error=True, error_message="scripted replies exhausted")
        reply = self.replies[index]
        if isinstance(reply, ScriptedCompletion):
            return reply
        return ScriptedCompletion(text=reply)

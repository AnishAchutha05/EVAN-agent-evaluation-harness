from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from aeh.providers.base import Completion, ModelProvider
from aeh.providers.revision import ModelRevision, available_model_revision


class FakeProvider(ModelProvider):
    def __init__(
        self,
        model: str = "fake-model",
        responses: Sequence[str] | Callable[[list[Any]], str] | None = None,
        latency_s: float = 0.001,
        fail_with: tuple[str, str] | None = None,
        timeout_s: float = 60.0,
        retries: int = 2,
        retry_backoff_s: float = 2.0,
        revision: str | None = None,
    ) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self.retries = retries
        self.retry_backoff_s = retry_backoff_s
        self.responses = responses
        self.latency_s = max(0.0, latency_s)
        self.fail_with = fail_with
        self.call_history: list[tuple[list[Any], int, float, int | None]] = []
        self._response_index = 0
        self.revision = revision
        self._observed_revision: ModelRevision | None = (
            available_model_revision(
                revision, source="provider.fake_revision"
            )
            if revision
            else None
        )

    def observed_model_revision(self) -> ModelRevision | None:
        return self._observed_revision

    def complete(
        self,
        messages: Sequence[Any],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        seed: int | None = 42,
    ) -> Completion:
        recorded = list(messages)
        self.call_history.append((recorded, max_tokens, temperature, seed))
        try:
            if self.fail_with:
                code, message = self.fail_with
                return Completion(
                    text="",
                    latency_s=self.latency_s,
                    total_latency_s=self.latency_s,
                    prompt_tokens=0,
                    completion_tokens=0,
                    attempts=1,
                    model=self.model,
                    finish_reason=None,
                    error=code,
                    error_message=message,
                )

            if callable(self.responses):
                text = self.responses(recorded)
            elif self.responses:
                text = self.responses[self._response_index % len(self.responses)]
                self._response_index += 1
            else:
                user_content = next(
                    (
                        getattr(message, "content", "")
                        for message in reversed(recorded)
                        if getattr(message, "role", None) == "user"
                    ),
                    "",
                )
                text = f"FAKE_RESPONSE: {user_content}"
            prompt_tokens = sum(len(getattr(message, "content", "")) for message in recorded) // 4
            return Completion(
                text=text,
                latency_s=self.latency_s,
                total_latency_s=self.latency_s,
                prompt_tokens=prompt_tokens,
                completion_tokens=len(text) // 4,
                attempts=1,
                model=self.model,
                finish_reason="stop",
            )
        except Exception as exc:  # noqa: BLE001
            return Completion(
                text="",
                latency_s=0.0,
                total_latency_s=self.latency_s,
                prompt_tokens=0,
                completion_tokens=0,
                attempts=1,
                model=self.model,
                finish_reason=None,
                error="INVALID_RESPONSE",
                error_message=str(exc),
            )

    def health(self) -> bool:
        return True

    def describe(self) -> dict[str, str]:
        return {"provider": "fake", "model": self.model, "base_url": "fake://local"}

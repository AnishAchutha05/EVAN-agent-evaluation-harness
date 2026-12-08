from collections.abc import Callable, Sequence

from aeh.providers.base import ChatMessage, Completion, ModelProvider


class FakeProvider(ModelProvider):
    def __init__(
        self,
        model: str = "fake-model",
        responses: Sequence[str] | Callable[[list[ChatMessage]], str] | None = None,
        latency_s: float = 0.001,
        fail_with: tuple[str, str] | None = None,
    ) -> None:
        self.model = model
        self.responses = responses
        self.latency_s = max(0.0, latency_s)
        self.fail_with = fail_with
        self.call_history: list[tuple[list[ChatMessage], int, float, int | None]] = []
        self._response_index = 0

    def complete(
        self,
        messages: list[ChatMessage],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        seed: int | None = 42,
    ) -> Completion:
        self.call_history.append((list(messages), max_tokens, temperature, seed))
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
            text = self.responses(messages)
        elif self.responses:
            text = self.responses[self._response_index % len(self.responses)]
            self._response_index += 1
        else:
            user_content = next(
                (message.content for message in reversed(messages) if message.role == "user"),
                "",
            )
            text = f"FAKE_RESPONSE: {user_content}"
        prompt_tokens = sum(len(message.content) for message in messages) // 4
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

    def health(self) -> bool:
        return True

    def describe(self) -> dict[str, str]:
        return {"provider": "fake", "model": self.model, "base_url": "fake://local"}

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.base import Completion
from aeh.providers.normalize import OpenAICompatProvider
from aeh.providers.retry import ERR_AUTH, error_completion

DEFAULT_BASE_URL = "https://api.openai.com/v1"


class OpenAIProvider(OpenAICompatProvider):
    def __init__(
        self,
        *,
        model: str,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        timeout_s: float = 60.0,
        retries: int = 2,
        retry_backoff_s: float = 2.0,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY")
        if key:
            REDACTOR.register(key)
        super().__init__(
            provider_name="openai",
            model=model,
            base_url=base_url,
            api_key=key,
            timeout_s=timeout_s,
            retries=retries,
            retry_backoff_s=retry_backoff_s,
            extra_headers=extra_headers,
        )

    def complete(
        self,
        messages: Sequence[Any],
        *,
        max_tokens: int = 512,
        temperature: float = 0.0,
        seed: int | None = 42,
    ) -> Completion:
        if not self._api_key:
            return error_completion(
                self.model,
                ERR_AUTH,
                "Missing API key for provider 'openai'",
            )
        try:
            return super().complete(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                seed=seed,
            )
        except Exception as exc:  # noqa: BLE001
            return error_completion(self.model, "INVALID_RESPONSE", str(exc))

    def list_available_models(self) -> tuple[list[str], str | None]:
        if not self._api_key:
            return [], "Missing API key for provider 'openai'"
        return super().list_available_models()

    def health(self) -> bool:
        return bool(self._api_key) and super().health()

    def describe(self) -> dict[str, Any]:
        return super().describe()

import os
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.normalize import OpenAICompatProvider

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
            extra_headers=extra_headers,
        )

    def list_available_models(self) -> tuple[list[str], str | None]:
        if not self._api_key:
            return [], "Missing API key for provider 'openai'"
        return super().list_available_models()

    def health(self) -> bool:
        return bool(self._api_key) and super().health()

    def describe(self) -> dict[str, Any]:
        return super().describe()

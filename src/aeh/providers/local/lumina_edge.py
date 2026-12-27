import os
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.health import probe_http_json
from aeh.providers.normalize import OpenAICompatProvider
from aeh.providers.retry import sanitize_error_message

DEFAULT_BASE_URL = "http://127.0.0.1:8090/v1"
_PROVENANCE_KEYS = {
    "backend",
    "quantization",
    "kv_cache_type_k",
    "kv_cache_type_v",
    "ctx_size",
    "n_gpu_layers",
    "speculative_decoding",
}


class LuminaEdgeProvider(OpenAICompatProvider):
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
        token = api_key if api_key is not None else os.environ.get("LUMINA_API_TOKEN")
        if token:
            REDACTOR.register(token)
        super().__init__(
            provider_name="lumina_edge",
            model=model,
            base_url=base_url,
            api_key=token,
            timeout_s=timeout_s,
            retries=retries,
            retry_backoff_s=retry_backoff_s,
            extra_headers=extra_headers,
        )

    def health(self) -> bool:
        root = self.base_url.rsplit("/v1", 1)[0]
        headers = self._headers()
        timeout_s = min(self.timeout_s, 5.0)
        data, error = probe_http_json(f"{root}/health", headers, timeout_s)
        if data is not None and error is None:
            return True
        data, error = probe_http_json(f"{self.base_url}/models", headers, timeout_s)
        return data is not None and error is None

    def describe(self) -> dict[str, Any]:
        description = super().describe()
        root = self.base_url.rsplit("/v1", 1)[0]
        runtime: dict[str, Any] = {}
        routes = (
            "/health",
            "/config",
            "/context-config",
            "/router/status",
            "/inference/diagnose",
            "/api/health",
            "/api/config",
            "/api/context-config",
            "/api/router/status",
            "/api/inference/diagnose",
        )
        for route in routes:
            data, error = probe_http_json(
                f"{root}{route}",
                self._headers(),
                timeout_s=1.0,
            )
            if data is None or error is not None:
                continue
            _collect_provenance(data, runtime, (self._api_key,) if self._api_key else ())
            if runtime:
                break
        if runtime:
            description["edge_runtime"] = runtime
        return description


def _collect_provenance(value: Any, output: dict[str, Any], secrets: tuple[str, ...] = ()) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _PROVENANCE_KEYS and isinstance(item, (str, int, float, bool)):
                safe_value = (
                    sanitize_error_message(str(item), secrets) if isinstance(item, str) else item
                )
                output[key] = safe_value
            elif isinstance(item, (dict, list)):
                _collect_provenance(item, output, secrets)
    elif isinstance(value, list):
        for item in value:
            _collect_provenance(item, output, secrets)

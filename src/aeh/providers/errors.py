"""Provider errors (internal use only).

Providers must not raise these to the runner/executor. They are converted to a
Completion with error/error_message set by the retry/call boundary.
"""

from __future__ import annotations

from aeh.core.errors import AEHError


class ProviderError(AEHError):
    code = "PROVIDER"


class ProviderConfigError(ProviderError):
    code = "PROVIDER_CONFIG"


class ProviderRequestError(ProviderError):
    code = "PROVIDER_REQUEST"


class ProviderResponseError(ProviderError):
    code = "PROVIDER_RESPONSE"


class UnsupportedResponseError(ProviderResponseError):
    """The response uses a format outside EVAN's text protocol."""

    code = "UNSUPPORTED_RESPONSE"


class RetryableProviderError(ProviderError):
    """Raised internally to signal the retry wrapper should retry."""

    code = "PROVIDER_RETRYABLE"

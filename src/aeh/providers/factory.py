import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from aeh.core.redaction import REDACTOR
from aeh.providers.base import ModelProvider
from aeh.providers.cloud.anthropic import AnthropicProvider
from aeh.providers.cloud.gemini import GeminiProvider
from aeh.providers.cloud.openai import OpenAIProvider
from aeh.providers.fake import FakeProvider
from aeh.providers.local.lumina_edge import DEFAULT_BASE_URL as LUMINA_BASE_URL
from aeh.providers.local.lumina_edge import LuminaEdgeProvider
from aeh.providers.normalize import OpenAICompatProvider

ProviderConstructor = Callable[..., ModelProvider]


@dataclass(frozen=True, slots=True)
class _ProviderRegistration:
    canonical_name: str
    constructor: ProviderConstructor
    env_var: str | None
    default_base_url: str | None


_REGISTRY: dict[str, _ProviderRegistration] = {}


def register_provider(
    name: str,
    *,
    env_var: str | None = None,
    default_base_url: str | None = None,
    aliases: Sequence[str] = (),
) -> Callable[[ProviderConstructor], ProviderConstructor]:
    def decorator(constructor: ProviderConstructor) -> ProviderConstructor:
        canonical_name = name.strip().lower()
        names = tuple(provider_name.strip().lower() for provider_name in (name, *aliases))
        if not canonical_name or any(not provider_name for provider_name in names):
            raise ValueError("Provider names and aliases must not be empty")
        if len(set(names)) != len(names):
            raise ValueError(f"Duplicate provider name or alias for: {canonical_name}")
        duplicate = next(
            (provider_name for provider_name in names if provider_name in _REGISTRY), None
        )
        if duplicate is not None:
            raise ValueError(f"Provider already registered: {duplicate}")
        registration = _ProviderRegistration(canonical_name, constructor, env_var, default_base_url)
        for normalized in names:
            _REGISTRY[normalized] = registration
        return constructor

    return decorator


register_provider(
    "lumina_edge",
    env_var="LUMINA_API_TOKEN",
    default_base_url=LUMINA_BASE_URL,
    aliases=("llama_cpp", "llama-cpp", "local"),
)(LuminaEdgeProvider)
register_provider("openai", env_var="OPENAI_API_KEY", default_base_url="https://api.openai.com/v1")(
    OpenAIProvider
)
register_provider(
    "anthropic", env_var="ANTHROPIC_API_KEY", default_base_url="https://api.anthropic.com/v1"
)(AnthropicProvider)
register_provider(
    "gemini",
    env_var="GEMINI_API_KEY",
    default_base_url="https://generativelanguage.googleapis.com/v1beta",
    aliases=("google",),
)(GeminiProvider)
register_provider("fake", default_base_url="fake://local")(FakeProvider)


def _compat(name: str) -> ProviderConstructor:
    def _make(**kwargs: Any) -> ModelProvider:
        key = kwargs.get("api_key")
        provider = OpenAICompatProvider(provider_name=name, **kwargs)
        if not key:
            def _no_key(messages: Any, *, max_tokens: int = 512, temperature: float = 0.0, seed: int | None = 42):  # type: ignore[override]
                from aeh.providers.retry import ERR_AUTH, error_completion
                return error_completion(
                    str(kwargs.get("model", "")),
                    ERR_AUTH,
                    f"Missing API key for provider '{name}'",
                )

            provider.complete = _no_key  # type: ignore[method-assign]
        return provider
    return _make


for _name, _env, _url in (
    ("deepseek", "DEEPSEEK_API_KEY", "https://api.deepseek.com/v1"),
    ("groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1"),
    ("together", "TOGETHER_API_KEY", "https://api.together.xyz/v1"),
    ("openrouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
):
    register_provider(_name, env_var=_env, default_base_url=_url)(_compat(_name))



def _registration(provider: str) -> tuple[str, _ProviderRegistration]:
    normalized = provider.strip().lower()
    try:
        return normalized, _REGISTRY[normalized]
    except KeyError:
        raise ValueError(f"Unknown provider: {provider}") from None


def _resolve_key(registration: _ProviderRegistration, api_key: str | None) -> str | None:
    key = api_key
    if key is None and registration.env_var:
        key = os.environ.get(registration.env_var)
    if key:
        REDACTOR.register(key)
        return key
    return None


def available_providers() -> list[str]:
    return sorted({registration.canonical_name for registration in _REGISTRY.values()})

PROVIDERS = available_providers()



def build_provider(
    provider: str,
    model: str,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout_s: float = 60.0,
    retries: int = 2,
    retry_backoff_s: float = 2.0,
    **kwargs: Any,
) -> ModelProvider:
    _, registration = _registration(provider)
    key = _resolve_key(registration, api_key)
    constructor = registration.constructor
    if constructor is FakeProvider:
        return constructor(
            model=model,
            timeout_s=timeout_s,
            retries=retries,
            retry_backoff_s=retry_backoff_s,
            **kwargs,
        )
    arguments: dict[str, Any] = {
        "model": model,
        "timeout_s": timeout_s,
        "retries": retries,
        "retry_backoff_s": retry_backoff_s,
        **kwargs,
    }
    if key is not None or registration.env_var is not None:
        arguments["api_key"] = key
    effective_base_url = base_url or registration.default_base_url
    if effective_base_url is not None:
        arguments["base_url"] = effective_base_url
    return constructor(**arguments)


def list_models_checked(
    provider: str,
    api_key: str | None = None,
    base_url: str | None = None,
) -> tuple[list[str], str | None]:
    _, registration = _registration(provider)
    canonical_name = registration.canonical_name
    if canonical_name == "fake":
        return ["fake-model"], None
    key = _resolve_key(registration, api_key)
    requires_key = canonical_name in {"openai", "anthropic", "gemini", "deepseek", "groq", "together", "openrouter"}
    if requires_key and not key:
        return [], f"Missing API key for provider '{canonical_name}'"
    instance = build_provider(
        canonical_name,
        model="model-list",
        api_key=key,
        base_url=base_url,
        timeout_s=5.0,
        retries=0,
    )
    list_method = getattr(instance, "list_available_models", None)
    if not callable(list_method):
        return [], f"Provider '{canonical_name}' does not support model discovery"
    models, reason = list_method()
    return models, REDACTOR.mask(reason) if reason else None


def list_models(
    provider: str,
    api_key: str | None = None,
    base_url: str | None = None,
) -> list[str]:
    return list_models_checked(provider, api_key=api_key, base_url=base_url)[0]

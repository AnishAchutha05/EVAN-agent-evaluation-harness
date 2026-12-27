"""Remote model revision provenance.

Revision/snapshot identifiers are only recorded when a provider/API exposes a
reliable value (normally in an inference response).  When a value is not
available it is represented explicitly as ``unavailable`` rather than guessed.
No credentials, API keys, or authentication headers are ever included.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from aeh.core.errors import ConfigError
from aeh.core.redaction import REDACTOR
from aeh.providers.retry import sanitize_error_message

MODEL_REVISION_SCHEMA_VERSION = 1
REVISION_STATUS_AVAILABLE = "available"
REVISION_STATUS_UNAVAILABLE = "unavailable"
_REVISION_STATUSES = frozenset(
    {REVISION_STATUS_AVAILABLE, REVISION_STATUS_UNAVAILABLE}
)
_ALLOWED_FIELDS = frozenset(
    {
        "schema_version",
        "status",
        "revision",
        "source",
        "reason",
        "provider",
        "model",
        "backend_fingerprint",
    }
)

DEFAULT_UNAVAILABLE_REASON = (
    "provider did not expose a reliable model revision or snapshot identifier"
)
NO_OBSERVATION_REASON = "no model revision has been observed for this run"
LEGACY_UNAVAILABLE_REASON = (
    "legacy manifest does not record model revision provenance"
)
CONFLICT_REASON = (
    "provider reported multiple different model revisions during execution"
)
RESUME_UNVERIFIED_REASON = (
    "resumed execution did not expose a model revision; recorded revision "
    "could not be verified for the full run"
)
RETROACTIVE_UNAVAILABLE_REASON = (
    "earlier executions have unavailable model revision provenance; "
    "a single revision cannot be claimed for the full run"
)


def _clean_optional_text(value: object, *, secrets: tuple[str, ...] = ()) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = sanitize_error_message(value.strip(), secrets)
    cleaned = REDACTOR.mask(cleaned).strip()
    return cleaned or None


@dataclass(frozen=True)
class ModelRevision:
    """Structured model revision state with provenance."""

    status: str
    revision: str | None = None
    source: str | None = None
    reason: str | None = None
    backend_fingerprint: str | None = None

    def __post_init__(self) -> None:
        if self.status not in _REVISION_STATUSES:
            raise ConfigError(
                f"invalid model revision status: {self.status!r}"
            )
        if self.status == REVISION_STATUS_AVAILABLE:
            if not isinstance(self.revision, str) or not self.revision.strip():
                raise ConfigError(
                    "available model revision requires a non-empty revision identifier"
                )
            if self.reason is not None:
                raise ConfigError(
                    "available model revision must not include an unavailable reason"
                )
        else:
            if self.revision is not None:
                raise ConfigError(
                    "unavailable model revision must not include a revision identifier"
                )
            if self.reason is not None and not isinstance(self.reason, str):
                raise ConfigError("model revision unavailable reason must be a string")

    def to_metadata(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schema_version": MODEL_REVISION_SCHEMA_VERSION,
            "status": self.status,
            "revision": self.revision,
            "source": self.source if self.status == REVISION_STATUS_AVAILABLE else None,
            "reason": (
                self.reason
                if self.status == REVISION_STATUS_UNAVAILABLE
                else None
            ),
            "provider": provider,
            "model": model,
        }
        if self.backend_fingerprint is not None:
            result["backend_fingerprint"] = self.backend_fingerprint
        return result


def available_model_revision(
    revision: str,
    *,
    source: str,
    backend_fingerprint: str | None = None,
    secrets: tuple[str, ...] = (),
) -> ModelRevision:
    cleaned_revision = _clean_optional_text(revision, secrets=secrets)
    if cleaned_revision is None:
        return unavailable_model_revision(
            "provider response did not report a usable model revision"
        )
    return ModelRevision(
        status=REVISION_STATUS_AVAILABLE,
        revision=cleaned_revision,
        source=source,
        backend_fingerprint=_clean_optional_text(
            backend_fingerprint, secrets=secrets
        ),
    )


def unavailable_model_revision(
    reason: str = DEFAULT_UNAVAILABLE_REASON,
    *,
    backend_fingerprint: str | None = None,
    secrets: tuple[str, ...] = (),
) -> ModelRevision:
    cleaned_reason = _clean_optional_text(reason, secrets=secrets) or (
        DEFAULT_UNAVAILABLE_REASON
    )
    return ModelRevision(
        status=REVISION_STATUS_UNAVAILABLE,
        reason=cleaned_reason,
        backend_fingerprint=_clean_optional_text(
            backend_fingerprint, secrets=secrets
        ),
    )


def initial_model_revision(
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Return an explicit unavailable provenance snapshot before execution."""

    return unavailable_model_revision(NO_OBSERVATION_REASON).to_metadata(
        provider=provider, model=model
    )


def legacy_model_revision() -> dict[str, Any]:
    return unavailable_model_revision(LEGACY_UNAVAILABLE_REASON).to_metadata()


def _extract_backend_fingerprint(
    response: Mapping[str, Any], *, secrets: tuple[str, ...] = ()
) -> str | None:
    for field_name in ("system_fingerprint", "systemFingerprint"):
        value = _clean_optional_text(response.get(field_name), secrets=secrets)
        if value is not None:
            return value
    return None


def extract_openai_compat_revision(
    response: Mapping[str, Any],
    *,
    secrets: tuple[str, ...] = (),
) -> ModelRevision:
    revision = _clean_optional_text(response.get("model"), secrets=secrets)
    backend_fingerprint = _extract_backend_fingerprint(response, secrets=secrets)
    if revision is not None:
        return available_model_revision(
            revision,
            source="response.model",
            backend_fingerprint=backend_fingerprint,
            secrets=secrets,
        )
    return unavailable_model_revision(
        "provider response did not report a model revision",
        backend_fingerprint=backend_fingerprint,
        secrets=secrets,
    )


def extract_anthropic_revision(
    response: Mapping[str, Any],
    *,
    secrets: tuple[str, ...] = (),
) -> ModelRevision:
    revision = _clean_optional_text(response.get("model"), secrets=secrets)
    if revision is not None:
        return available_model_revision(
            revision, source="response.model", secrets=secrets
        )
    return unavailable_model_revision(
        "provider response did not report a model revision",
        secrets=secrets,
    )


def extract_gemini_revision(
    response: Mapping[str, Any],
    *,
    secrets: tuple[str, ...] = (),
) -> ModelRevision:
    revision = _clean_optional_text(
        response.get("modelVersion"), secrets=secrets
    )
    source = "response.modelVersion"
    if revision is None:
        revision = _clean_optional_text(response.get("model"), secrets=secrets)
        source = "response.model"
    if revision is not None:
        return available_model_revision(
            revision, source=source, secrets=secrets
        )
    return unavailable_model_revision(
        "provider response did not report a model revision",
        secrets=secrets,
    )


def extract_response_revision(
    response: Mapping[str, Any],
    *,
    secrets: tuple[str, ...] = (),
) -> ModelRevision:
    """Generic extraction used by OpenAI-compatible response shapes."""

    return extract_openai_compat_revision(response, secrets=secrets)


def merge_observed_revision(
    current: ModelRevision | None,
    observed: ModelRevision | None,
) -> ModelRevision | None:
    """Merge revision observations during one provider instance's lifetime."""

    if observed is None:
        return current
    if current is None:
        return observed
    if (
        current.status == REVISION_STATUS_UNAVAILABLE
        and current.reason == CONFLICT_REASON
    ):
        return current
    if (
        current.status == REVISION_STATUS_AVAILABLE
        and observed.status == REVISION_STATUS_AVAILABLE
    ):
        if current.revision != observed.revision:
            return unavailable_model_revision(CONFLICT_REASON)
        return ModelRevision(
            status=REVISION_STATUS_AVAILABLE,
            revision=current.revision,
            source=current.source or observed.source,
            backend_fingerprint=(
                observed.backend_fingerprint or current.backend_fingerprint
            ),
        )
    if current.status == REVISION_STATUS_AVAILABLE:
        # A later response omitting the field does not erase an already
        # observed revision, but never downgrade a known value to a guess.
        return current
    if observed.status == REVISION_STATUS_AVAILABLE:
        return observed
    return observed


def normalize_model_revision(
    value: object,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize revision provenance stored in metadata."""

    if isinstance(value, ModelRevision):
        return value.to_metadata(
            provider=provider if provider is not None else None,
            model=model if model is not None else None,
        )
    if not isinstance(value, Mapping):
        raise ConfigError("model_revision provenance must be a mapping")
    unknown = sorted(
        str(key) for key in value if str(key) not in _ALLOWED_FIELDS
    )
    if unknown:
        raise ConfigError(
            "model_revision provenance contains unsupported field(s): "
            f"{', '.join(unknown)}"
        )
    schema = value.get("schema_version", MODEL_REVISION_SCHEMA_VERSION)
    if (
        isinstance(schema, bool)
        or not isinstance(schema, int)
        or schema != MODEL_REVISION_SCHEMA_VERSION
    ):
        raise ConfigError(
            "unsupported model_revision schema version: "
            f"{schema!r} (expected {MODEL_REVISION_SCHEMA_VERSION})"
        )
    status = value.get("status")
    if status not in _REVISION_STATUSES:
        raise ConfigError(f"invalid model_revision status: {status!r}")
    revision_raw = value.get("revision")
    source_raw = value.get("source")
    reason_raw = value.get("reason")
    provider_raw = value.get("provider", provider)
    model_raw = value.get("model", model)

    if status == REVISION_STATUS_AVAILABLE:
        revision = _clean_optional_text(revision_raw)
        if revision is None:
            raise ConfigError(
                "available model_revision requires a non-empty revision"
            )
        if reason_raw not in (None, ""):
            raise ConfigError(
                "available model_revision must not include an unavailable reason"
            )
        result: dict[str, Any] = {
            "schema_version": MODEL_REVISION_SCHEMA_VERSION,
            "status": REVISION_STATUS_AVAILABLE,
            "revision": revision,
            "source": _clean_optional_text(source_raw),
            "reason": None,
            "provider": _clean_optional_text(provider_raw),
            "model": _clean_optional_text(model_raw),
        }
    else:
        if revision_raw not in (None, ""):
            raise ConfigError(
                "unavailable model_revision must not include a revision"
            )
        reason = _clean_optional_text(reason_raw) or DEFAULT_UNAVAILABLE_REASON
        result = {
            "schema_version": MODEL_REVISION_SCHEMA_VERSION,
            "status": REVISION_STATUS_UNAVAILABLE,
            "revision": None,
            "source": None,
            "reason": reason,
            "provider": _clean_optional_text(provider_raw),
            "model": _clean_optional_text(model_raw),
        }
    if "backend_fingerprint" in value:
        backend = _clean_optional_text(value.get("backend_fingerprint"))
        if backend is not None:
            result["backend_fingerprint"] = backend
    return result


def metadata_model_revision(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """Return normalized metadata revision provenance.

    Metadata created before revision provenance existed is treated as
    explicitly unavailable rather than as a pinned revision.
    """

    if "model_revision" not in metadata or metadata.get("model_revision") is None:
        return legacy_model_revision()
    return normalize_model_revision(metadata.get("model_revision"))


def known_model_revision_for_fingerprint(
    metadata: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Return only known revision information for fingerprint v2.

    Unavailable revisions are recorded explicitly in metadata but are omitted
    from the fingerprint payload so pre-existing v2 manifests without revision
    provenance keep their established fingerprints.
    """

    if "model_revision" not in metadata or metadata.get("model_revision") is None:
        return None
    normalized = normalize_model_revision(metadata.get("model_revision"))
    if normalized["status"] != REVISION_STATUS_AVAILABLE:
        return None
    return {
        "status": REVISION_STATUS_AVAILABLE,
        "revision": normalized["revision"],
    }


def compare_model_revision_provenance(
    existing_metadata: Mapping[str, Any],
    requested_metadata: Mapping[str, Any],
) -> list[str]:
    """Return human-readable incompatibilities for revision provenance."""

    existing = metadata_model_revision(existing_metadata)
    requested = metadata_model_revision(requested_metadata)
    if existing["status"] != requested["status"]:
        return [
            (
                "model_revision.status: "
                f"manifest={existing['status']!r}, "
                f"requested={requested['status']!r}"
            )
        ]
    if (
        existing["status"] == REVISION_STATUS_AVAILABLE
        and existing["revision"] != requested["revision"]
    ):
        return [
            (
                "model_revision.revision: "
                f"manifest={existing['revision']!r}, "
                f"requested={requested['revision']!r}"
            )
        ]
    return []


def observed_revision_from_model(model: object) -> ModelRevision | None:
    """Extract an observed revision from a provider/model instance, if any."""

    observed_method = getattr(model, "observed_model_revision", None)
    if callable(observed_method):
        try:
            observed = observed_method()
        except Exception:  # noqa: BLE001 - observation must never change execution
            return None
        if isinstance(observed, ModelRevision):
            return observed
        if isinstance(observed, Mapping):
            try:
                normalized = normalize_model_revision(observed)
            except ConfigError:
                return None
            return _revision_from_normalized(normalized)
    provenance_method = getattr(model, "model_revision_provenance", None)
    if callable(provenance_method):
        try:
            provenance = provenance_method()
        except Exception:  # noqa: BLE001
            return None
        if isinstance(provenance, Mapping):
            try:
                normalized = normalize_model_revision(provenance)
            except ConfigError:
                return None
            if normalized["status"] == REVISION_STATUS_AVAILABLE:
                return _revision_from_normalized(normalized)
            return None
    attribute = getattr(model, "model_revision", None)
    if isinstance(attribute, ModelRevision):
        return attribute
    if isinstance(attribute, Mapping):
        try:
            normalized = normalize_model_revision(attribute)
        except ConfigError:
            return None
        if normalized["status"] == REVISION_STATUS_AVAILABLE:
            return _revision_from_normalized(normalized)
    return None


class ModelRevisionMismatchError(RuntimeError):
    """Raised when a resumed run observes a different remote revision."""

    def __init__(self, expected: str, observed: str) -> None:
        self.expected = expected
        self.observed = observed
        super().__init__(
            "model revision mismatch during resumed execution: "
            f"manifest={expected!r}, observed={observed!r}"
        )


class RevisionVerificationGuard:
    """Transparent model proxy that fails closed on revision mismatch.

    The guard never issues extra model calls. It observes only revisions
    reported by the underlying model's normal inference responses.
    """

    def __init__(self, model: object, expected_revision: str) -> None:
        self._model = model
        self.expected_revision = expected_revision
        self.calls = 0
        self.violations: list[str] = []

    def complete(self, messages: object, **kwargs: object) -> object:
        if self.violations:
            raise ModelRevisionMismatchError(
                self.expected_revision, self._first_violation_observed()
            )
        self.calls += 1
        completion = self._model.complete(messages, **kwargs)
        observed = observed_revision_from_model(self._model)
        if (
            observed is not None
            and observed.status == REVISION_STATUS_AVAILABLE
            and observed.revision != self.expected_revision
        ):
            self.violations.append(
                "model_revision.revision: "
                f"manifest={self.expected_revision!r}, "
                f"observed={observed.revision!r}"
            )
            raise ModelRevisionMismatchError(
                self.expected_revision, str(observed.revision)
            )
        return completion

    def _first_violation_observed(self) -> str:
        if not self.violations:
            return "unknown"
        message = self.violations[0]
        marker = "observed="
        if marker in message:
            return message.rsplit(marker, 1)[1].strip().strip("'\"")
        return "unknown"

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)


def _revision_from_normalized(normalized: Mapping[str, Any]) -> ModelRevision:
    if normalized["status"] == REVISION_STATUS_AVAILABLE:
        return ModelRevision(
            status=REVISION_STATUS_AVAILABLE,
            revision=str(normalized["revision"]),
            source=normalized.get("source"),
            backend_fingerprint=normalized.get("backend_fingerprint"),
        )
    return unavailable_model_revision(
        str(normalized.get("reason") or DEFAULT_UNAVAILABLE_REASON),
        backend_fingerprint=normalized.get("backend_fingerprint"),
    )


def reconcile_revision_provenance(
    stored: Mapping[str, Any] | ModelRevision | None,
    observed: ModelRevision | None,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Merge stored manifest provenance with newly observed revision state.

    Returns ``(provenance, conflicts)``.  A non-empty conflict list means the
    observed remote revision disagrees with the manifest's known revision and
    the manifest must not be silently updated.
    """

    stored_norm: dict[str, Any] | None = None
    if isinstance(stored, ModelRevision):
        stored_norm = stored.to_metadata(provider=provider, model=model)
    elif isinstance(stored, Mapping):
        stored_norm = normalize_model_revision(
            stored, provider=provider, model=model
        )
    if observed is None:
        if stored_norm is not None:
            return stored_norm, []
        return initial_model_revision(provider=provider, model=model), []
    if stored_norm is None:
        return observed.to_metadata(provider=provider, model=model), []
    observed_provider = provider or stored_norm.get("provider")
    observed_model = model or stored_norm.get("model")
    if (
        stored_norm["status"] == REVISION_STATUS_AVAILABLE
        and observed.status == REVISION_STATUS_AVAILABLE
    ):
        if stored_norm["revision"] != observed.revision:
            return stored_norm, [
                (
                    "model_revision.revision: "
                    f"manifest={stored_norm['revision']!r}, "
                    f"observed={observed.revision!r}"
                )
            ]
        return stored_norm, []
    if stored_norm["status"] == REVISION_STATUS_AVAILABLE:
        return stored_norm, []
    if observed.status == REVISION_STATUS_AVAILABLE:
        return observed.to_metadata(
            provider=observed_provider, model=observed_model
        ), []
    if stored_norm["status"] == REVISION_STATUS_UNAVAILABLE:
        # Adopt the observed unavailable reason when a response was actually
        # observed, but keep stable metadata when resuming with no calls.
        return observed.to_metadata(
            provider=observed_provider, model=observed_model
        ), []
    return stored_norm, []


def finalize_run_revision_provenance(
    stored: Mapping[str, Any] | ModelRevision | None,
    observed: ModelRevision | None,
    *,
    provider: str | None = None,
    model: str | None = None,
    had_prior_executions: bool = False,
    new_calls: bool = True,
) -> dict[str, Any]:
    """Compute the provenance snapshot to persist after a run invocation.

    The merge is intentionally conservative: an unavailable observation never
    turns into a guessed revision, a revision conflict becomes explicitly
    unavailable, and a known revision is not extended over earlier executions
    whose provenance was unavailable.
    """

    stored_norm: dict[str, Any] | None = None
    if isinstance(stored, ModelRevision):
        stored_norm = stored.to_metadata(provider=provider, model=model)
    elif isinstance(stored, Mapping):
        stored_norm = normalize_model_revision(
            stored, provider=provider, model=model
        )
    if observed is None:
        if stored_norm is not None:
            return stored_norm
        return initial_model_revision(provider=provider, model=model)
    observed_provider = provider or (stored_norm or {}).get("provider")
    observed_model = model or (stored_norm or {}).get("model")
    if stored_norm is None:
        if (
            observed.status == REVISION_STATUS_AVAILABLE
            and had_prior_executions
        ):
            return unavailable_model_revision(
                RETROACTIVE_UNAVAILABLE_REASON
            ).to_metadata(provider=observed_provider, model=observed_model)
        return observed.to_metadata(
            provider=observed_provider, model=observed_model
        )
    if stored_norm["status"] == REVISION_STATUS_AVAILABLE:
        if observed.status == REVISION_STATUS_AVAILABLE:
            if observed.revision != stored_norm["revision"]:
                return unavailable_model_revision(CONFLICT_REASON).to_metadata(
                    provider=observed_provider, model=observed_model
                )
            result = dict(stored_norm)
            if observed.backend_fingerprint:
                result["backend_fingerprint"] = observed.backend_fingerprint
            return result
        if not new_calls:
            return stored_norm
        if observed.reason == CONFLICT_REASON:
            return unavailable_model_revision(CONFLICT_REASON).to_metadata(
                provider=observed_provider, model=observed_model
            )
        return unavailable_model_revision(RESUME_UNVERIFIED_REASON).to_metadata(
            provider=observed_provider, model=observed_model
        )
    # Stored provenance is unavailable.
    if observed.status == REVISION_STATUS_AVAILABLE:
        if had_prior_executions:
            return unavailable_model_revision(
                RETROACTIVE_UNAVAILABLE_REASON
            ).to_metadata(provider=observed_provider, model=observed_model)
        return observed.to_metadata(
            provider=observed_provider, model=observed_model
        )
    if not new_calls and stored_norm.get("reason") in {
        NO_OBSERVATION_REASON,
        LEGACY_UNAVAILABLE_REASON,
    }:
        return stored_norm
    return observed.to_metadata(
        provider=observed_provider, model=observed_model
    )


__all__ = [
    "CONFLICT_REASON",
    "DEFAULT_UNAVAILABLE_REASON",
    "LEGACY_UNAVAILABLE_REASON",
    "MODEL_REVISION_SCHEMA_VERSION",
    "NO_OBSERVATION_REASON",
    "RESUME_UNVERIFIED_REASON",
    "RETROACTIVE_UNAVAILABLE_REASON",
    "REVISION_STATUS_AVAILABLE",
    "REVISION_STATUS_UNAVAILABLE",
    "ModelRevision",
    "ModelRevisionMismatchError",
    "RevisionVerificationGuard",
    "available_model_revision",
    "compare_model_revision_provenance",
    "extract_anthropic_revision",
    "extract_gemini_revision",
    "extract_openai_compat_revision",
    "extract_response_revision",
    "finalize_run_revision_provenance",
    "initial_model_revision",
    "known_model_revision_for_fingerprint",
    "legacy_model_revision",
    "merge_observed_revision",
    "metadata_model_revision",
    "normalize_model_revision",
    "observed_revision_from_model",
    "reconcile_revision_provenance",
    "unavailable_model_revision",
]

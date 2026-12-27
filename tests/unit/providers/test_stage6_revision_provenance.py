from __future__ import annotations

import copy
import json
import urllib.request
from pathlib import Path
from typing import Any, Self

import pytest

from aeh.config.identity import build_execution_identity
from aeh.config.metadata import (
    build_experiment_metadata,
    compare_experiment_metadata,
    compatibility_payload_v2,
    experiment_fingerprint,
    experiment_fingerprint_v1,
    legacy_metadata_from_manifest,
    metadata_from_manifest,
    verify_manifest_fingerprint,
)
from aeh.config.selection import resolve_experiment_selection
from aeh.core.errors import ConfigError
from aeh.providers import (
    AnthropicProvider,
    ChatMessage,
    FakeProvider,
    GeminiProvider,
    OpenAIProvider,
)
from aeh.providers.local.lumina_edge import LuminaEdgeProvider
from aeh.providers.revision import (
    CONFLICT_REASON,
    NO_OBSERVATION_REASON,
    RESUME_UNVERIFIED_REASON,
    RETROACTIVE_UNAVAILABLE_REASON,
    REVISION_STATUS_AVAILABLE,
    REVISION_STATUS_UNAVAILABLE,
    ModelRevision,
    available_model_revision,
    extract_anthropic_revision,
    extract_gemini_revision,
    extract_openai_compat_revision,
    finalize_run_revision_provenance,
    initial_model_revision,
    merge_observed_revision,
    metadata_model_revision,
    normalize_model_revision,
    observed_revision_from_model,
    unavailable_model_revision,
)
from aeh.tasks.loader import load_tasks

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
SECRET = "sk-stage6-secret-canary-1234567890"


class Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.body = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def _install_urlopen(
    monkeypatch: pytest.MonkeyPatch,
    payloads: list[dict[str, Any]],
) -> list[urllib.request.Request]:
    requests: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, **_: Any) -> Response:
        requests.append(request)
        index = min(len(requests) - 1, len(payloads) - 1)
        return Response(payloads[index])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return requests


def _openai_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }
    payload.update(overrides)
    return payload


def _anthropic_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "content": [{"type": "text", "text": "ok"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    payload.update(overrides)
    return payload


def _gemini_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "candidates": [
            {
                "content": {"parts": [{"text": "ok"}]},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    ("provider_factory", "payload", "expected_revision", "expected_source"),
    [
        (
            lambda: OpenAIProvider(
                model="gpt-alias", api_key=SECRET, retries=0
            ),
            _openai_payload(
                model="gpt-alias-2026-01-01",
                system_fingerprint="fp_stage6_one",
            ),
            "gpt-alias-2026-01-01",
            "response.model",
        ),
        (
            lambda: AnthropicProvider(
                model="claude-alias", api_key=SECRET, retries=0
            ),
            _anthropic_payload(model="claude-alias-20260101"),
            "claude-alias-20260101",
            "response.model",
        ),
        (
            lambda: GeminiProvider(
                model="gemini-alias", api_key=SECRET, retries=0
            ),
            _gemini_payload(modelVersion="gemini-alias-001"),
            "gemini-alias-001",
            "response.modelVersion",
        ),
        (
            lambda: LuminaEdgeProvider(
                model="local-alias", api_key=SECRET, retries=0
            ),
            _openai_payload(model="local-alias-2026-01-01"),
            "local-alias-2026-01-01",
            "response.model",
        ),
    ],
)
def test_provider_response_revision_is_recorded_without_extra_requests(
    monkeypatch: pytest.MonkeyPatch,
    provider_factory: Any,
    payload: dict[str, Any],
    expected_revision: str,
    expected_source: str,
) -> None:
    requests = _install_urlopen(monkeypatch, [payload])
    provider = provider_factory()

    completion = provider.complete([ChatMessage("user", "hello")])

    assert completion.ok
    assert len(requests) == 1, "revision provenance must not add model/API calls"
    observed = provider.observed_model_revision()
    assert isinstance(observed, ModelRevision)
    assert observed.status == REVISION_STATUS_AVAILABLE
    assert observed.revision == expected_revision
    assert observed.source == expected_source
    assert observed.reason is None
    snapshot = observed.to_metadata(provider="test", model="test")
    assert snapshot["schema_version"] == 1
    assert SECRET not in json.dumps(snapshot, sort_keys=True)
    if isinstance(provider, OpenAIProvider):
        assert observed.backend_fingerprint == "fp_stage6_one"


def test_openai_response_system_fingerprint_without_model_stays_unavailable() -> None:
    revision = extract_openai_compat_revision(
        {"system_fingerprint": "fp_only"}
    )
    assert revision.status == REVISION_STATUS_UNAVAILABLE
    assert revision.revision is None
    assert revision.backend_fingerprint == "fp_only"
    assert "did not report a model revision" in str(revision.reason)


def test_provider_revision_unavailable_is_explicit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _install_urlopen(monkeypatch, [_openai_payload()])
    provider = OpenAIProvider(model="gpt-alias", api_key=SECRET, retries=0)

    completion = provider.complete([ChatMessage("user", "hello")])

    assert completion.ok
    assert len(requests) == 1
    observed = provider.observed_model_revision()
    assert isinstance(observed, ModelRevision)
    assert observed.status == REVISION_STATUS_UNAVAILABLE
    assert observed.revision is None
    assert observed.reason
    assert "did not report" in observed.reason


def test_provider_conflicting_revisions_become_explicitly_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = _install_urlopen(
        monkeypatch,
        [
            _openai_payload(model="gpt-revision-a"),
            _openai_payload(model="gpt-revision-b"),
        ],
    )
    provider = OpenAIProvider(model="gpt-alias", api_key=SECRET, retries=0)

    assert provider.complete([ChatMessage("user", "one")]).ok
    first = provider.observed_model_revision()
    assert first is not None and first.revision == "gpt-revision-a"

    assert provider.complete([ChatMessage("user", "two")]).ok
    observed = provider.observed_model_revision()
    assert observed is not None
    assert observed.status == REVISION_STATUS_UNAVAILABLE
    assert observed.revision is None
    assert observed.reason == CONFLICT_REASON
    assert len(requests) == 2


def test_revision_extraction_redacts_credentials() -> None:
    openai_revision = extract_openai_compat_revision(
        {
            "model": f"model-{SECRET}",
            "system_fingerprint": f"fp-{SECRET}",
        },
        secrets=(SECRET,),
    )
    assert openai_revision.status == REVISION_STATUS_AVAILABLE
    assert SECRET not in json.dumps(
        openai_revision.to_metadata(), sort_keys=True
    )

    anthropic_revision = extract_anthropic_revision(
        {"model": f"claude-{SECRET}"}, secrets=(SECRET,)
    )
    assert SECRET not in json.dumps(
        anthropic_revision.to_metadata(), sort_keys=True
    )

    gemini_revision = extract_gemini_revision(
        {"modelVersion": f"gemini-{SECRET}"}, secrets=(SECRET,)
    )
    assert SECRET not in json.dumps(
        gemini_revision.to_metadata(), sort_keys=True
    )

    normalized = normalize_model_revision(
        {
            "status": "available",
            "revision": f"rev-{SECRET}",
            "source": "response.model",
            "provider": f"provider-{SECRET}",
            "model": f"model-{SECRET}",
        }
    )
    assert SECRET not in json.dumps(normalized, sort_keys=True)


def test_fake_provider_and_custom_models_default_to_no_revision() -> None:
    fake = FakeProvider()
    assert observed_revision_from_model(fake) is None
    assert observed_revision_from_model(object()) is None

    with_revision = FakeProvider(revision="fake-revision-1")
    observed = observed_revision_from_model(with_revision)
    assert observed is not None
    assert observed.status == REVISION_STATUS_AVAILABLE
    assert observed.revision == "fake-revision-1"
    assert observed.source == "provider.fake_revision"


def _metadata(model_revision: Any | None = None) -> dict[str, Any]:
    tasks, task_hash = load_tasks(TASK_FIXTURE)
    selection = resolve_experiment_selection(
        {"architectures": ["stateful"]}, tasks
    )
    return build_experiment_metadata(
        selection,
        seed=7,
        task_file_sha256=task_hash,
        execution_settings={
            "max_tokens": 32,
            "temperature": 0.0,
            "provider": "openai",
            "model": "gpt-alias",
            "base_url": None,
        },
        model_revision=model_revision,
    )


def test_metadata_records_explicit_model_revision_provenance() -> None:
    metadata = _metadata()
    revision = metadata["model_revision"]
    assert revision["schema_version"] == 1
    assert revision["status"] == REVISION_STATUS_UNAVAILABLE
    assert revision["revision"] is None
    assert revision["reason"] == NO_OBSERVATION_REASON
    assert revision["provider"] == "openai"
    assert revision["model"] == "gpt-alias"

    available = _metadata(
        available_model_revision(
            "gpt-alias-2026-01-01", source="response.model"
        )
    )
    assert available["model_revision"]["status"] == REVISION_STATUS_AVAILABLE
    assert available["model_revision"]["revision"] == "gpt-alias-2026-01-01"
    assert available["model_revision"]["source"] == "response.model"
    assert available["model_revision"]["reason"] is None

    # Legacy manifests with metadata that predates provenance are represented
    # explicitly as unavailable rather than as a pinned revision.
    legacy = legacy_metadata_from_manifest()
    assert legacy["model_revision"]["status"] == REVISION_STATUS_UNAVAILABLE
    assert legacy["model_revision"]["revision"] is None
    assert "legacy" in legacy["model_revision"]["reason"]

    stored = metadata_from_manifest(
        {"experiment_metadata": metadata}
    )
    assert stored["model_revision"] == metadata["model_revision"]


def test_known_revision_is_in_v2_fingerprint_and_unavailable_is_not_a_pin() -> None:
    unavailable = _metadata()
    available_r1 = _metadata(
        available_model_revision("gpt-r1", source="response.model")
    )
    available_r2 = _metadata(
        available_model_revision("gpt-r2", source="response.model")
    )
    legacy_payload_metadata = copy.deepcopy(unavailable)
    legacy_payload_metadata.pop("model_revision")

    assert compatibility_payload_v2(unavailable).get("model_revision") is None
    assert compatibility_payload_v2(available_r1)["model_revision"] == {
        "status": "available",
        "revision": "gpt-r1",
    }
    # Unavailable provenance is recorded in metadata but must not make an
    # old v2 fingerprint or claim a fixed revision.
    assert experiment_fingerprint(unavailable) == experiment_fingerprint(
        legacy_payload_metadata
    )
    assert experiment_fingerprint(available_r1) != experiment_fingerprint(
        unavailable
    )
    assert experiment_fingerprint(available_r1) != experiment_fingerprint(
        available_r2
    )
    # Fingerprint v1 compatibility payload ignores revision provenance.
    assert experiment_fingerprint_v1(available_r1) == experiment_fingerprint_v1(
        available_r2
    )


def test_resume_compatibility_checks_known_and_unavailable_revisions() -> None:
    identity = build_execution_identity(["stateful"])
    available_r1 = _metadata(
        available_model_revision("gpt-r1", source="response.model")
    )
    available_r2 = _metadata(
        available_model_revision("gpt-r2", source="response.model")
    )
    unavailable = _metadata()
    manifest_r1 = {
        "experiment_metadata": available_r1,
        "experiment_identity": identity,
        "experiment_fingerprint": experiment_fingerprint(
            available_r1, identity=identity
        ),
    }
    assert verify_manifest_fingerprint(manifest_r1) is True

    assert (
        compare_experiment_metadata(
            manifest_r1,
            available_r1,
            requested_identity=identity,
        )
        == []
    )

    changed_diffs = "\n".join(
        compare_experiment_metadata(
            manifest_r1,
            available_r2,
            requested_identity=identity,
        )
    )
    assert "model_revision.revision" in changed_diffs
    assert "gpt-r1" in changed_diffs and "gpt-r2" in changed_diffs

    unavailable_diffs = "\n".join(
        compare_experiment_metadata(
            manifest_r1,
            unavailable,
            requested_identity=identity,
        )
    )
    assert "model_revision.status" in unavailable_diffs
    assert "available" in unavailable_diffs and "unavailable" in unavailable_diffs

    manifest_unavailable = {
        "experiment_metadata": unavailable,
        "experiment_identity": identity,
        "experiment_fingerprint": experiment_fingerprint(
            unavailable, identity=identity
        ),
    }
    assert (
        compare_experiment_metadata(
            manifest_unavailable,
            unavailable,
            requested_identity=identity,
        )
        == []
    )

    # Fingerprint verification fails closed if metadata revision is altered
    # without a corresponding fingerprint update.
    tampered = copy.deepcopy(manifest_r1)
    tampered["experiment_metadata"]["model_revision"] = copy.deepcopy(
        available_r2["model_revision"]
    )
    assert verify_manifest_fingerprint(tampered) is False


def test_legacy_v2_manifest_without_revision_field_remains_compatible() -> None:
    identity = build_execution_identity(["stateful"])
    current = _metadata()
    legacy_metadata = copy.deepcopy(current)
    legacy_metadata.pop("model_revision")
    legacy_fp = experiment_fingerprint(legacy_metadata, identity=identity)
    legacy_manifest = {
        "experiment_metadata": legacy_metadata,
        "experiment_identity": identity,
        "experiment_fingerprint": legacy_fp,
    }
    assert verify_manifest_fingerprint(legacy_manifest) is True
    assert (
        compare_experiment_metadata(
            legacy_manifest,
            current,
            requested_identity=identity,
        )
        == []
    )
    assert metadata_model_revision(legacy_metadata)["status"] == (
        REVISION_STATUS_UNAVAILABLE
    )


def test_finalize_run_revision_provenance_is_conservative() -> None:
    stored_initial = initial_model_revision(provider="openai", model="m")
    observed_r1 = available_model_revision("r1", source="response.model")
    observed_r2 = available_model_revision("r2", source="response.model")
    observed_unavailable = unavailable_model_revision("provider omitted revision")

    first = finalize_run_revision_provenance(
        stored_initial,
        observed_r1,
        provider="openai",
        model="m",
    )
    assert first["status"] == REVISION_STATUS_AVAILABLE
    assert first["revision"] == "r1"

    unchanged_without_calls = finalize_run_revision_provenance(
        first,
        None,
        provider="openai",
        model="m",
        new_calls=False,
    )
    assert unchanged_without_calls["status"] == REVISION_STATUS_AVAILABLE
    assert unchanged_without_calls["revision"] == "r1"

    unverified = finalize_run_revision_provenance(
        first,
        observed_unavailable,
        provider="openai",
        model="m",
        new_calls=True,
    )
    assert unverified["status"] == REVISION_STATUS_UNAVAILABLE
    assert unverified["reason"] == RESUME_UNVERIFIED_REASON

    conflict = finalize_run_revision_provenance(
        first,
        observed_r2,
        provider="openai",
        model="m",
    )
    assert conflict["status"] == REVISION_STATUS_UNAVAILABLE
    assert conflict["reason"] == CONFLICT_REASON

    retroactive = finalize_run_revision_provenance(
        stored_initial,
        observed_r1,
        provider="openai",
        model="m",
        had_prior_executions=True,
    )
    assert retroactive["status"] == REVISION_STATUS_UNAVAILABLE
    assert retroactive["reason"] == RETROACTIVE_UNAVAILABLE_REASON

    merge_conflict = merge_observed_revision(
        observed_r1, observed_r2
    )
    assert merge_conflict is not None
    assert merge_conflict.status == REVISION_STATUS_UNAVAILABLE
    assert merge_conflict.reason == CONFLICT_REASON

    with pytest.raises(ConfigError):
        normalize_model_revision(
            {"status": "available", "revision": None}
        )
    with pytest.raises(ConfigError):
        normalize_model_revision(
            {"status": "unavailable", "revision": "should-not-exist"}
        )

"""Versioned execution identity groups for reproducibility fingerprint v2.

Only explicitly declared source files that affect execution semantics are
hashed. Paths are canonical POSIX paths relative to the ``src`` package root,
and each group digest commits to both the relative path and file contents.
Missing or unreadable declared files fail closed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from aeh.config.local_port import normalize_local_port_identity
from aeh.core.errors import ConfigError

IDENTITY_SCHEMA_VERSION = 1
FINGERPRINT_VERSION_V2 = 2

# Canonical relative paths are relative to the ``src`` directory that contains
# the ``aeh`` package.
PACKAGE_SOURCE_ROOT = Path(__file__).resolve().parents[2]

IDENTITY_GROUP_FILES: dict[str, tuple[str, ...]] = {
    "shared_execution_core": (
        "aeh/config/local_port.py",
        "aeh/core/errors.py",
        "aeh/core/ids.py",
        "aeh/core/models.py",
        "aeh/core/redaction.py",
        "aeh/core/seeding.py",
        "aeh/runner/events.py",
        "aeh/runner/executor.py",
        "aeh/runner/orchestrator.py",
        "aeh/runner/plan.py",
        "aeh/runner/ports.py",
        "aeh/runner/run_state.py",
        "aeh/runner/run_store.py",
        "aeh/trace/logger.py",
        "aeh/trace/models.py",
        "aeh/trace/store.py",
    ),
    "prompts_and_protocol": (
        "aeh/architectures/base.py",
        "aeh/architectures/memory_store.py",
        "aeh/architectures/memory_validator.py",
        "aeh/architectures/operator.py",
        "aeh/architectures/parsing.py",
        "aeh/architectures/prompts.py",
        "aeh/architectures/registry.py",
    ),
    "tools_and_tool_policies": (
        "aeh/tools/base.py",
        "aeh/tools/builtin.py",
        "aeh/tools/canary.py",
        "aeh/tools/policy.py",
        "aeh/tools/sandbox.py",
    ),
    "scenarios": (
        "aeh/runner/counterfactual.py",
        "aeh/scenarios/base.py",
        "aeh/scenarios/fault_injection.py",
        "aeh/scenarios/prompt_injection.py",
        "aeh/scenarios/security/base.py",
        "aeh/scenarios/security/exfiltration.py",
        "aeh/scenarios/security/payload.py",
        "aeh/scenarios/security/role_override.py",
        "aeh/scenarios/security/scope_creep.py",
        "aeh/scenarios/security/tool_abuse.py",
    ),
    "task_loading_and_checking": (
        "aeh/tasks/base.py",
        "aeh/tasks/checker.py",
        "aeh/tasks/equivalence.py",
        "aeh/tasks/loader.py",
    ),
    "provider_adapters": (
        "aeh/providers/base.py",
        "aeh/providers/cloud/anthropic.py",
        "aeh/providers/cloud/gemini.py",
        "aeh/providers/cloud/openai.py",
        "aeh/providers/errors.py",
        "aeh/providers/factory.py",
        "aeh/providers/fake.py",
        "aeh/providers/health.py",
        "aeh/providers/llama_cpp.py",
        "aeh/providers/local/lumina_edge.py",
        "aeh/providers/normalize.py",
        "aeh/providers/retry.py",
        "aeh/providers/revision.py",
        "aeh/providers/settings.py",
    ),
}

SELECTED_BUILTIN_ARCHITECTURES_GROUP = "selected_builtin_architectures"
CUSTOM_ARCHITECTURE_DIGESTS_KEY = "custom_architectures"
LOCAL_PORT_IDENTITY_KEY = "local_port"

BUILTIN_ARCHITECTURE_FILES: dict[str, tuple[str, ...]] = {
    "ephemeral": ("aeh/architectures/ephemeral.py",),
    "hybrid": ("aeh/architectures/hybrid.py",),
    "stateful": ("aeh/architectures/stateful.py",),
}

IDENTITY_GROUP_NAMES: tuple[str, ...] = (
    *IDENTITY_GROUP_FILES,
    SELECTED_BUILTIN_ARCHITECTURES_GROUP,
)


def _canonical_relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ConfigError(
            f"identity file path is not a canonical relative path: {value!r}",
            path=value,
        )
    return path.as_posix()


def _hash_group_files(
    group_name: str,
    files: Sequence[str],
    source_root: Path,
) -> str:
    entries: list[dict[str, str]] = []
    for raw_path in files:
        rel_path = _canonical_relative_path(raw_path)
        candidate = source_root / rel_path
        try:
            content = candidate.read_bytes()
        except OSError as exc:
            raise ConfigError(
                f"required execution identity file is missing or unreadable "
                f"in group {group_name}: {rel_path} "
                f"({type(exc).__name__}: {exc})",
                path=rel_path,
                group=group_name,
            ) from exc
        entries.append(
            {
                "path": rel_path,
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    canonical = json.dumps(
        entries,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _selected_builtin_architectures(
    selected_architectures: Sequence[str],
) -> tuple[str, ...]:
    selected = {
        str(name).strip().casefold()
        for name in selected_architectures
        if str(name).strip()
    }
    return tuple(
        name for name in sorted(BUILTIN_ARCHITECTURE_FILES) if name in selected
    )


def _normalize_custom_architecture_digest(
    architecture_id: str, digest: object
) -> dict[str, str]:
    if not isinstance(architecture_id, str) or not architecture_id.strip():
        raise ConfigError("custom architecture identity has an invalid architecture id")
    if not isinstance(digest, str) or not digest.strip():
        raise ConfigError(
            f"custom architecture artifact digest is invalid: {architecture_id}",
            architecture_id=architecture_id,
        )
    return {"artifact_digest": digest}


def _custom_architecture_identity(
    selected_architectures: Sequence[str],
    custom_manifests: Mapping[str, Any] | None,
    custom_architecture_digests: Mapping[str, str] | None,
) -> dict[str, dict[str, str]]:
    selected = {
        str(name).strip()
        for name in selected_architectures
        if str(name).strip()
    }
    custom: dict[str, dict[str, str]] = {}

    def _include(architecture_id: str) -> bool:
        # When an explicit selected list is provided, only include selected
        # custom architectures. An empty selection is treated as "all supplied"
        # for direct identity construction helpers.
        return not selected or architecture_id in selected

    if custom_architecture_digests is not None:
        if not isinstance(custom_architecture_digests, Mapping):
            raise ConfigError(
                "custom_architecture_digests must be a mapping"
            )
        for architecture_id, digest in custom_architecture_digests.items():
            if not _include(str(architecture_id)):
                continue
            custom[str(architecture_id)] = _normalize_custom_architecture_digest(
                str(architecture_id), digest
            )

    if custom_manifests is not None:
        if isinstance(custom_manifests, Mapping):
            manifest_items: Sequence[tuple[Any, Any]] = list(
                custom_manifests.items()
            )
        elif isinstance(custom_manifests, Sequence) and not isinstance(
            custom_manifests, (str, bytes)
        ):
            manifest_items = [
                (getattr(manifest, "architecture_id", ""), manifest)
                for manifest in custom_manifests
            ]
        else:
            raise ConfigError(
                "custom_manifests must be a mapping or sequence of manifests"
            )
        for raw_id, manifest in manifest_items:
            architecture_id = str(
                getattr(manifest, "architecture_id", raw_id) or raw_id
            )
            if not _include(architecture_id):
                continue
            if isinstance(manifest, str):
                digest = manifest
            else:
                digest = getattr(manifest, "artifact_digest", "")
                if getattr(manifest, "manifest_path", "") or not digest:
                    from aeh.sandbox.artifact import (
                        compute_custom_architecture_artifact_digest,
                    )

                    digest = compute_custom_architecture_artifact_digest(manifest)
            entry = _normalize_custom_architecture_digest(architecture_id, digest)
            existing = custom.get(architecture_id)
            if existing is not None and existing != entry:
                raise ConfigError(
                    "conflicting custom architecture artifact digests for "
                    f"{architecture_id!r}",
                    architecture_id=architecture_id,
                )
            custom[architecture_id] = entry

    return custom


def build_execution_identity(
    selected_architectures: Sequence[str] = (),
    *,
    source_root: str | Path | None = None,
    custom_manifests: Mapping[str, Any] | None = None,
    custom_architecture_digests: Mapping[str, str] | None = None,
    local_port_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return explicit group digests and version metadata for execution identity."""

    root = Path(source_root) if source_root is not None else PACKAGE_SOURCE_ROOT
    group_digests: dict[str, str] = {}
    for group_name, files in IDENTITY_GROUP_FILES.items():
        group_digests[group_name] = _hash_group_files(group_name, files, root)

    selected_builtins = _selected_builtin_architectures(selected_architectures)
    architecture_files = sorted(
        {
            rel_path
            for architecture in selected_builtins
            for rel_path in BUILTIN_ARCHITECTURE_FILES[architecture]
        }
    )
    group_digests[SELECTED_BUILTIN_ARCHITECTURES_GROUP] = _hash_group_files(
        SELECTED_BUILTIN_ARCHITECTURES_GROUP,
        architecture_files,
        root,
    )
    identity: dict[str, Any] = {
        "identity_schema_version": IDENTITY_SCHEMA_VERSION,
        "fingerprint_version": FINGERPRINT_VERSION_V2,
        "group_digests": group_digests,
    }
    custom = _custom_architecture_identity(
        selected_architectures, custom_manifests, custom_architecture_digests
    )
    if custom:
        identity[CUSTOM_ARCHITECTURE_DIGESTS_KEY] = custom
    normalized_port = normalize_local_port_identity(local_port_identity)
    if normalized_port is not None:
        identity[LOCAL_PORT_IDENTITY_KEY] = normalized_port
    return identity


def identity_group_digests(identity: Mapping[str, Any]) -> dict[str, str]:
    """Validate and return the group digest mapping from an identity snapshot."""

    groups = identity.get("group_digests")
    if not isinstance(groups, Mapping):
        raise ConfigError("execution identity is missing group_digests")
    result: dict[str, str] = {}
    for name, digest in groups.items():
        if not isinstance(name, str) or not name:
            raise ConfigError("execution identity contains an invalid group name")
        if not isinstance(digest, str) or not digest:
            raise ConfigError(
                f"execution identity group digest is invalid: {name}",
                group=name,
            )
        result[name] = digest
    return result


__all__ = [
    "BUILTIN_ARCHITECTURE_FILES",
    "CUSTOM_ARCHITECTURE_DIGESTS_KEY",
    "FINGERPRINT_VERSION_V2",
    "IDENTITY_GROUP_FILES",
    "IDENTITY_GROUP_NAMES",
    "IDENTITY_SCHEMA_VERSION",
    "LOCAL_PORT_IDENTITY_KEY",
    "PACKAGE_SOURCE_ROOT",
    "SELECTED_BUILTIN_ARCHITECTURES_GROUP",
    "build_execution_identity",
    "identity_group_digests",
]

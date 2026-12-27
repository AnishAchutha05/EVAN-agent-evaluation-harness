"""Deterministic artifact identity for custom architecture manifests.

The artifact digest commits to canonical manifest semantics (including
capabilities and resource limits), the declared entrypoint, and every relevant
file under the manifest's bounded artifact directory. Absolute paths are never
part of the digest, so identical artifacts relocated to another directory keep
the same identity. Unsafe symlinks, directory escapes, and missing/unreadable
required files fail closed.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from aeh.core.errors import ConfigError

ARTIFACT_IDENTITY_SCHEMA_VERSION = 1
IGNORED_ARTIFACT_DIRECTORIES = frozenset({"__pycache__"})
IGNORED_ARTIFACT_SUFFIXES = frozenset({".pyc", ".pyo"})


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _validate_relative_artifact_path(value: str, *, field: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ConfigError(
            f"custom architecture {field} must stay within its artifact directory: "
            f"{value!r}",
            path=value,
        )
    return path


def _safe_artifact_root(manifest: Any) -> Path:
    manifest_path = getattr(manifest, "manifest_path", "")
    if not manifest_path:
        raise ConfigError(
            "custom architecture manifest path is missing; cannot compute "
            "artifact identity"
        )
    path = Path(manifest_path)
    if path.is_symlink():
        raise ConfigError(
            "unsafe symlink: custom architecture manifest must not be a symlink",
            path=str(path),
        )
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ConfigError(
            f"required custom architecture manifest is missing or unreadable: {path} "
            f"({type(exc).__name__}: {exc})",
            path=str(path),
        ) from exc
    if not resolved.is_file():
        raise ConfigError(
            f"required custom architecture manifest is not a regular file: {resolved}",
            path=str(resolved),
        )
    try:
        resolved.read_bytes()
    except OSError as exc:
        raise ConfigError(
            f"required custom architecture manifest is missing or unreadable: "
            f"{resolved} ({type(exc).__name__}: {exc})",
            path=str(resolved),
        ) from exc
    return resolved


def _collect_artifact_files(
    root: Path,
    manifest_path: Path,
) -> list[dict[str, str]]:
    root_resolved = root.resolve(strict=True)
    manifest_resolved = manifest_path.resolve(strict=True)
    entries: list[dict[str, str]] = []

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        dirnames.sort()
        filenames.sort()

        for dirname in dirnames:
            directory = current / dirname
            if directory.is_symlink():
                raise ConfigError(
                    "unsafe symlink in custom architecture artifact directory: "
                    f"{directory}",
                    path=str(directory),
                )
        dirnames[:] = [
            name for name in dirnames if name not in IGNORED_ARTIFACT_DIRECTORIES
        ]

        for filename in filenames:
            file_path = current / filename
            if file_path.is_symlink():
                raise ConfigError(
                    "unsafe symlink in custom architecture artifact directory: "
                    f"{file_path}",
                    path=str(file_path),
                )
            try:
                relative = file_path.relative_to(root)
            except ValueError as exc:
                raise ConfigError(
                    f"custom architecture artifact escapes its directory: {file_path}",
                    path=str(file_path),
                ) from exc
            resolved = file_path.resolve(strict=False)
            try:
                resolved.relative_to(root_resolved)
            except ValueError as exc:
                raise ConfigError(
                    f"custom architecture artifact escapes its directory: {file_path}",
                    path=str(file_path),
                ) from exc
            if resolved == manifest_resolved:
                continue
            if file_path.suffix.lower() in IGNORED_ARTIFACT_SUFFIXES:
                continue
            if not resolved.is_file():
                raise ConfigError(
                    "required custom architecture artifact file is missing or "
                    f"unreadable: {relative.as_posix()}",
                    path=relative.as_posix(),
                )
            try:
                content = resolved.read_bytes()
            except OSError as exc:
                raise ConfigError(
                    "required custom architecture artifact file is missing or "
                    f"unreadable: {relative.as_posix()} "
                    f"({type(exc).__name__}: {exc})",
                    path=relative.as_posix(),
                ) from exc
            entries.append(
                {
                    "path": relative.as_posix(),
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )

    entries.sort(key=lambda entry: entry["path"])
    return entries


def compute_custom_architecture_artifact_digest(manifest: Any) -> str:
    """Compute the deterministic SHA-256 artifact digest for one custom manifest."""

    manifest_path = _safe_artifact_root(manifest)
    root = manifest_path.parent
    entrypoint = str(getattr(manifest, "entrypoint", "") or "").strip()
    if ":" not in entrypoint:
        raise ConfigError(
            "custom architecture entrypoint must be 'relative_file.py:ClassName'",
            path=str(manifest_path),
        )
    file_part, class_part = entrypoint.rsplit(":", 1)
    if not file_part.strip() or not class_part.strip():
        raise ConfigError(
            "custom architecture entrypoint must be 'relative_file.py:ClassName'",
            path=str(manifest_path),
        )
    entrypoint_rel = _validate_relative_artifact_path(
        file_part.strip(), field="entrypoint"
    )
    entrypoint_path = root / entrypoint_rel
    try:
        entrypoint_resolved = entrypoint_path.resolve(strict=True)
    except OSError as exc:
        raise ConfigError(
            "required custom architecture entrypoint file is missing or "
            f"unreadable: {entrypoint_rel.as_posix()}",
            path=entrypoint_rel.as_posix(),
        ) from exc
    try:
        entrypoint_resolved.relative_to(root.resolve(strict=True))
    except ValueError as exc:
        raise ConfigError(
            "custom architecture entrypoint escapes its artifact directory: "
            f"{entrypoint_rel.as_posix()}",
            path=entrypoint_rel.as_posix(),
        ) from exc
    if not entrypoint_resolved.is_file():
        raise ConfigError(
            "required custom architecture entrypoint file is missing or "
            f"unreadable: {entrypoint_rel.as_posix()}",
            path=entrypoint_rel.as_posix(),
        )

    entries = _collect_artifact_files(root, manifest_path)
    if not any(entry["path"] == entrypoint_rel.as_posix() for entry in entries):
        raise ConfigError(
            "required custom architecture entrypoint file is missing from the "
            f"artifact identity: {entrypoint_rel.as_posix()}",
            path=entrypoint_rel.as_posix(),
        )

    capabilities = getattr(manifest, "capabilities", {}) or {}
    resources = (
        capabilities.get("resources")
        if isinstance(capabilities, Mapping)
        and isinstance(capabilities.get("resources"), Mapping)
        else {}
    )
    semantics = {
        "architecture_id": str(getattr(manifest, "architecture_id", "")),
        "name": str(getattr(manifest, "name", "")),
        "version": str(getattr(manifest, "version", "")),
        "description": str(getattr(manifest, "description", "")),
        "entrypoint": entrypoint,
        "api_version": str(getattr(manifest, "api_version", "")),
        "capabilities": dict(capabilities)
        if isinstance(capabilities, Mapping)
        else capabilities,
        "python": dict(getattr(manifest, "python", {}) or {}),
        "resources": dict(resources),
    }
    payload = {
        "artifact_identity_schema_version": ARTIFACT_IDENTITY_SCHEMA_VERSION,
        "manifest": semantics,
        "entrypoint": entrypoint,
        "capabilities": semantics["capabilities"],
        "resources": semantics["resources"],
        "files": entries,
    }
    canonical = _canonical_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_custom_architecture_artifact(
    manifest: Any,
    *,
    expected_digest: str | None = None,
) -> str:
    """Recompute the artifact digest from disk and compare to resolution time."""

    manifest_path = getattr(manifest, "manifest_path", "")
    if not manifest_path:
        raise ConfigError(
            "custom architecture manifest path is missing; cannot verify "
            "artifact identity before launch"
        )
    expected = expected_digest or getattr(manifest, "artifact_digest", "")
    if not expected:
        expected = compute_custom_architecture_artifact_digest(manifest)
    # Import lazily to avoid a module cycle with aeh.sandbox.manifest.
    from aeh.sandbox.manifest import load_manifest

    current_manifest = load_manifest(manifest_path)
    current = current_manifest.artifact_digest
    if current != expected:
        raise ConfigError(
            "custom architecture artifact digest changed between resolution and "
            f"worker launch for {getattr(manifest, 'architecture_id', '')!r}: "
            f"expected={expected}, current={current}",
            architecture_id=str(getattr(manifest, "architecture_id", "")),
            path=str(manifest_path),
        )
    return current


def custom_architecture_provenance(manifest: Any) -> dict[str, Any]:
    """Return path-only provenance for a custom architecture (not identity)."""

    manifest_path = _safe_artifact_root(manifest)
    return {
        "manifest_path": str(manifest_path),
        "artifact_root": str(manifest_path.parent),
        "entrypoint": str(getattr(manifest, "entrypoint", "")),
    }


__all__ = [
    "ARTIFACT_IDENTITY_SCHEMA_VERSION",
    "IGNORED_ARTIFACT_DIRECTORIES",
    "IGNORED_ARTIFACT_SUFFIXES",
    "compute_custom_architecture_artifact_digest",
    "custom_architecture_provenance",
    "verify_custom_architecture_artifact",
]

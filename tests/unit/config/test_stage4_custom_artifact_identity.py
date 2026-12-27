from __future__ import annotations

import json
from pathlib import Path

import pytest

from aeh.config.identity import (
    CUSTOM_ARCHITECTURE_DIGESTS_KEY,
    IDENTITY_GROUP_NAMES,
    build_execution_identity,
)
from aeh.config.metadata import (
    compare_experiment_metadata,
    experiment_fingerprint,
    experiment_fingerprint_v1,
)
from aeh.core.errors import ConfigError
from aeh.sandbox.artifact import (
    compute_custom_architecture_artifact_digest,
    custom_architecture_provenance,
    verify_custom_architecture_artifact,
)
from aeh.sandbox.manifest import load_manifest


def _write_custom_architecture(
    root: Path,
    architecture_id: str = "custom_arch",
    *,
    version: str = "0.1.0",
    description: str = "custom architecture",
    entrypoint: str = "my_arch.py:CustomAgent",
    timeout_seconds: int = 10,
    memory_mb: int = 256,
    network_enabled: bool = False,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "my_arch.py").write_text("VALUE = 'entry'\n", encoding="utf-8")
    (root / "helper.py").write_text("HELPER = 'v1'\n", encoding="utf-8")
    nested = root / "pkg"
    nested.mkdir(exist_ok=True)
    (nested / "__init__.py").write_text("", encoding="utf-8")
    (nested / "module.py").write_text("MODULE = 1\n", encoding="utf-8")
    manifest = root / "aeh.architecture.yaml"
    manifest.write_text(
        "\n".join(
            [
                f"architecture_id: {architecture_id}",
                f"name: {architecture_id}",
                f"version: {version}",
                f"description: {description}",
                'api_version: "1"',
                f"entrypoint: {entrypoint}",
                "capabilities:",
                "  resources:",
                f"    timeout_seconds: {timeout_seconds}",
                f"    memory_mb: {memory_mb}",
                "    max_processes: 4",
                "  network:",
                f"    enabled: {'true' if network_enabled else 'false'}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return manifest


def _metadata(architectures: list[str]) -> dict[str, object]:
    return {
        "evaluation_mode": "quick",
        "selected_task_ids": ["t1"],
        "selected_architectures": architectures,
        "selected_run_kinds": ["clean"],
        "repetitions": 1,
        "seed": 7,
        "task_file_sha256": "abc",
        "execution_settings": {
            "max_tokens": 32,
            "temperature": 0.0,
            "provider": None,
            "model": None,
            "base_url": None,
        },
    }


def test_artifact_digest_is_deterministic_and_recorded_in_identity(
    tmp_path: Path,
) -> None:
    manifest_path = _write_custom_architecture(tmp_path / "artifact")
    first = load_manifest(manifest_path)
    second = load_manifest(manifest_path)
    assert first.artifact_digest == second.artifact_digest
    assert len(first.artifact_digest) == 64
    int(first.artifact_digest, 16)
    assert compute_custom_architecture_artifact_digest(first) == first.artifact_digest

    identity = build_execution_identity(
        ["stateful", "custom_arch"],
        custom_manifests={"custom_arch": first},
    )
    # Built-in identity groups remain intact alongside custom identity.
    assert set(identity["group_digests"]) == set(IDENTITY_GROUP_NAMES)
    assert len(identity["group_digests"]) == 7
    assert identity[CUSTOM_ARCHITECTURE_DIGESTS_KEY] == {
        "custom_arch": {"artifact_digest": first.artifact_digest}
    }

    metadata = _metadata(["stateful", "custom_arch"])
    fp = experiment_fingerprint(metadata, identity=identity)
    assert fp == experiment_fingerprint(metadata, identity=identity)
    assert fp != experiment_fingerprint(_metadata(["stateful"]))

    manifest = {
        "experiment_metadata": metadata,
        "experiment_identity": identity,
        "experiment_fingerprint": fp,
    }
    assert (
        compare_experiment_metadata(
            manifest,
            metadata,
            requested_fingerprint=fp,
            requested_identity=identity,
        )
        == []
    )

    # Existing fingerprint v1 behaviour is preserved.
    assert (
        experiment_fingerprint_v1(metadata)
        == experiment_fingerprint_v1(metadata)
    )


def test_manifest_capabilities_and_resource_limit_changes_alter_identity(
    tmp_path: Path,
) -> None:
    base_path = _write_custom_architecture(tmp_path / "base")
    base = load_manifest(base_path)

    variants = [
        {"version": "0.2.0"},
        {"description": "changed description"},
        {"timeout_seconds": 20},
        {"memory_mb": 512},
        {"network_enabled": True},
    ]
    for index, variant in enumerate(variants):
        variant_path = _write_custom_architecture(
            tmp_path / f"variant-{index}", **variant
        )
        changed = load_manifest(variant_path)
        assert changed.artifact_digest != base.artifact_digest, variant

        changed_identity = build_execution_identity(
            ["stateful", "custom_arch"],
            custom_manifests={"custom_arch": changed},
        )
        base_identity = build_execution_identity(
            ["stateful", "custom_arch"],
            custom_manifests={"custom_arch": base},
        )
        assert (
            experiment_fingerprint(
                _metadata(["stateful", "custom_arch"]),
                identity=changed_identity,
            )
            != experiment_fingerprint(
                _metadata(["stateful", "custom_arch"]),
                identity=base_identity,
            )
        )


def test_entrypoint_and_sibling_module_changes_alter_identity(tmp_path: Path) -> None:
    manifest_path = _write_custom_architecture(tmp_path / "artifact")
    base = load_manifest(manifest_path)

    entrypoint = manifest_path.parent / "my_arch.py"
    entrypoint.write_text("VALUE = 'changed entrypoint'\n", encoding="utf-8")
    changed_entrypoint = load_manifest(manifest_path)
    assert changed_entrypoint.artifact_digest != base.artifact_digest

    sibling = manifest_path.parent / "helper.py"
    sibling.write_bytes(sibling.read_bytes() + b"# changed sibling\n")
    changed_sibling = load_manifest(manifest_path)
    assert changed_sibling.artifact_digest != changed_entrypoint.artifact_digest

    nested = manifest_path.parent / "pkg" / "module.py"
    nested.write_text("MODULE = 2\n", encoding="utf-8")
    changed_nested = load_manifest(manifest_path)
    assert changed_nested.artifact_digest != changed_sibling.artifact_digest

    # Manifest entrypoint semantics are also part of identity.
    alternate = _write_custom_architecture(
        tmp_path / "alt", entrypoint="other.py:CustomAgent"
    )
    (alternate.parent / "other.py").write_text("VALUE = 'other'\n", encoding="utf-8")
    alt_manifest = load_manifest(alternate)
    assert alt_manifest.artifact_digest != base.artifact_digest


def test_identical_artifact_relocated_retains_identity_and_paths_are_provenance(
    tmp_path: Path,
) -> None:
    first_path = _write_custom_architecture(tmp_path / "location_one" / "artifact")
    second_path = _write_custom_architecture(tmp_path / "location_two" / "artifact")
    first = load_manifest(first_path)
    second = load_manifest(second_path)

    assert first.artifact_digest == second.artifact_digest
    first_identity = build_execution_identity(
        ["stateful", "custom_arch"],
        custom_manifests={"custom_arch": first},
    )
    second_identity = build_execution_identity(
        ["stateful", "custom_arch"],
        custom_manifests={"custom_arch": second},
    )
    assert first_identity == second_identity

    metadata = _metadata(["stateful", "custom_arch"])
    assert experiment_fingerprint(
        metadata, identity=first_identity
    ) == experiment_fingerprint(metadata, identity=second_identity)

    # Absolute paths are recorded as provenance, never in identity/fingerprint.
    serialized_identity = json.dumps(first_identity, sort_keys=True)
    assert str(tmp_path) not in serialized_identity
    provenance_first = custom_architecture_provenance(first)
    provenance_second = custom_architecture_provenance(second)
    assert provenance_first["artifact_root"] != provenance_second["artifact_root"]
    assert str(tmp_path / "location_one") in provenance_first["manifest_path"]
    assert str(tmp_path / "location_two") in provenance_second["manifest_path"]


def test_unsafe_symlinks_and_directory_escapes_fail_closed(tmp_path: Path) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("OUTSIDE = True\n", encoding="utf-8")

    # Symlinked artifact file escaping the bounded artifact directory.
    linked_file_dir = tmp_path / "linked_file"
    manifest_path = _write_custom_architecture(linked_file_dir)
    (manifest_path.parent / "escaped.py").symlink_to(outside)
    with pytest.raises(ConfigError) as exc_info:
        load_manifest(manifest_path)
    assert "symlink" in str(exc_info.value)

    # Symlinked directory escaping the bounded artifact directory.
    linked_dir_root = tmp_path / "linked_dir"
    manifest_path = _write_custom_architecture(linked_dir_root)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (linked_dir_root / "escaped_dir").symlink_to(outside_dir)
    with pytest.raises(ConfigError) as exc_info:
        load_manifest(manifest_path)
    assert "symlink" in str(exc_info.value)

    # Entrypoint path traversal outside the artifact directory.
    traversal_root = tmp_path / "traversal"
    manifest_path = _write_custom_architecture(
        traversal_root, entrypoint="../outside.py:CustomAgent"
    )
    with pytest.raises(ConfigError):
        load_manifest(manifest_path)

    # Entrypoint symlink pointing outside the artifact directory.
    symlink_entry_root = tmp_path / "symlink_entry"
    manifest_path = _write_custom_architecture(symlink_entry_root)
    entrypoint = manifest_path.parent / "my_arch.py"
    entrypoint.unlink()
    entrypoint.symlink_to(outside)
    with pytest.raises(ConfigError):
        load_manifest(manifest_path)


def test_missing_and_unreadable_files_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_path = _write_custom_architecture(tmp_path / "missing_entry")
    entrypoint = manifest_path.parent / "my_arch.py"
    entrypoint.unlink()
    with pytest.raises(ConfigError):
        load_manifest(manifest_path)

    missing_manifest = tmp_path / "does_not_exist" / "aeh.architecture.yaml"
    with pytest.raises(ConfigError):
        load_manifest(missing_manifest)

    # Missing required entrypoint after resolution is rejected by verification.
    manifest_path = _write_custom_architecture(tmp_path / "after_resolution")
    manifest = load_manifest(manifest_path)
    (manifest_path.parent / "my_arch.py").unlink()
    with pytest.raises(ConfigError):
        verify_custom_architecture_artifact(manifest)
    with pytest.raises(ConfigError):
        build_execution_identity(
            ["custom_arch"], custom_manifests={"custom_arch": manifest}
        )

    # Unreadable artifact file fails closed during digest computation.
    unreadable_path = _write_custom_architecture(tmp_path / "unreadable")
    unreadable_manifest = load_manifest(unreadable_path)
    target = unreadable_path.parent / "helper.py"
    original_read_bytes = Path.read_bytes

    def _fail_for_target(self: Path) -> bytes:
        if self.resolve() == target.resolve():
            raise PermissionError("simulated unreadable artifact file")
        return original_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _fail_for_target)
    with pytest.raises(ConfigError) as exc_info:
        compute_custom_architecture_artifact_digest(unreadable_manifest)
    assert "missing or unreadable" in str(exc_info.value)


def test_changed_custom_artifact_blocks_resume_with_identity_difference(
    tmp_path: Path,
) -> None:
    manifest_path = _write_custom_architecture(tmp_path / "artifact")
    first = load_manifest(manifest_path)
    metadata = _metadata(["stateful", "custom_arch"])
    first_identity = build_execution_identity(
        ["stateful", "custom_arch"],
        custom_manifests={"custom_arch": first},
    )
    first_fp = experiment_fingerprint(metadata, identity=first_identity)
    stored_manifest = {
        "experiment_metadata": metadata,
        "experiment_identity": first_identity,
        "experiment_fingerprint": first_fp,
    }

    sibling = manifest_path.parent / "helper.py"
    sibling.write_text("HELPER = 'v2'\n", encoding="utf-8")
    changed = load_manifest(manifest_path)
    changed_identity = build_execution_identity(
        ["stateful", "custom_arch"],
        custom_manifests={"custom_arch": changed},
    )
    changed_fp = experiment_fingerprint(metadata, identity=changed_identity)
    differences = "\n".join(
        compare_experiment_metadata(
            stored_manifest,
            metadata,
            requested_fingerprint=changed_fp,
            requested_identity=changed_identity,
        )
    )
    assert "identity.custom_architectures.custom_arch.artifact_digest" in differences
    assert "manifest=" in differences
    assert "requested=" in differences

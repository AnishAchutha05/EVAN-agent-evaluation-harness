import shutil
from pathlib import Path

import pytest

from aeh.config.identity import (
    BUILTIN_ARCHITECTURE_FILES,
    IDENTITY_GROUP_FILES,
    IDENTITY_GROUP_NAMES,
    IDENTITY_SCHEMA_VERSION,
    PACKAGE_SOURCE_ROOT,
    build_execution_identity,
)
from aeh.config.metadata import (
    compare_experiment_metadata,
    experiment_fingerprint,
    experiment_fingerprint_v1,
    manifest_fingerprint_version,
    verify_manifest_fingerprint,
)
from aeh.core.errors import ConfigError

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_ROOT = REPO_ROOT / "src"

BASE_METADATA = {
    "evaluation_mode": "quick",
    "selected_task_ids": ["t1"],
    "selected_architectures": ["stateful"],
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


def _declared_files() -> list[str]:
    files: list[str] = []
    for group_files in IDENTITY_GROUP_FILES.values():
        files.extend(group_files)
    for architecture_files in BUILTIN_ARCHITECTURE_FILES.values():
        files.extend(architecture_files)
    return sorted(set(files))


def _copy_source_tree(tmp_path: Path) -> Path:
    root = tmp_path / "src"
    for rel_path in _declared_files():
        destination = root / rel_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SRC_ROOT / rel_path, destination)
    return root


def test_identity_is_deterministic_and_contains_explicit_groups() -> None:
    first = build_execution_identity(["stateful"])
    second = build_execution_identity(["stateful"])

    assert first == second
    assert first["identity_schema_version"] == IDENTITY_SCHEMA_VERSION == 1
    assert first["fingerprint_version"] == 2
    groups = first["group_digests"]
    assert set(groups) == set(IDENTITY_GROUP_NAMES)
    assert len(groups) == 7
    for digest in groups.values():
        assert len(digest) == 64
        int(digest, 16)

    fp_first = experiment_fingerprint(BASE_METADATA, identity=first)
    fp_second = experiment_fingerprint(BASE_METADATA, identity=second)
    assert fp_first == fp_second
    assert len(fp_first) == 64

    # Auto-built identity matches the explicit identity for the same selection.
    assert experiment_fingerprint(BASE_METADATA) == fp_first

    # Changing the selected built-in architecture changes only its group plus
    # the fingerprint (compatibility also changes selected_architectures).
    other = build_execution_identity(["ephemeral"])
    for group_name in groups:
        if group_name == "selected_builtin_architectures":
            assert other["group_digests"][group_name] != groups[group_name]
        else:
            assert other["group_digests"][group_name] == groups[group_name]


def test_relevant_file_changes_change_group_and_fingerprint(tmp_path: Path) -> None:
    root = _copy_source_tree(tmp_path)
    base = build_execution_identity(["stateful"], source_root=root)
    base_fp = experiment_fingerprint(BASE_METADATA, identity=base)

    cases = [
        ("aeh/runner/executor.py", "shared_execution_core"),
        ("aeh/architectures/prompts.py", "prompts_and_protocol"),
        ("aeh/tools/policy.py", "tools_and_tool_policies"),
        ("aeh/scenarios/fault_injection.py", "scenarios"),
        ("aeh/tasks/checker.py", "task_loading_and_checking"),
        ("aeh/providers/cloud/openai.py", "provider_adapters"),
        ("aeh/architectures/stateful.py", "selected_builtin_architectures"),
    ]
    for rel_path, group_name in cases:
        target = root / rel_path
        original = target.read_bytes()
        try:
            target.write_bytes(original + b"\n# relevant change\n")
            changed = build_execution_identity(["stateful"], source_root=root)
            for name, digest in base["group_digests"].items():
                if name == group_name:
                    assert changed["group_digests"][name] != digest, rel_path
                else:
                    assert changed["group_digests"][name] == digest, rel_path
            assert experiment_fingerprint(BASE_METADATA, identity=changed) != base_fp
        finally:
            target.write_bytes(original)


def test_unrelated_and_unselected_builtin_changes_are_ignored(tmp_path: Path) -> None:
    root = _copy_source_tree(tmp_path)
    base = build_execution_identity(["stateful"], source_root=root)
    base_fp = experiment_fingerprint(BASE_METADATA, identity=base)

    # Unselected built-in implementation is not part of stateful's identity.
    target = root / "aeh/architectures/ephemeral.py"
    target.write_bytes(target.read_bytes() + b"\n# unrelated architecture change\n")

    # Files outside the declared relevant source groups are never hashed.
    (root / "README.md").write_text("unrelated documentation\n", encoding="utf-8")
    reporting = root / "aeh/reporting/run_report.py"
    reporting.parent.mkdir(parents=True, exist_ok=True)
    reporting.write_text("# unrelated reporting change\n", encoding="utf-8")
    extra_test = root / "tests/test_something.py"
    extra_test.parent.mkdir(parents=True, exist_ok=True)
    extra_test.write_text("# unrelated test\n", encoding="utf-8")

    changed = build_execution_identity(["stateful"], source_root=root)
    assert changed == base
    assert experiment_fingerprint(BASE_METADATA, identity=changed) == base_fp


def test_missing_or_unreadable_identity_files_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy_source_tree(tmp_path)
    missing = root / "aeh/tools/policy.py"
    missing.unlink()

    with pytest.raises(ConfigError) as exc_info:
        build_execution_identity(["stateful"], source_root=root)
    message = str(exc_info.value)
    assert "aeh/tools/policy.py" in message
    assert "tools_and_tool_policies" in message
    assert "missing or unreadable" in message

    # Unreadable path (a directory where a required file must be) also fails.
    unreadable_root = _copy_source_tree(tmp_path / "unreadable")
    target = unreadable_root / "aeh/tasks/checker.py"
    target.unlink()
    target.mkdir()
    with pytest.raises(ConfigError) as exc_info:
        build_execution_identity(["stateful"], source_root=unreadable_root)
    assert "aeh/tasks/checker.py" in str(exc_info.value)

    # Default fingerprint construction fails closed too when source files are gone.
    monkeypatch.setattr(
        "aeh.config.identity.PACKAGE_SOURCE_ROOT", tmp_path / "missing-src"
    )
    with pytest.raises(ConfigError):
        experiment_fingerprint(BASE_METADATA)
    assert PACKAGE_SOURCE_ROOT.name == "src"


def test_fingerprint_v1_algorithm_is_preserved_and_v1_manifests_verify() -> None:
    metadata = dict(BASE_METADATA)
    v1_fp = experiment_fingerprint_v1(metadata)
    # Golden value computed by the original fingerprint v1 implementation.
    assert (
        v1_fp
        == "0bb0136d0fb248101d4d48e8c17e14fd94e183eaf39b75f9df2704a8ca4015bc"
    )
    v1_manifest = {
        "experiment_metadata": metadata,
        "experiment_fingerprint": v1_fp,
    }
    assert manifest_fingerprint_version(v1_manifest) == 1
    assert verify_manifest_fingerprint(v1_manifest) is True

    tampered = dict(v1_manifest, experiment_fingerprint="0" * 64)
    assert verify_manifest_fingerprint(tampered) is False


def test_compare_accepts_v2_rejects_v1_and_reports_identity_group_changes(
    tmp_path: Path,
) -> None:
    base_root = _copy_source_tree(tmp_path / "base")
    changed_root = _copy_source_tree(tmp_path / "changed")
    base_identity = build_execution_identity(["stateful"], source_root=base_root)
    base_fp = experiment_fingerprint(BASE_METADATA, identity=base_identity)
    manifest = {
        "experiment_metadata": BASE_METADATA,
        "experiment_identity": base_identity,
        "experiment_fingerprint": base_fp,
    }
    assert manifest_fingerprint_version(manifest) == 2
    assert verify_manifest_fingerprint(manifest) is True
    assert (
        compare_experiment_metadata(
            manifest,
            BASE_METADATA,
            requested_fingerprint=base_fp,
            requested_identity=base_identity,
        )
        == []
    )

    v1_manifest = {
        "experiment_metadata": BASE_METADATA,
        "experiment_fingerprint": experiment_fingerprint_v1(BASE_METADATA),
    }
    v1_diffs = "\n".join(compare_experiment_metadata(v1_manifest, BASE_METADATA))
    assert "fingerprint v1" in v1_diffs
    assert "fail-closed" in v1_diffs

    target = changed_root / "aeh/runner/executor.py"
    target.write_bytes(target.read_bytes() + b"\n# changed core\n")
    changed_identity = build_execution_identity(
        ["stateful"], source_root=changed_root
    )
    changed_fp = experiment_fingerprint(BASE_METADATA, identity=changed_identity)
    diffs = compare_experiment_metadata(
        manifest,
        BASE_METADATA,
        requested_fingerprint=changed_fp,
        requested_identity=changed_identity,
    )
    joined = "\n".join(diffs)
    assert "identity.group_digests.shared_execution_core" in joined
    assert "manifest=" in joined
    assert "requested=" in joined

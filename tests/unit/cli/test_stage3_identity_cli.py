import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.config.identity import (
    BUILTIN_ARCHITECTURE_FILES,
    IDENTITY_GROUP_FILES,
    IDENTITY_GROUP_NAMES,
    build_execution_identity,
)
from aeh.config.metadata import (
    experiment_fingerprint,
    experiment_fingerprint_v1,
)

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"
REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_ROOT = REPO_ROOT / "src"


def _flatten(text: str) -> str:
    return " ".join(text.replace("│", " ").replace("┃", " ").split())


def _write_config(tmp_path: Path, results_root: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "\n".join(
            [
                "seed: 0",
                "runs: 1",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 64",
                "temperature: 0.0",
                f"results_root: {results_root}",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run(config: Path, run_id: str, *args: str):
    return runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            DUMMY_PORT,
            "--run-id",
            run_id,
            *args,
        ],
    )


def _copy_identity_source_tree(destination: Path) -> Path:
    files: list[str] = []
    for group_files in IDENTITY_GROUP_FILES.values():
        files.extend(group_files)
    for architecture_files in BUILTIN_ARCHITECTURE_FILES.values():
        files.extend(architecture_files)
    for rel_path in sorted(set(files)):
        target = destination / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SRC_ROOT / rel_path, target)
    return destination


def test_new_manifest_stores_identity_and_v1_is_reportable_but_not_resumable(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)
    args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")
    run_id = "identity-manifest"
    run_dir = results_root / run_id

    first = _run(config, run_id, *args)
    assert first.exit_code == 0, first.stdout
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    metadata = manifest["experiment_metadata"]
    identity = manifest["experiment_identity"]
    assert identity["identity_schema_version"] == 1
    assert identity["fingerprint_version"] == 2
    assert set(identity["group_digests"]) == set(IDENTITY_GROUP_NAMES)
    assert identity["local_port"]["target"] == "tests.support.dummy_port:DummyPort"
    assert identity == build_execution_identity(
        metadata["selected_architectures"],
        local_port_identity=identity["local_port"],
    )
    assert manifest["experiment_fingerprint"] == experiment_fingerprint(
        metadata, identity=identity
    )

    # Simulate a fingerprint v1 manifest with resolved metadata.
    v1_manifest = dict(manifest)
    v1_manifest.pop("experiment_identity", None)
    v1_fingerprint = experiment_fingerprint_v1(metadata)
    v1_manifest["experiment_fingerprint"] = v1_fingerprint
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(json.dumps(v1_manifest), encoding="utf-8")
    before_manifest = manifest_path.read_bytes()
    traces_before = sorted((run_dir / "traces").rglob("run*.json"))
    assert len(traces_before) == 1

    # v1 manifests remain readable and reportable.
    report = runner.invoke(
        app, ["report", run_id, "--results-root", str(results_root)]
    )
    assert report.exit_code == 0, report.stdout
    payload = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert payload["experiment_fingerprint"] == v1_fingerprint

    # v1 resume is rejected fail-closed without modifying artifacts.
    resume = _run(config, run_id, *args)
    assert resume.exit_code == 1
    output = resume.stdout + (resume.stderr or "")
    assert "Refusing to resume" in output
    assert "fingerprint v1" in output
    assert "fail-closed" in output
    assert manifest_path.read_bytes() == before_manifest
    assert sorted((run_dir / "traces").rglob("run*.json")) == traces_before


def test_missing_identity_file_fails_closed_before_manifest_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)
    monkeypatch.setattr(
        "aeh.config.identity.PACKAGE_SOURCE_ROOT", tmp_path / "missing-src"
    )

    result = _run(
        config,
        "missing-identity",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert result.exit_code == 1
    output = _flatten(result.stdout + (result.stderr or ""))
    assert "Execution identity error" in output
    assert "missing or unreadable" in output
    assert not (results_root / "missing-identity" / "manifest.json").exists()


def test_relevant_source_change_blocks_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root = _copy_identity_source_tree(tmp_path / "src")
    monkeypatch.setattr("aeh.config.identity.PACKAGE_SOURCE_ROOT", source_root)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)
    args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")
    run_id = "identity-change"

    first = _run(config, run_id, *args)
    assert first.exit_code == 0, first.stdout
    run_dir = results_root / run_id
    manifest_path = run_dir / "manifest.json"
    before_manifest = manifest_path.read_bytes()
    traces_before = sorted((run_dir / "traces").rglob("run*.json"))

    executor = source_root / "aeh/runner/executor.py"
    executor.write_bytes(executor.read_bytes() + b"\n# relevant code change\n")

    second = _run(config, run_id, *args)
    assert second.exit_code == 1
    output = second.stdout + (second.stderr or "")
    assert "Refusing to resume" in output
    assert "identity.group_digests.shared_execution_core" in output
    assert manifest_path.read_bytes() == before_manifest
    assert sorted((run_dir / "traces").rglob("run*.json")) == traces_before

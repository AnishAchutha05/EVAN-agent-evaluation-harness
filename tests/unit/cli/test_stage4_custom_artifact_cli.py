from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.config.metadata import experiment_fingerprint
from aeh.sandbox.manifest import load_manifest

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"


def _flatten(text: str) -> str:
    return " ".join(text.replace("│", " ").replace("┃", " ").split())


def _write_custom_architecture(root: Path, architecture_id: str = "custom_arch") -> Path:
    root.mkdir(parents=True)
    (root / "my_arch.py").write_text("VALUE = 'entry'\n", encoding="utf-8")
    (root / "helper.py").write_text("HELPER = 'v1'\n", encoding="utf-8")
    manifest = root / "aeh.architecture.yaml"
    manifest.write_text(
        "\n".join(
            [
                f"architecture_id: {architecture_id}",
                f"name: {architecture_id}",
                "version: 0.1.0",
                "description: test",
                'api_version: "1"',
                "entrypoint: my_arch.py:CustomAgent",
                "capabilities:",
                "  resources:",
                "    timeout_seconds: 10",
                "    memory_mb: 256",
                "    max_processes: 4",
                "  network:",
                "    enabled: false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return manifest


def _write_config(tmp_path: Path, results_root: Path) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "\n".join(
            [
                "seed: 0",
                "runs: 1",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 32",
                "temperature: 0.0",
                f"results_root: {results_root}",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run(config: Path, manifest: Path, run_id: str):
    return runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--custom-arch",
            str(manifest),
            "--port",
            DUMMY_PORT,
            "--run-id",
            run_id,
            "--limit",
            "1",
            "--run-kind",
            "CLEAN",
        ],
    )


def test_cli_custom_artifact_identity_recorded_and_changes_block_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact_root = tmp_path / "artifact"
    manifest_path = _write_custom_architecture(artifact_root)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)

    def _stop_before_launch(self, manifest):
        raise RuntimeError("stop before custom worker launch")

    monkeypatch.setattr(
        "aeh.sandbox.manager.SandboxManager.create_custom_sandbox",
        _stop_before_launch,
    )

    first = _run(config, manifest_path, "custom-identity")
    assert first.exit_code == 2, first.stdout
    run_dir = results_root / "custom-identity"
    manifest_path_json = run_dir / "manifest.json"
    stored = json.loads(manifest_path_json.read_text(encoding="utf-8"))
    metadata = stored["experiment_metadata"]
    identity = stored["experiment_identity"]
    loaded = load_manifest(manifest_path)

    assert identity["custom_architectures"]["custom_arch"] == {
        "artifact_digest": loaded.artifact_digest
    }
    assert stored["experiment_fingerprint"] == experiment_fingerprint(
        metadata, identity=identity
    )
    provenance = stored["custom_architecture_provenance"]["custom_arch"]
    assert provenance["manifest_path"] == str(manifest_path.resolve())
    assert provenance["artifact_root"] == str(artifact_root.resolve())
    # Paths are provenance only, never identity.
    assert str(tmp_path) not in json.dumps(identity, sort_keys=True)

    # Unchanged artifact resumes (reaches the same pre-launch stop point).
    resumed = _run(config, manifest_path, "custom-identity")
    assert resumed.exit_code == 2, resumed.stdout
    assert "Resuming run custom-identity" in _flatten(resumed.stdout)
    before_manifest = manifest_path_json.read_text(encoding="utf-8")
    assert json.loads(before_manifest) == stored
    (artifact_root / "helper.py").write_text("HELPER = 'v2'\n", encoding="utf-8")

    blocked = _run(config, manifest_path, "custom-identity")
    assert blocked.exit_code == 1
    output = _flatten(blocked.stdout + (blocked.stderr or ""))
    assert "Refusing to resume" in output
    assert "identity.custom_architectures.custom_arch.artifact_digest" in output
    assert manifest_path_json.read_text(encoding="utf-8") == before_manifest


def test_cli_relocated_identical_artifact_keeps_identity_and_fingerprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_root = tmp_path / "location_one"
    second_root = tmp_path / "location_two"
    first_manifest = _write_custom_architecture(first_root)
    second_manifest = _write_custom_architecture(second_root)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)

    def _stop_before_launch(self, manifest):
        raise RuntimeError("stop before custom worker launch")

    monkeypatch.setattr(
        "aeh.sandbox.manager.SandboxManager.create_custom_sandbox",
        _stop_before_launch,
    )

    first = _run(config, first_manifest, "custom-reloc-one")
    second = _run(config, second_manifest, "custom-reloc-two")
    assert first.exit_code == 2, first.stdout
    assert second.exit_code == 2, second.stdout

    first_stored = json.loads(
        (results_root / "custom-reloc-one" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    second_stored = json.loads(
        (results_root / "custom-reloc-two" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert (
        first_stored["experiment_identity"] == second_stored["experiment_identity"]
    )
    assert (
        first_stored["experiment_fingerprint"]
        == second_stored["experiment_fingerprint"]
    )
    assert (
        first_stored["custom_architecture_provenance"]["custom_arch"]["artifact_root"]
        != second_stored["custom_architecture_provenance"]["custom_arch"][
            "artifact_root"
        ]
    )


def test_cli_artifact_change_between_resolution_and_launch_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aeh.sandbox.manager import SandboxManager

    artifact_root = tmp_path / "artifact"
    manifest_path = _write_custom_architecture(artifact_root)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)
    original_create = SandboxManager.create_custom_sandbox

    def _mutate_then_create(self, manifest):
        (artifact_root / "helper.py").write_text(
            "HELPER = 'mutated after resolution'\n", encoding="utf-8"
        )
        return original_create(self, manifest)

    monkeypatch.setattr(
        SandboxManager, "create_custom_sandbox", _mutate_then_create
    )

    result = _run(config, manifest_path, "custom-launch-change")
    assert result.exit_code == 2
    output = _flatten(result.stdout + (result.stderr or ""))
    assert "Sandbox error" in output
    assert "artifact digest changed" in output
    assert "Started sandboxed custom worker" not in output
    # Manifest was written before launch; the change is rejected before worker spawn.
    assert (results_root / "custom-launch-change" / "manifest.json").exists()
    assert not (results_root / "_sandboxes" / "custom-launch-change").exists()

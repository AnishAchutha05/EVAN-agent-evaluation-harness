from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.config.metadata import experiment_fingerprint, verify_manifest_fingerprint
from aeh.providers.revision import (
    REVISION_STATUS_AVAILABLE,
    REVISION_STATUS_UNAVAILABLE,
)

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _write_config(
    tmp_path: Path,
    *,
    results_root: Path,
    extra: str = "",
) -> Path:
    config = tmp_path / "config.yaml"
    config.write_text(
        "\n".join(
            [
                "seed: 0",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 64",
                "temperature: 0.0",
                f"results_root: {results_root}",
                extra,
            ]
        ),
        encoding="utf-8",
    )
    return config


def _write_revision_port(root: Path, revision_file: Path) -> Path:
    port_path = root / "revision_port.py"
    port_path.write_text(
        "from pathlib import Path\n"
        "from aeh.providers.base import Completion\n"
        "from aeh.providers.revision import (\n"
        "    ModelRevision,\n"
        "    REVISION_STATUS_AVAILABLE,\n"
        ")\n"
        "\n"
        "class RevisionPort:\n"
        "    def __init__(self):\n"
        "        self._observed = None\n"
        "    def complete(self, messages, *, max_tokens=512, temperature=0.0, seed=42):\n"
        f"        path = Path({str(revision_file)!r})\n"
        "        value = path.read_text(encoding='utf-8').strip() if path.is_file() else ''\n"
        "        if value:\n"
        "            self._observed = ModelRevision(\n"
        "                status=REVISION_STATUS_AVAILABLE,\n"
        "                revision=value,\n"
        "                source='test.revision_file',\n"
        "            )\n"
        "        return Completion(\n"
        "            text='FINAL: 42', latency_s=0.0, total_latency_s=0.0,\n"
        "            prompt_tokens=1, completion_tokens=1, attempts=1,\n"
        "            model='local', finish_reason='stop',\n"
        "        )\n"
        "    def observed_model_revision(self):\n"
        "        return self._observed\n"
        "    def health(self):\n"
        "        return True\n"
        "    def describe(self):\n"
        "        return {'provider': 'test', 'model': 'local'}\n",
        encoding="utf-8",
    )
    return port_path


def _run_port(config: Path, run_id: str, port: str, *args: str):
    return runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            port,
            "--run-id",
            run_id,
            "--limit",
            "1",
            "--runs",
            "1",
            "--run-kind",
            "CLEAN",
            *args,
        ],
    )


def _flatten(text: str) -> str:
    return " ".join(text.replace("│", " ").replace("┃", " ").split())


def test_cli_records_revision_provenance_in_metadata_manifest_and_fingerprint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    revision_file = tmp_path / "revision.txt"
    revision_file.write_text("remote-revision-r1\n", encoding="utf-8")
    _write_revision_port(tmp_path, revision_file)

    first = _run_port(config, "revision-run", "revision_port.py:RevisionPort")
    assert first.exit_code == 0, first.stdout

    run_dir = results_root / "revision-run"
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    metadata = manifest["experiment_metadata"]
    expected_provenance = {
        "schema_version": 1,
        "status": REVISION_STATUS_AVAILABLE,
        "revision": "remote-revision-r1",
        "source": "test.revision_file",
        "reason": None,
        "provider": None,
        "model": None,
    }
    assert metadata["model_revision"] == expected_provenance
    assert manifest["model_revision_provenance"] == expected_provenance
    assert manifest["experiment_fingerprint"] == experiment_fingerprint(
        metadata, identity=manifest["experiment_identity"]
    )
    assert verify_manifest_fingerprint(manifest) is True

    # Resuming with the same observed revision succeeds and leaves the
    # manifest byte-for-byte unchanged when all executions are skipped.
    second = _run_port(config, "revision-run", "revision_port.py:RevisionPort")
    assert second.exit_code == 0, second.stdout
    assert "Resuming run revision-run" in second.stdout
    assert "skipped 1 already done" in second.stdout
    assert manifest_path.read_text(encoding="utf-8") == json.dumps(
        manifest, ensure_ascii=False, indent=2, sort_keys=True
    )

    # Resuming with a different remote revision fails closed and does not
    # silently mix revisions or rewrite the manifest.  Remove the completed
    # trace so the resumed invocation actually performs a model call and can
    # observe the changed revision.
    for trace_path in (run_dir / "traces").rglob("run*.json"):
        trace_path.unlink()
    revision_file.write_text("remote-revision-r2\n", encoding="utf-8")
    before = manifest_path.read_text(encoding="utf-8")
    changed = _run_port(config, "revision-run", "revision_port.py:RevisionPort")
    assert changed.exit_code == 1
    output = _flatten(changed.stdout + (changed.stderr or ""))
    assert "model revision changed" in output
    assert "remote-revision-r1" in output and "remote-revision-r2" in output
    assert manifest_path.read_text(encoding="utf-8") == before


def test_cli_unavailable_revision_is_recorded_explicitly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    revision_file = tmp_path / "revision.txt"
    # No revision file means the test port observes no revision at all.
    _write_revision_port(tmp_path, revision_file)

    result = _run_port(config, "revision-unavailable", "revision_port.py:RevisionPort")
    assert result.exit_code == 0, result.stdout

    manifest = json.loads(
        (results_root / "revision-unavailable" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    metadata = manifest["experiment_metadata"]
    provenance = metadata["model_revision"]
    assert provenance["status"] == REVISION_STATUS_UNAVAILABLE
    assert provenance["revision"] is None
    assert provenance["reason"]
    assert manifest["model_revision_provenance"] == provenance
    assert "model_revision" not in json.loads(
        json.dumps(
            experiment_fingerprint(metadata, identity=manifest["experiment_identity"])
        )
    )
    assert verify_manifest_fingerprint(manifest) is True


def test_cli_provider_revision_provenance_redacts_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aeh.providers import factory

    secret = "sk-stage6-cli-secret-canary-1234567890"
    monkeypatch.setenv("AEH_ALLOW_SCRIPTED_PROVIDER", "1")
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    original_build_provider = factory.build_provider

    def build_with_revision(provider: str, model: str, **kwargs):
        kwargs["revision"] = f"gpt-provider-revision-{secret}"
        return original_build_provider("fake", model or "fake-model", **kwargs)

    monkeypatch.setattr(factory, "build_provider", build_with_revision)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)

    result = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--provider",
            "fake",
            "--model",
            "gpt-test",
            "--run-id",
            "revision-redaction",
            "--limit",
            "1",
            "--runs",
            "1",
            "--run-kind",
            "CLEAN",
        ],
    )
    assert result.exit_code == 0, result.stdout

    manifest_text = (
        results_root / "revision-redaction" / "manifest.json"
    ).read_text(encoding="utf-8")
    assert secret not in manifest_text
    assert "Bearer " not in manifest_text
    assert "Authorization" not in manifest_text
    manifest = json.loads(manifest_text)
    provenance = manifest["model_revision_provenance"]
    assert provenance["status"] == REVISION_STATUS_AVAILABLE
    assert secret not in provenance["revision"]
    assert "***" in provenance["revision"]

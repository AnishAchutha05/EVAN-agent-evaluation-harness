import csv
import json
from pathlib import Path

from typer.testing import CliRunner

from aeh.cli.app import app

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"


def _flatten(text: str) -> str:
    return " ".join(text.replace("│", " ").replace("┃", " ").split())


def _write_config(tmp_path: Path, *, results_root: Path) -> Path:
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


def test_report_json_csv_and_bundle_expose_stage6_provenance_additively(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run = _run(config, "stage7-report", "--limit", "1", "--run-kind", "CLEAN")
    assert run.exit_code == 0, run.stdout

    run_dir = results_root / "stage7-report"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    metadata = manifest["experiment_metadata"]

    # Sanity: Stage 6 fields are present in manifest/metadata.
    assert metadata["provider_settings"]["timeout_s"] == 60.0
    assert metadata["model_revision"]["status"] in {"available", "unavailable"}
    assert isinstance(manifest.get("model_revision_provenance"), dict)
    assert isinstance(manifest.get("experiment_identity"), dict)

    report = runner.invoke(
        app, ["report", "stage7-report", "--results-root", str(results_root)]
    )
    assert report.exit_code == 0, report.stdout
    out = _flatten(report.stdout)
    assert "model_revision.status" in out
    assert "provider_settings.timeout_s" in out
    assert "provider_settings.retries" in out
    assert "provider_settings.retry_backoff_s" in out
    assert "execution.provider" in out
    assert "execution_identity.schema_version" in out
    assert "execution_identity.groups" in out

    metrics_json = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics_json["experiment_metadata"] == metadata
    assert metrics_json["experiment_fingerprint"] == manifest["experiment_fingerprint"]
    assert metrics_json["experiment_identity"] == manifest["experiment_identity"]
    assert (
        metrics_json["model_revision_provenance"]
        == manifest["model_revision_provenance"]
    )
    # Existing status fields remain.
    assert metrics_json["experiment_status"] == "complete"

    with (run_dir / "metrics.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows
    first = rows[0]
    # Existing columns preserved.
    for column in ("name", "group", "value", "status", "architecture", "run_id"):
        assert column in first
    # Additive Stage 6/7 columns.
    assert first["model_revision_status"] == metadata["model_revision"]["status"]
    assert first["provider_timeout_s"] == "60.0"
    assert first["provider_retries"] == "2"
    assert first["provider_retry_backoff_s"] == "2.0"

    export = runner.invoke(app, ["export", str(run_dir)])
    assert export.exit_code == 0, export.stdout
    bundle = json.loads((run_dir / "evidence_bundle.json").read_text(encoding="utf-8"))
    assert bundle["experiment_metadata"] == metadata
    assert bundle["experiment_identity"] == manifest["experiment_identity"]
    assert (
        bundle["model_revision_provenance"] == manifest["model_revision_provenance"]
    )
    assert bundle["experiment_status"] == "complete"


def test_legacy_report_remains_readable_without_stage6_fields(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run = _run(config, "legacy-stage7", "--limit", "1", "--run-kind", "CLEAN")
    assert run.exit_code == 0, run.stdout
    run_dir = results_root / "legacy-stage7"

    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # Simulate pre-Stage-6/pre-metadata legacy manifest.
    manifest.pop("experiment_metadata", None)
    manifest.pop("experiment_fingerprint", None)
    manifest.pop("experiment_identity", None)
    manifest.pop("model_revision_provenance", None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    report = runner.invoke(
        app, ["report", "legacy-stage7", "--results-root", str(results_root)]
    )
    assert report.exit_code == 0, report.stdout
    out = _flatten(report.stdout)
    assert "Unclassified (legacy configuration)" in out
    assert "model_revision.status unavailable" in out

    metrics_json = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics_json["experiment_metadata"]["metadata_available"] is False
    assert metrics_json["experiment_metadata"]["evaluation_mode"] == "unclassified"
    assert "experiment_identity" not in metrics_json
    assert "model_revision_provenance" not in metrics_json

    with (run_dir / "metrics.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows
    first = rows[0]
    assert first["experiment_mode"] == "unclassified"
    # Additive columns exist but are empty/defaulted for legacy metadata.
    assert first["model_revision_status"] == "unavailable"
    assert first["model_revision"] == ""

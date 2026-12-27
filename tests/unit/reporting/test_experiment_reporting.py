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


def _write_config(
    tmp_path: Path,
    *,
    name: str,
    results_root: Path,
    extra: str = "",
) -> Path:
    config = tmp_path / name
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
                extra,
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run(
    config: Path,
    run_id: str,
    *args: str,
):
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


def _report(results_root: Path, run_id: str, *args: str):
    return runner.invoke(
        app,
        ["report", run_id, "--results-root", str(results_root), *args],
    )


def test_report_and_exports_expose_quick_experiment_metadata(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path,
        name="quick.yaml",
        results_root=results_root,
        extra="evaluation_mode: quick\n",
    )
    run = _run(
        config,
        "quick-report",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert run.exit_code == 0, run.stdout
    run_dir = results_root / "quick-report"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    metadata = manifest["experiment_metadata"]

    report = _report(results_root, "quick-report")
    assert report.exit_code == 0, report.stdout
    out = _flatten(report.stdout)
    assert "Experiment metadata" in out
    assert "Quick Evaluation (exploratory)" in out
    assert "Exploratory only; not suitable for full research claims" in out
    assert "quick_exploratory" in out
    assert "benchmark_coverage reduced" in out
    assert "arithmetic-01" in out
    assert "stateful" in out
    assert "selected_scenarios clean" in out
    assert "repetitions 1" in out
    assert "EPI_MISSING_SCENARIO" in out
    assert "Architecture comparison scope is independent" in out
    assert "Primary metrics" in out

    json_path = run_dir / "metrics.json"
    assert json_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(payload["results"]) == 14
    assert payload["run_id"] == "quick-report"
    assert payload["experiment_metadata"] == metadata
    assert payload["experiment_fingerprint"] == manifest["experiment_fingerprint"]
    assert payload["experiment_metadata"]["evaluation_mode"] == "quick"
    assert "exploratory" in payload["experiment_metadata"]["evaluation_mode_label"].lower()

    csv_path = run_dir / "metrics.csv"
    assert csv_path.is_file()
    with csv_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 14
    first = rows[0]
    # Existing metric columns remain present.
    for column in ("name", "group", "value", "status", "architecture", "run_id"):
        assert column in first
    assert first["run_id"] == "quick-report"
    assert first["experiment_mode"] == "quick"
    assert "exploratory" in first["experiment_mode_label"].lower()
    assert "Exploratory only" in first["experiment_mode_advisory"]
    assert first["benchmark_scope"] == "quick_exploratory"
    assert first["benchmark_coverage"] == "reduced"
    assert json.loads(first["selected_task_ids"]) == ["arithmetic-01"]
    assert json.loads(first["selected_architectures"]) == ["stateful"]
    assert json.loads(first["selected_run_kinds"]) == ["clean"]
    assert first["repetitions"] == "1"
    warnings = json.loads(first["experiment_warnings"])
    assert any(warning["code"] == "EPI_MISSING_SCENARIO" for warning in warnings)
    assert first["experiment_fingerprint"] == manifest["experiment_fingerprint"]

    export = runner.invoke(app, ["export", str(run_dir)])
    assert export.exit_code == 0, export.stdout
    bundle = json.loads(
        (run_dir / "evidence_bundle.json").read_text(encoding="utf-8")
    )
    assert bundle["schema_version"] == 1
    assert bundle["experiment_metadata"] == metadata
    assert bundle["experiment_fingerprint"] == manifest["experiment_fingerprint"]
    assert bundle["config"]["evaluation_mode"] == "quick"
    assert len(bundle["executions"]) == 1


def test_report_keeps_full_research_advisory_and_does_not_claim_significance(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path,
        name="full.yaml",
        results_root=results_root,
        extra="evaluation_mode: full_research\n",
    )
    run = _run(
        config,
        "full-report",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert run.exit_code == 0, run.stdout
    report = _report(results_root, "full-report")
    assert report.exit_code == 0, report.stdout
    out = _flatten(report.stdout)
    assert "Full Research Evaluation" in out
    assert "does not automatically establish or claim statistical conclusiveness" in out
    assert "reduced_selection" in out
    assert "benchmark_coverage reduced" in out
    assert "complete_benchmark_coverage no" in out


def test_report_and_exports_handle_legacy_manifest_as_unclassified(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path, name="legacy.yaml", results_root=results_root, extra="runs: 1\n"
    )
    run = _run(
        config,
        "legacy-report",
        "--limit",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert run.exit_code == 0, run.stdout
    run_dir = results_root / "legacy-report"

    # Simulate an older manifest that predates resolved experiment metadata.
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("experiment_metadata", None)
    manifest.pop("experiment_fingerprint", None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    report = _report(results_root, "legacy-report")
    assert report.exit_code == 0, report.stdout
    out = _flatten(report.stdout)
    assert "Unclassified (legacy configuration)" in out
    assert "legacy_unclassified" in out
    assert "benchmark_coverage reduced" in out

    payload = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
    legacy_meta = payload["experiment_metadata"]
    assert legacy_meta["metadata_available"] is False
    assert legacy_meta["evaluation_mode"] == "unclassified"
    assert legacy_meta["is_legacy"] is True
    assert legacy_meta["benchmark_scope"] == "legacy_unclassified"
    assert legacy_meta["selected_task_ids"] == []

    with (run_dir / "metrics.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows
    assert all(row["experiment_mode"] == "unclassified" for row in rows)
    assert all(row["benchmark_scope"] == "legacy_unclassified" for row in rows)

    export = runner.invoke(app, ["export", str(run_dir)])
    assert export.exit_code == 0, export.stdout
    bundle = json.loads(
        (run_dir / "evidence_bundle.json").read_text(encoding="utf-8")
    )
    assert bundle["experiment_metadata"]["evaluation_mode"] == "unclassified"
    assert bundle["experiment_metadata"]["metadata_available"] is False
    assert bundle["experiment_metadata"]["is_legacy"] is True


def test_legacy_run_without_manifest_still_reports_unclassified(tmp_path: Path) -> None:
    # Direct export helpers without metadata remain backward compatible and
    # clearly label runs lacking manifest metadata as unclassified.
    from aeh.core.models import RunKind
    from aeh.reporting.run_report import build_report, write_reports
    from aeh.runner.executor import Executor
    from aeh.runner.orchestrator import run_plan
    from aeh.runner.plan import build_plan
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore
    from tests.support.dummy_port import DummyPort

    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = build_plan(
        tasks[:1], runs=1, architectures=["stateful"], kinds=[RunKind.CLEAN]
    )
    executor = Executor(DummyPort(), trace_store=TraceStore(tmp_path / "results"))
    run_plan(plan, executor, run_id="no-manifest")
    run_dir = tmp_path / "results" / "no-manifest"

    results = build_report(run_dir, tasks=tasks)
    csv_path, json_path = write_reports(run_dir, results)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["experiment_metadata"]["evaluation_mode"] == "unclassified"
    assert payload["experiment_metadata"]["metadata_available"] is False
    with csv_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows and rows[0]["experiment_mode"] == "unclassified"

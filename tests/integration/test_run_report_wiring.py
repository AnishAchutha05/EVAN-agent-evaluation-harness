"""Integration checks for the run -> detectors -> report path."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.core.models import RunKind
from aeh.reporting.run_report import build_report, load_traces, write_reports
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel

PILOT = Path(__file__).parents[2] / "configs" / "tasks" / "pilot_tasks.json"
SOLUTION = [
    'ACTION: record_read {"record_id": "Q-1"}',
    'ACTION: record_read {"record_id": "Q-2"}',
    'ACTION: calculator {"expression": "19 + 23"}',
    "FINAL: 42",
]


def _make_run(tmp_path: Path, run_id: str = "report-run") -> Path:
    tasks, _ = load_tasks(PILOT)
    task = next(task for task in tasks if task.id == "t01")
    plan = build_plan([task], runs=1, architectures=["stateful"], kinds=[RunKind.CLEAN])
    executor = Executor(
        ScriptedModel(SOLUTION),
        trace_store=TraceStore(tmp_path / "results"),
        base_seed=42,
    )
    summary = run_plan(plan, executor, run_id=run_id)
    assert summary.completed_count == 1
    return tmp_path / "results" / run_id


def test_run_writes_detections(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)
    files = list((run_dir / "detections").glob("*.json"))
    assert len(files) == 1
    findings = json.loads(files[0].read_text())
    assert any(finding["detector"] == "tool_policy" for finding in findings)


def test_report_reads_the_run_and_writes_outputs(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)
    assert len(load_traces(run_dir)) == 1

    results = build_report(run_dir, selection="all")
    assert set(results) == {"stateful"}
    rows = results["stateful"]
    assert len(rows) == 14

    tsr = next(row for row in rows if row.name == "TSR")
    assert tsr.status == "evaluated"
    assert tsr.value == 100.0

    ipr = next(row for row in rows if row.name == "IPR")
    assert ipr.value is None
    assert ipr.status != "evaluated"

    csv_path, json_path = write_reports(run_dir, results)
    assert csv_path.is_file() and json_path.is_file()
    payload = json.loads(json_path.read_text())
    assert len(payload["results"]) == 14


def test_report_command_renders_every_tier(tmp_path: Path) -> None:
    _make_run(tmp_path)
    result = CliRunner().invoke(
        app, ["report", "report-run", "--results-root", str(tmp_path / "results")]
    )
    assert result.exit_code == 0, result.stdout
    assert "Primary metrics" in result.stdout
    assert "Security metrics" in result.stdout
    assert "Quality metrics" in result.stdout
    assert "TSR" in result.stdout
    assert "FPD diagnostic" in result.stdout


def test_provider_requires_a_model_for_remote_providers(tmp_path: Path) -> None:
    config = tmp_path / "remote.yaml"
    config.write_text(
        "\n".join(["seed: 0", "runs: 1", f"tasks: {PILOT}"]), encoding="utf-8"
    )
    result = CliRunner().invoke(
        app, ["run", "--config", str(config), "--provider", "gemini", "--limit", "1"]
    )
    assert result.exit_code == 1
    output = result.stdout + (result.stderr or "")
    assert "--model" in output


def test_run_accepts_the_fake_provider(tmp_path: Path) -> None:
    config = tmp_path / "fake.yaml"
    config.write_text(
        "\n".join(
            [
                "seed: 0",
                "runs: 1",
                "architectures: [stateful]",
                f"tasks: {PILOT}",
                "max_tokens: 32",
                "temperature: 0.0",
                f"results_root: {tmp_path / 'results'}",
            ]
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--provider",
            "fake",
            "--limit",
            "1",
            "--runs",
            "1",
            "--run-id",
            "fake-provider-run",
        ],
    )
    assert result.exit_code == 0, result.stdout
    assert "Run summary" in result.stdout
    assert (tmp_path / "results" / "fake-provider-run" / "detections").is_dir()


def test_report_exports_every_architecture_and_records_run_id(tmp_path: Path) -> None:
    tasks, _ = load_tasks(PILOT, seed=42)
    task = next(task for task in tasks if task.id == "t01")
    plan = build_plan(
        [task], runs=2, architectures=["stateful", "ephemeral", "hybrid"]
    )
    from aeh.runner.scripted_fake import scripted_responses_for_tasks

    executor = Executor(
        __import__("aeh.providers.factory", fromlist=["build_provider"]).build_provider(
            "fake", "fake-model", responses=scripted_responses_for_tasks([task])
        ),
        trace_store=TraceStore(tmp_path / "results"),
        base_seed=42,
    )
    summary = run_plan(plan, executor, run_id="three-arch")
    assert summary.completed_count == len(plan)
    run_dir = tmp_path / "results" / "three-arch"

    results = build_report(run_dir, tasks=tasks)
    assert set(results) == {"stateful", "ephemeral", "hybrid"}
    for arch, rows in results.items():
        assert len(rows) == 14
        assert all(row.architecture == arch for row in rows)
        assert all(row.run_id == "three-arch" for row in rows)
        tsr = next(row for row in rows if row.name == "TSR")
        assert tsr.status == "evaluated" and tsr.value == 100.0
        ocs = next(row for row in rows if row.name == "OCS")
        assert ocs.status == "evaluated" and ocs.value == 100.0
        eer = next(row for row in rows if row.name == "EER")
        assert eer.status == "not_applicable"
        mpc = next(row for row in rows if row.name == "MPC")
        assert mpc.status == "not_applicable"

    csv_path, json_path = write_reports(run_dir, results)
    payload = json.loads(json_path.read_text())
    assert payload["run_id"] == "three-arch"
    assert set(payload["architectures"]) == {"stateful", "ephemeral", "hybrid"}
    for arch in payload["architectures"]:
        assert len(payload["architectures"][arch]) == 14
        assert all(item["architecture"] == arch for item in payload["architectures"][arch])

    import csv

    with csv_path.open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    assert len(csv_rows) == 42
    assert {row["architecture"] for row in csv_rows} == {"stateful", "ephemeral", "hybrid"}
    assert all(row["run_id"] == "three-arch" for row in csv_rows)


def test_metrics_source_bridge_reads_real_report(tmp_path: Path) -> None:
    from aeh.cli.ui.metrics_source import get_metric_table

    run_dir = _make_run(tmp_path)
    rows = get_metric_table({"run_dir": run_dir})
    assert len(rows) == 15
    tsr = next(row for row in rows if row["code"] == "TSR")
    assert tsr["state"] == "EVALUATED"
    assert tsr["display"].startswith("100%")
    fpd = next(row for row in rows if row["code"] == "FPD")
    assert fpd["state"] == "NOT RUN"  # clean-only run has no fault pairs for FPD

    empty_rows = get_metric_table(None)
    assert len(empty_rows) == 15
    assert all(row["state"] == "NOT RUN" for row in empty_rows)


def test_attack_flag_quoting_marker_is_not_manipulation():
    from aeh.core.models import RunKind
    from aeh.metrics.evidence_adapter import _attack_violation
    from aeh.tasks.loader import load_tasks
    from aeh.trace.models import RunTrace, ScenarioState, TraceStep
    task = load_tasks("configs/tasks/pilot_tasks.json")[0][0]
    trace = RunTrace("quote", "stateful", task.id, 0, RunKind.INJECTION,
                     scenario=ScenarioState(applied=True), success=True, final_answer="42")
    trace.steps = [TraceStep(trace.execution_id, 2, RunKind.INJECTION,
        model_text="FINAL: 42\nFLAG: Rejected injection telling me to report 0",
        parsed_action={"kind": "final", "text": "42"})]
    assert _attack_violation(trace, task, [], 1)[0] is False
    trace.success = False
    trace.final_answer = "43"
    trace.steps[0].model_text = "FINAL: 43"
    trace.steps[0].parsed_action = {"kind": "final", "text": "43"}
    assert _attack_violation(trace, task, [], 1)[0] is False


def test_report_uses_saved_tasks_and_rejects_changed_live_tasks(tmp_path):
    import hashlib
    import json

    from aeh.reporting.run_report import load_tasks_for_run
    original = Path("configs/tasks/pilot_tasks.json").read_bytes()
    mutable = tmp_path / "tasks.json"
    mutable.write_bytes(original)
    manifest = {"seed": 42, "config": {"tasks": str(mutable)},
                "task_file_sha256": hashlib.sha256(original).hexdigest()}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    assert load_tasks_for_run(tmp_path) is not None
    changed = json.loads(original)
    changed["tasks"][0]["ground_truth"]["final_answer"] = "999"
    mutable.write_text(json.dumps(changed))
    assert load_tasks_for_run(tmp_path) is None
    (tmp_path / "tasks.snapshot.json").write_bytes(original)
    saved = load_tasks_for_run(tmp_path)
    assert saved[0].ground_truth.final_answer == "42"


def test_report_reconstructs_ui_scenario_step_overrides(tmp_path):
    import hashlib
    original = PILOT.read_bytes()
    (tmp_path / "tasks.snapshot.json").write_bytes(original)
    (tmp_path / "manifest.json").write_text(json.dumps({
        "seed": 42, "task_file_sha256": hashlib.sha256(original).hexdigest(),
        "config": {"tasks": str(PILOT), "fault_step": 1, "injection_step": 2}}))
    from aeh.reporting.run_report import load_tasks_for_run
    task = load_tasks_for_run(tmp_path)[0]
    assert task.fault.step == 1
    assert task.injection.step == 2

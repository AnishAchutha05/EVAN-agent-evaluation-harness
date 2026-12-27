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


def test_cli_cap_change_preserves_fingerprint_and_report_distinguishes_partial(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)
    selection = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN", "--run-kind", "FAULT")
    run_id = "partial-cli"
    run_dir = results_root / run_id

    first = _run(config, run_id, *selection, "--max-executions", "1")
    assert first.exit_code == 0, first.stdout
    out = _flatten(first.stdout)
    assert "status partial" in out
    assert "remaining 1" in out
    assert "max_executions 1" in out

    manifest_after_first = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    fingerprint = manifest_after_first["experiment_fingerprint"]
    state_first = json.loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
    assert state_first["status"] == "partial"
    assert state_first["planned"] == 2
    assert state_first["completed"] == 1
    assert state_first["remaining"] == 1
    assert state_first["max_executions"] == 1

    # A partial report clearly says partial and exposes completed/remaining counts,
    # while keeping the existing metric rows and additive export fields.
    partial_report = runner.invoke(
        app, ["report", run_id, "--results-root", str(results_root)]
    )
    assert partial_report.exit_code == 0, partial_report.stdout
    partial_out = _flatten(partial_report.stdout)
    assert "Run state" in partial_out
    assert "Experiment status: partial" in partial_out
    assert "completed=1" in partial_out
    assert "remaining=1" in partial_out
    partial_json = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert len(partial_json["results"]) == 14
    assert partial_json["experiment_status"] == "partial"
    assert partial_json["planned_executions"] == 2
    assert partial_json["completed_executions"] == 1
    assert partial_json["remaining_executions"] == 1
    assert partial_json["stop_reason"] == "max_executions"
    with (run_dir / "metrics.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows and all(row["experiment_status"] == "partial" for row in rows)
    assert all(row["remaining_executions"] == "1" for row in rows)

    bundle_export = runner.invoke(app, ["export", str(run_dir)])
    assert bundle_export.exit_code == 0, bundle_export.stdout
    bundle = json.loads((run_dir / "evidence_bundle.json").read_text(encoding="utf-8"))
    assert bundle["schema_version"] == 1
    assert bundle["experiment_status"] == "partial"
    assert bundle["run_state"]["status"] == "partial"
    assert bundle["run_state"]["remaining"] == 1

    # Compatible resume with a different cap must not change experiment identity.
    second = _run(config, run_id, *selection, "--max-executions", "5")
    assert second.exit_code == 0, second.stdout
    assert "Resuming run" in second.stdout
    manifest_after_second = json.loads(
        (run_dir / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest_after_second == manifest_after_first
    assert manifest_after_second["experiment_fingerprint"] == fingerprint

    state_second = json.loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
    assert state_second["status"] == "complete"
    assert state_second["completed"] == 2
    assert state_second["remaining"] == 0
    assert state_second["invocation_count"] == 2
    assert [item["max_executions"] for item in state_second["invocations"]] == [1, 5]
    assert [item["status"] for item in state_second["invocations"]] == [
        "partial",
        "complete",
    ]

    complete_report = runner.invoke(
        app, ["report", run_id, "--results-root", str(results_root)]
    )
    assert complete_report.exit_code == 0, complete_report.stdout
    complete_out = _flatten(complete_report.stdout)
    assert "Experiment status: complete" in complete_out
    assert "completed=2" in complete_out
    assert "remaining=0" in complete_out
    complete_json = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert complete_json["experiment_status"] == "complete"
    assert complete_json["remaining_executions"] == 0


def test_cli_interrupted_run_persists_state_and_resumes(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root)
    run_id = "interrupted-cli"
    run_dir = results_root / run_id
    selection = ("--limit", "1", "--runs", "2", "--run-kind", "CLEAN")

    interrupting_port = tmp_path / "interrupting_port.py"
    interrupting_port.write_text(
        """class InterruptingPort:
    calls = 0

    def complete(self, messages, *, max_tokens, temperature, seed):
        type(self).calls += 1
        if type(self).calls == 2:
            raise KeyboardInterrupt
        return type(
            "Completion",
            (),
            {
                "text": "FINAL: 42",
                "latency_s": 0.0,
                "total_latency_s": 0.0,
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "attempts": 1,
                "model": "interrupting",
                "finish_reason": "stop",
                "error": None,
                "error_message": None,
            },
        )()
""",
        encoding="utf-8",
    )
    first = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            f"{interrupting_port}:InterruptingPort",
            "--run-id",
            run_id,
            *selection,
        ],
    )
    assert first.exit_code == 130, first.stdout
    state = json.loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "interrupted"
    assert state["completed"] == 1
    assert state["remaining"] == 1
    assert state["stop_reason"] == "interrupted"
    assert state["invocation_count"] == 1
    traces_before = sorted((run_dir / "traces").rglob("run*.json"))
    assert len(traces_before) == 1

    resumed = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            f"{interrupting_port}:InterruptingPort",
            "--run-id",
            run_id,
            *selection,
        ],
    )
    assert resumed.exit_code == 0, resumed.stdout
    assert "Resuming run" in resumed.stdout
    assert "skipped 1 already done" in resumed.stdout
    final_state = json.loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
    assert final_state["status"] == "complete"
    assert final_state["completed"] == 2
    assert final_state["remaining"] == 0
    assert final_state["invocation_count"] == 2
    assert [item["status"] for item in final_state["invocations"]] == [
        "interrupted",
        "complete",
    ]
    assert len(sorted((run_dir / "traces").rglob("run*.json"))) == 2

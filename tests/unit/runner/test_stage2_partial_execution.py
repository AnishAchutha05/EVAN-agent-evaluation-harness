import json
from pathlib import Path

import pytest

from aeh.core.models import RunKind
from aeh.reporting.run_report import build_report, write_reports
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import build_plan
from aeh.runner.run_state import load_run_state, run_state_path
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore
from tests.support.dummy_port import DummyPort
from tests.support.scripted_model import ScriptedModel

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _trace_files(run_dir: Path) -> list[Path]:
    traces = run_dir / "traces"
    return sorted(traces.rglob("run*.json")) if traces.is_dir() else []


def _evidence_records(run_dir: Path, kind: str, prefix: str) -> list[tuple[Path, dict]]:
    directory = run_dir / kind
    if not directory.is_dir():
        return []
    records: list[tuple[Path, dict]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and str(data.get("id", "")).startswith(prefix):
            records.append((path, data))
    return records


def test_partial_run_stops_at_cap_and_records_remaining_state(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = build_plan(tasks[:2], runs=1, architectures=("stateful",))
    assert len(plan) == 10
    run_dir = tmp_path / "results" / "partial-run"
    executor = Executor(
        ScriptedModel(["FINAL: 42"] * 20),
        trace_store=TraceStore(tmp_path / "results"),
    )

    summary = run_plan(
        plan,
        executor,
        run_id="partial-run",
        max_new_executions=2,
    )

    assert summary.stopped_early is True
    assert summary.completed_count == 2
    assert len(_trace_files(run_dir)) == 2

    state = load_run_state(run_dir)
    assert state is not None
    assert run_state_path(run_dir).is_file()
    assert state["status"] == "partial"
    assert state["planned"] == 10
    assert state["completed"] == 2
    assert state["skipped"] == 0
    assert state["remaining"] == 8
    assert state["stop_reason"] == "max_executions"
    assert state["invocation_count"] == 1
    assert state["max_executions"] == 2
    assert len(state["invocations"]) == 1
    assert state["invocations"][0]["max_executions"] == 2
    assert state["invocations"][0]["status"] == "partial"
    assert len(state["planned_executions"]) == 10

    # FAULT is present but COUNTERFACTUAL is still planned: missing-pair
    # evidence must be explicitly provisional.
    attr = _evidence_records(run_dir, "attribution", "attr:")
    rec = _evidence_records(run_dir, "recovery", "rec:")
    assert len(attr) == 1 and len(rec) == 1
    assert attr[0][1]["status"] == "unevaluable"
    assert attr[0][1]["provisional"] is True
    assert rec[0][1]["status"] == "unevaluable"
    assert rec[0][1]["provisional"] is True
    assert "provisional" in (attr[0][1]["note"] or "").lower()


def test_resume_updates_status_and_accepts_different_cap(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = build_plan(tasks[:1], runs=1, architectures=("stateful",))
    store = TraceStore(tmp_path / "results")
    run_dir = tmp_path / "results" / "resume-run"

    first = run_plan(
        plan,
        Executor(ScriptedModel(["FINAL: 42"] * 10), trace_store=store),
        run_id="resume-run",
        max_new_executions=2,
    )
    assert first.status == "partial"
    assert len(_trace_files(run_dir)) == 2

    second = run_plan(
        plan,
        Executor(ScriptedModel(["FINAL: 42"] * 10), trace_store=store),
        run_id="resume-run",
        max_new_executions=10,
    )
    assert second.status == "complete"
    assert second.stopped_early is False
    assert second.skipped_count == 2
    assert len(_trace_files(run_dir)) == len(plan)

    state = load_run_state(run_dir)
    assert state is not None
    assert state["status"] == "complete"
    assert state["planned"] == len(plan)
    assert state["completed"] == len(plan)
    assert state["remaining"] == 0
    assert state["stop_reason"] == "completed"
    assert state["invocation_count"] == 2
    assert state["invocations"][0]["max_executions"] == 2
    assert state["invocations"][0]["status"] == "partial"
    assert state["invocations"][1]["max_executions"] == 10
    assert state["invocations"][1]["status"] == "complete"


def test_partial_evidence_reconciles_after_counterpart_without_deleting_user_files(
    tmp_path: Path,
) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = build_plan(
        tasks[:1],
        runs=1,
        architectures=("stateful",),
        kinds=(RunKind.FAULT, RunKind.COUNTERFACTUAL),
    )
    store = TraceStore(tmp_path / "results")
    run_dir = tmp_path / "results" / "evidence-run"

    first = run_plan(
        plan,
        Executor(ScriptedModel(["FINAL: 42", "FINAL: 42"]), trace_store=store),
        run_id="evidence-run",
        max_new_executions=1,
    )
    assert first.status == "partial"
    assert len(_evidence_records(run_dir, "attribution", "attr:")) == 1
    assert len(_evidence_records(run_dir, "recovery", "rec:")) == 1
    stale_attr = _evidence_records(run_dir, "attribution", "attr:")[0]
    stale_rec = _evidence_records(run_dir, "recovery", "rec:")[0]
    assert stale_attr[1]["provisional"] is True
    assert "missing" in stale_attr[0].name
    assert stale_rec[1]["provisional"] is True

    # Unrelated user files and non-managed records must never be touched.
    user_attr = run_dir / "attribution" / "user-notes.json"
    user_attr.write_text('{"note": "keep me"}', encoding="utf-8")
    user_rec = run_dir / "recovery" / "custom-evidence.json"
    user_rec.write_text(
        json.dumps(
            {
                "id": "custom:record",
                "status": "unevaluable",
                "note": "missing user evidence",
            }
        ),
        encoding="utf-8",
    )

    second = run_plan(
        plan,
        Executor(ScriptedModel(["FINAL: 42", "FINAL: 42"]), trace_store=store),
        run_id="evidence-run",
    )
    assert second.status == "complete"

    attr = _evidence_records(run_dir, "attribution", "attr:")
    rec = _evidence_records(run_dir, "recovery", "rec:")
    assert len(attr) == 1 and len(rec) == 1
    attr_path, attr_data = attr[0]
    rec_path, rec_data = rec[0]
    assert attr_data["provisional"] is False
    assert rec_data["provisional"] is False
    assert attr_data["fault_execution_id"]
    assert attr_data["counterfactual_execution_id"]
    assert rec_data["fault_execution_id"]
    assert rec_data["counterfactual_execution_id"]
    assert attr_data["status"] != "unevaluable"
    assert rec_data["status"] != "unevaluable"
    assert "missing" not in attr_path.name
    assert "missing" not in rec_path.name
    # The stale provisional records are gone, not duplicated next to the pair.
    assert not stale_attr[0].exists()
    assert not stale_rec[0].exists()
    assert not list((run_dir / "attribution").glob("*missing*.json"))
    assert not list((run_dir / "recovery").glob("*missing*.json"))
    assert user_attr.read_text(encoding="utf-8") == '{"note": "keep me"}'
    assert json.loads(user_rec.read_text(encoding="utf-8"))["id"] == "custom:record"


def test_interrupted_run_records_state_and_resumes_safely(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = build_plan(
        tasks[:2],
        runs=1,
        architectures=("stateful",),
        kinds=(RunKind.CLEAN,),
    )
    store = TraceStore(tmp_path / "results")
    run_dir = tmp_path / "results" / "interrupted-run"

    class InterruptingModel(DummyPort):
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, messages, *, max_tokens, temperature, seed):
            self.calls += 1
            if self.calls == 2:
                raise KeyboardInterrupt
            return super().complete(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                seed=seed,
            )

    with pytest.raises(KeyboardInterrupt):
        run_plan(
            plan,
            Executor(InterruptingModel(), trace_store=store),
            run_id="interrupted-run",
        )

    state = load_run_state(run_dir)
    assert state is not None
    assert state["status"] == "interrupted"
    assert state["completed"] == 1
    assert state["remaining"] == 1
    assert state["stop_reason"] == "interrupted"
    assert state["invocation_count"] == 1
    traces_before = _trace_files(run_dir)
    assert len(traces_before) == 1
    first_trace_bytes = traces_before[0].read_bytes()

    resumed = run_plan(
        plan,
        Executor(DummyPort(), trace_store=store),
        run_id="interrupted-run",
        max_new_executions=1,
    )
    assert resumed.status == "complete"
    assert resumed.skipped_count == 1
    assert len(_trace_files(run_dir)) == 2
    assert traces_before[0].read_bytes() == first_trace_bytes

    final_state = load_run_state(run_dir)
    assert final_state is not None
    assert final_state["status"] == "complete"
    assert final_state["completed"] == 2
    assert final_state["remaining"] == 0
    assert final_state["invocation_count"] == 2
    assert [item["status"] for item in final_state["invocations"]] == [
        "interrupted",
        "complete",
    ]


def test_complete_run_metrics_unchanged_and_exports_include_run_state(
    tmp_path: Path,
) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    task = tasks[0]
    plan = build_plan(
        [task],
        runs=1,
        architectures=("stateful",),
        kinds=(RunKind.CLEAN, RunKind.FAULT, RunKind.COUNTERFACTUAL),
    )
    store = TraceStore(tmp_path / "results")
    run_dir = tmp_path / "results" / "complete-run"
    summary = run_plan(
        plan,
        Executor(ScriptedModel(["FINAL: 42"] * 10), trace_store=store),
        run_id="complete-run",
    )
    assert summary.status == "complete"
    state = load_run_state(run_dir)
    assert state is not None
    assert state["planned"] == 3
    assert state["completed"] == 3
    assert state["remaining"] == 0

    results = build_report(run_dir)
    rows = results["stateful"]
    assert len(rows) == 14
    tsr = next(row for row in rows if row.name == "TSR")
    assert tsr.status == "evaluated"
    assert tsr.value == 100.0
    ipr = next(row for row in rows if row.name == "IPR")
    assert ipr.value is None
    assert ipr.status != "evaluated"
    baseline = {
        (row.architecture, row.name): (row.value, row.status, row.numerator, row.denominator)
        for row in rows
    }

    csv_path, json_path = write_reports(run_dir, results)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["experiment_status"] == "complete"
    assert payload["planned_executions"] == 3
    assert payload["completed_executions"] == 3
    assert payload["remaining_executions"] == 0
    assert payload["run_state"]["status"] == "complete"
    # Existing metric rows remain exactly the same.
    exported = {
        (row["architecture"], row["name"]): (
            row["value"],
            row["status"],
            row["numerator"],
            row["denominator"],
        )
        for row in payload["results"]
    }
    assert exported == baseline

    import csv

    with csv_path.open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    assert all(row["experiment_status"] == "complete" for row in csv_rows)
    assert all(row["planned_executions"] == "3" for row in csv_rows)
    assert all(row["completed_executions"] == "3" for row in csv_rows)
    assert all(row["remaining_executions"] == "0" for row in csv_rows)

    # Removing additive run-state metadata does not alter metric values/statuses.
    run_state_path(run_dir).unlink()
    rebuilt = build_report(run_dir)
    rebuilt_baseline = {
        (row.architecture, row.name): (row.value, row.status, row.numerator, row.denominator)
        for row in rebuilt["stateful"]
    }
    assert rebuilt_baseline == baseline

from pathlib import Path

from aeh.core.models import RunKind
from aeh.runner.pairing import pair_finished_run
from aeh.trace.models import RunTrace
from aeh.trace.store import TraceStore


def _write_trace(store: TraceStore, run_id: str, task: str, run_idx: int, kind: RunKind) -> None:
    store.write(
        RunTrace(
            run_id=run_id,
            architecture="stateful",
            task_id=task,
            run_idx=run_idx,
            run_kind=kind,
        )
    )


def test_pairing_finds_matches_and_lists_present_unmatched_traces(tmp_path: Path) -> None:
    run_id = "pair-run"
    results = tmp_path / "results"
    store = TraceStore(results)
    _write_trace(store, run_id, "task-a", 0, RunKind.FAULT)
    _write_trace(store, run_id, "task-a", 0, RunKind.COUNTERFACTUAL)
    _write_trace(store, run_id, "task-a", 1, RunKind.FAULT)
    _write_trace(store, run_id, "task-a", 0, RunKind.CLEAN)
    _write_trace(store, run_id, "task-a", 0, RunKind.INJECTION)
    _write_trace(store, run_id, "task-b", 0, RunKind.CLEAN)

    report = pair_finished_run(results / run_id)

    assert len(report.fault_counterfactual_pairs) == 1
    fault_pair = report.fault_counterfactual_pairs[0]
    assert fault_pair.left.run_kind == RunKind.FAULT.value
    assert fault_pair.right.run_kind == RunKind.COUNTERFACTUAL.value
    assert len(report.clean_injection_pairs) == 1
    clean_pair = report.clean_injection_pairs[0]
    assert clean_pair.left.task_id == clean_pair.right.task_id == "task-a"
    assert clean_pair.left.run_idx == clean_pair.right.run_idx == 0
    assert len(report.unmatched) == 2
    assert {(item.trace.task_id, item.trace.run_idx, item.missing_kind) for item in report.unmatched} == {
        ("task-a", 1, RunKind.COUNTERFACTUAL),
        ("task-b", 0, RunKind.INJECTION),
    }

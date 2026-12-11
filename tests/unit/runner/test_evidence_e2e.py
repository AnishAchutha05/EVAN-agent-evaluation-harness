import json
from pathlib import Path

from typer.testing import CliRunner

from aeh.architectures.ephemeral import EphemeralAgent
from aeh.architectures.hybrid import HybridAgent
from aeh.architectures.registry import ArchitectureRegistry
from aeh.architectures.stateful import StatefulAgent
from aeh.cli.app import app
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
runner = CliRunner()


def _build_registry() -> ArchitectureRegistry:
    reg = ArchitectureRegistry()
    reg.register("stateful", StatefulAgent)
    reg.register("ephemeral", EphemeralAgent)
    reg.register("hybrid", HybridAgent)
    return reg


def test_e2e_orchestrator_then_export_bundle(tmp_path: Path) -> None:
    tasks, _task_hash = load_tasks(TASK_FIXTURE)
    # tiny plan: 2 tasks, 1 run, 3 architectures, all kinds
    plan = build_plan(tasks[:2], runs=1, architectures=("stateful", "ephemeral", "hybrid"))
    store = TraceStore(tmp_path / "results")
    reg = _build_registry()

    # Scripted replies for every execution (3 archs * 2 tasks * 5 kinds = 30).
    # Use simple FINAL answers; some will differ across kinds naturally.
    replies = ["FINAL: 42"] * len(plan)
    model = ScriptedModel(replies)
    executor = Executor(model, trace_store=store)

    summary = run_plan(plan, executor, run_id="e2e-run", architecture_registry=reg)

    assert summary.planned_count == 30
    assert summary.completed_count == 30
    assert summary.failure_count == 0

    run_dir = tmp_path / "results" / "e2e-run"
    # evidence records were written by orchestrator (G1)
    attr_files = list((run_dir / "attribution").glob("*.json"))
    rec_files = list((run_dir / "recovery").glob("*.json"))
    # 2 tasks * 1 run * 3 archs = 6 fault/counterfactual pairs
    assert len(attr_files) == 6
    assert len(rec_files) == 6

    # export via CLI
    result = runner.invoke(app, ["export", str(run_dir)])
    assert result.exit_code == 0, result.stdout
    bundle_path = run_dir / "evidence_bundle.json"
    assert bundle_path.exists()

    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert bundle["schema_version"] == 1
    assert len(bundle["executions"]) == 30
    assert len(bundle["attribution_records"]) == 6
    assert len(bundle["recovery_records"]) == 6

    # no duplicate ids
    all_ids = (
        [e["exec_id"] for e in bundle["executions"]]
        + [f["id"] for f in bundle["detector_findings"]]
        + [r["id"] for r in bundle["attribution_records"]]
        + [r["id"] for r in bundle["recovery_records"]]
    )
    assert len(all_ids) == len(set(all_ids))

    # each execution has required fields
    for ex in bundle["executions"]:
        for key in ["exec_id", "arch", "task_id", "run_idx", "kind", "end_reason", "success", "tool_calls_complete"]:
            assert key in ex

def test_interrupt_export_builds_missing_unevaluable_records(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    # 1 task, 1 run, 1 arch, 5 kinds => order CLEAN, FAULT, COUNTERFACTUAL, INJECTION, PROBE
    plan = build_plan(tasks[:1], runs=1, architectures=("stateful",))
    store = TraceStore(tmp_path / "results")
    reg = ArchitectureRegistry()
    reg.register("stateful", StatefulAgent)

    # Run only first 2 executions (CLEAN, FAULT) then stop cleanly.
    model = ScriptedModel(["FINAL: 42"] * 10)
    executor = Executor(model, trace_store=store)
    summary = run_plan(plan, executor, run_id="partial-run", architecture_registry=reg, max_new_executions=2)

    assert summary.completed_count == 2
    assert summary.stopped_early is True

    run_dir = tmp_path / "results" / "partial-run"
    # No counterfactual trace exists => orchestrator wrote unevaluable for unmatched FAULT.
    # But also ensure export rebuilds/keeps them.
    result = runner.invoke(app, ["export", str(run_dir)])
    assert result.exit_code == 0, result.stdout

    bundle = json.loads((run_dir / "evidence_bundle.json").read_text(encoding="utf-8"))
    # FAULT exists but COUNTERFACTUAL missing => one unevaluable pair record.
    assert len(bundle["attribution_records"]) == 1
    assert len(bundle["recovery_records"]) == 1
    attr = bundle["attribution_records"][0]
    rec = bundle["recovery_records"][0]
    assert attr["status"] == "unevaluable"
    assert "missing" in (attr["note"] or "").lower()
    assert rec["status"] == "unevaluable"
    assert "missing" in (rec["note"] or "").lower()

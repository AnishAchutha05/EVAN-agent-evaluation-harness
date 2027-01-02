from pathlib import Path

from aeh.architectures.base import Message
from aeh.architectures.registry import ArchitectureRegistry
from aeh.architectures.stateful import StatefulAgent
from aeh.core.models import RunKind
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import RunSpec
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def test_orchestrator_skips_existing_trace_on_resume(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = [RunSpec(tasks[0], 0, "stateful", RunKind.CLEAN)]
    store = TraceStore(tmp_path / "results")
    registry = ArchitectureRegistry()
    registry.register("stateful", StatefulAgent)
    first_executor = Executor(ScriptedModel(["FINAL: 42"]), trace_store=store)
    run_plan(plan, first_executor, run_id="resume-run", architecture_registry=registry)

    idle_model = ScriptedModel([])
    summary = run_plan(
        plan,
        Executor(idle_model, trace_store=store),
        run_id="resume-run",
        architecture_registry=registry,
    )

    assert summary.planned_count == 1
    assert summary.skipped_count == 1
    assert summary.completed_count == 1
    assert summary.end_reason_counts == {"final": 1}
    assert idle_model.calls == []


def test_architecture_exception_is_contained_and_next_execution_runs(tmp_path: Path) -> None:
    class BrokenAgent(StatefulAgent):
        architecture_name = "broken"

        def build_messages(self, step: int) -> list[Message]:
            raise RuntimeError("isolated architecture failure")

    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = [
        RunSpec(tasks[0], 0, "broken", RunKind.CLEAN),
        RunSpec(tasks[0], 0, "stateful", RunKind.CLEAN),
    ]
    registry = ArchitectureRegistry()
    registry.register("broken", BrokenAgent)
    registry.register("stateful", StatefulAgent)
    model = ScriptedModel(["FINAL: 42"])
    progress: list[tuple[int, str]] = []

    summary = run_plan(
        plan,
        Executor(model, trace_store=TraceStore(tmp_path / "results")),
        run_id="isolated-run",
        architecture_registry=registry,
        progress_callback=lambda index, total, spec, trace: progress.append(
            (index, trace.end_reason if trace else "error")
        ),
    )

    assert [trace.end_reason for trace in summary.traces] == ["crashed", "final"]
    assert summary.end_reason_counts == {"crashed": 1, "final": 1}
    assert len(model.calls) == 1
    assert progress == [(1, "crashed"), (2, "final")]


def test_orchestrator_creates_a_fresh_agent_for_every_execution(tmp_path: Path) -> None:
    class CountingAgent(StatefulAgent):
        architecture_name = "counting"
        created = 0

        def __init__(self) -> None:
            super().__init__()
            type(self).created += 1

    tasks, _ = load_tasks(TASK_FIXTURE)
    registry = ArchitectureRegistry()
    registry.register("counting", CountingAgent)
    plan = [
        RunSpec(tasks[0], index, "counting", RunKind.CLEAN)
        for index in range(2)
    ]

    summary = run_plan(
        plan,
        Executor(ScriptedModel(["FINAL: 42", "FINAL: 42"]), trace_store=TraceStore(tmp_path)),
        run_id="fresh-agent-run",
        architecture_registry=registry,
    )

    assert CountingAgent.created == 2
    assert summary.completed_count == 2


def test_resume_archives_missing_counterpart_evidence_after_pair_finishes(tmp_path):
    import json

    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = [RunSpec(tasks[0], 0, "stateful", kind)
            for kind in (RunKind.FAULT, RunKind.COUNTERFACTUAL)]
    executor = Executor(ScriptedModel(["FINAL: 42", "FINAL: 42"]),
                        trace_store=TraceStore(tmp_path))
    run_id = "partial-resume"
    first = run_plan(plan, executor, run_id=run_id, max_new_executions=1)
    assert first.stopped_early
    root = tmp_path / run_id
    for label in ("attribution", "recovery"):
        files = list((root / label).glob("*.json"))
        assert len(files) == 1
        assert json.loads(files[0].read_text())["status"] == "unevaluable"
    resumed = run_plan(plan, executor, run_id=run_id)
    assert resumed.skipped_count == 1
    assert not resumed.errors
    for label in ("attribution", "recovery"):
        files = list((root / label).glob("*.json"))
        assert len(files) == 1
        record = json.loads(files[0].read_text())
        assert record["fault_execution_id"] and record["counterfactual_execution_id"]
        assert len(list((root / label / "superseded").glob("*.json"))) == 1
    run_plan(plan, executor, run_id=run_id)
    for label in ("attribution", "recovery"):
        assert len(list((root / label).glob("*.json"))) == 1

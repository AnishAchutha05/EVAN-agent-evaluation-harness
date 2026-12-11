from pathlib import Path

from aeh.architectures.stateful import StatefulAgent
from aeh.core.models import RunKind
from aeh.runner.events import ExecutionFinished, ExecutionStarted, StepCompleted
from aeh.runner.executor import Executor
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def test_executor_emits_events_when_hook_provided(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    store = TraceStore(tmp_path / "results")
    events = []
    ex = Executor(ScriptedModel(["FINAL: 42"]), trace_store=store, on_event=events.append)
    trace = ex.execute(tasks[0], StatefulAgent(), run_id="r1", run_idx=0, run_kind=RunKind.CLEAN)

    assert trace.end_reason == "final"
    assert any(isinstance(e, ExecutionStarted) for e in events)
    assert any(isinstance(e, StepCompleted) for e in events)
    assert any(isinstance(e, ExecutionFinished) for e in events)
    assert events[0].execution_id == trace.execution_id


def test_executor_without_hook_behaves_same(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    store = TraceStore(tmp_path / "results")
    ex = Executor(ScriptedModel(["FINAL: 42"]), trace_store=store)
    trace = ex.execute(tasks[0], StatefulAgent(), run_id="r1", run_idx=0, run_kind=RunKind.CLEAN)
    assert trace.end_reason == "final"
    assert trace.final_answer == "42"

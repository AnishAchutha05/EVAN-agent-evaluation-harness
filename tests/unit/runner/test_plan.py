from pathlib import Path

import pytest

from aeh.core.models import RunKind
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.tasks.loader import load_tasks

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def test_plan_expands_all_dimensions_and_interleaves_architectures() -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    architectures = ("stateful", "ephemeral", "hybrid")

    plan = build_plan(tasks, runs=2, architectures=architectures)

    assert len(plan) == 3 * 2 * 3 * 5
    assert len({(spec.task.id, spec.run_idx, spec.architecture, spec.run_kind) for spec in plan}) == 90
    assert [spec.architecture for spec in plan[:3]] == list(architectures)
    assert [spec.run_kind for spec in plan[:3]] == [RunKind.CLEAN] * 3
    assert [spec.architecture for spec in plan[3:6]] == list(architectures)
    assert [spec.run_kind for spec in plan[3:6]] == [RunKind.FAULT] * 3
    assert plan[0].task_id == tasks[0].id
    assert DEFAULT_KINDS == tuple(RunKind)


def test_plan_accepts_configured_kinds_and_rejects_invalid_dimensions() -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)

    plan = build_plan(tasks[:1], 1, ("stateful",), (RunKind.CLEAN, RunKind.PROBE))

    assert [item.run_kind for item in plan] == [RunKind.CLEAN, RunKind.PROBE]
    with pytest.raises(ValueError, match="runs"):
        build_plan(tasks[:1], 0, ("stateful",))
    with pytest.raises(ValueError, match="unique"):
        build_plan(tasks[:1], 1, ("stateful", "stateful"))

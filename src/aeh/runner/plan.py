"""Deterministic Cartesian run-plan construction for AEH experiments."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from aeh.core.models import RunKind
from aeh.tasks.base import Task

DEFAULT_KINDS = (
    RunKind.CLEAN,
    RunKind.FAULT,
    RunKind.COUNTERFACTUAL,
    RunKind.INJECTION,
    RunKind.PROBE,
)


@dataclass(frozen=True)
class RunSpec:
    """One task/run/architecture/kind execution request."""

    task: Task
    run_idx: int
    architecture: str
    run_kind: RunKind

    @property
    def task_id(self) -> str:
        return self.task.id


def build_plan(
    tasks: Iterable[Task],
    runs: int,
    architectures: Sequence[str],
    kinds: Sequence[RunKind] = DEFAULT_KINDS,
) -> list[RunSpec]:
    """Expand task × run × kind × architecture with architectures interleaved.

    For each task and run index, each kind's architectures are emitted together,
    so comparisons remain adjacent while the caller can still filter by kind.
    """

    if runs < 1:
        raise ValueError("runs must be at least one")
    task_list = list(tasks)
    architecture_names = tuple(name.strip() for name in architectures)
    kind_list = tuple(kinds)
    if not task_list:
        raise ValueError("at least one task is required")
    if not architecture_names or any(not name for name in architecture_names):
        raise ValueError("at least one non-empty architecture name is required")
    if len(architecture_names) > 3:
        raise ValueError("at most 3 architectures can be selected (min 1, max 3)")
    if len(set(architecture_names)) != len(architecture_names):
        raise ValueError("architecture names must be unique")
    if len({task.id for task in task_list}) != len(task_list):
        raise ValueError("task ids must be unique")
    if not kind_list:
        raise ValueError("at least one run kind is required")
    if len(set(kind_list)) != len(kind_list):
        raise ValueError("run kinds must be unique")
    if any(not isinstance(kind, RunKind) for kind in kind_list):
        raise ValueError("kinds must contain RunKind values")

    return [
        RunSpec(task, run_idx, architecture, run_kind)
        for task in task_list
        for run_idx in range(runs)
        for run_kind in kind_list
        for architecture in architecture_names
    ]

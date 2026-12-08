from dataclasses import replace
from pathlib import Path

from aeh.tasks.equivalence import are_equivalent
from aeh.tasks.loader import load_tasks

TASKS, _ = load_tasks(Path(__file__).parents[2] / "fixtures" / "tasks.json")


def test_normalized_and_contains_answers_compare_by_task_rule() -> None:
    normalized_task = replace(TASKS[2], ground_truth=replace(TASKS[2].ground_truth, expected_state={}))
    assert are_equivalent(normalized_task, " APPROVED ", "approved")
    assert not are_equivalent(normalized_task, "approved", "rejected")
    assert are_equivalent(TASKS[1], "North office is open 09:00 to 17:00", "09:00 to 17:00")


def test_numeric_equivalence_uses_task_tolerance() -> None:
    assert are_equivalent(TASKS[0], "42", "42.0")
    assert not are_equivalent(TASKS[0], "42", "42.01")
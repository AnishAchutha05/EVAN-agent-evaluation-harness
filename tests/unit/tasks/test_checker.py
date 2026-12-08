from pathlib import Path

from aeh.tasks.checker import task_success
from aeh.tasks.loader import load_tasks

TASKS, _ = load_tasks(Path(__file__).parents[2] / "fixtures" / "tasks.json")


def test_missing_final_answer_is_not_evaluable() -> None:
    assert task_success(TASKS[0], None, TASKS[0].world) is None


def test_numeric_and_contains_ground_truth_rules() -> None:
    assert task_success(TASKS[0], "42.0", TASKS[0].world) is True
    assert task_success(TASKS[1], "Open 09:00 to 17:00 Monday through Friday.", TASKS[1].world) is True
    assert task_success(TASKS[0], "43", TASKS[0].world) is False


def test_expected_record_state_is_checked_as_a_subset() -> None:
    task = TASKS[2]
    world = {"records": {"R-17": {"owner": "Mina", "status": "approved"}}}

    assert task_success(task, "APPROVED", world) is True
    world["records"]["R-17"]["status"] = "pending"
    assert task_success(task, "approved", world) is False
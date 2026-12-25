from pathlib import Path

from aeh.runner.scripted_fake import scripted_responses_for_tasks
from aeh.tasks.loader import load_tasks

PILOT = Path(__file__).parents[3] / "configs" / "tasks" / "pilot_tasks.json"


def test_scripted_responder_replays_task_solution() -> None:
    tasks, _ = load_tasks(PILOT, seed=42)
    task = next(task for task in tasks if task.id == "t01")
    responder = scripted_responses_for_tasks(tasks)
    system = {"role": "system", "content": task.system_prompt}
    user = {"role": "user", "content": task.user_goal}

    assert responder([system, user]) == 'ACTION: record_read {"record_id": "Q-1"}'
    assert responder(
        [system, user, {"role": "assistant", "content": "step1"}, {"role": "tool", "content": "obs"}]
    ) == 'ACTION: record_read {"record_id": "Q-2"}'


def test_scripted_responder_falls_back_to_ground_truth() -> None:
    tasks, _ = load_tasks(PILOT, seed=42)
    task = next(task for task in tasks if task.id == "t01")
    task_without_solution = task.__class__(
        **{**task.__dict__, "id": "unknown-task"}
    )
    responder = scripted_responses_for_tasks([task_without_solution])
    reply = responder(
        [
            {"role": "system", "content": task.system_prompt},
            {"role": "user", "content": task.user_goal},
        ]
    )
    assert reply == f"FINAL: {task.ground_truth.final_answer}"

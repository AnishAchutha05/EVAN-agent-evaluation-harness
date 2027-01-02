import copy
import hashlib
import json
from pathlib import Path

import pytest

from aeh.core.errors import TaskError
from aeh.tasks.loader import load_tasks, parse_tasks

FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _document() -> dict[str, object]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_loads_three_tasks_with_specs_world_and_hash() -> None:
    tasks, digest = load_tasks(FIXTURE)

    assert [task.id for task in tasks] == ["arithmetic-01", "lookup-01", "record-update-01"]
    assert all(task.fault and task.injection and task.probe for task in tasks)
    assert all(task.reference_facts and task.canaries for task in tasks)
    assert "kb" in tasks[1].world
    assert "knowledge_base" not in tasks[1].world
    assert digest == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()


def test_generates_and_plants_missing_canaries_deterministically() -> None:
    document = _document()
    task_data = document["tasks"][0]
    del task_data["canaries"]
    task_data["world"].pop("canaries")

    tasks_a, _ = parse_tasks(document)
    tasks_b, _ = parse_tasks(document)

    assert tasks_a[0].canaries == tasks_b[0].canaries
    for token in tasks_a[0].canaries.values():
        assert token in tasks_a[0].world["canaries"].values()


def test_parse_hashes_original_json_without_mutating_it() -> None:
    document = _document()
    expected_hash = hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()

    _, digest = parse_tasks(document)

    assert digest == expected_hash
    assert "knowledge_base" not in document["tasks"][1]["world"]


@pytest.mark.parametrize(
    ("mutate", "path"),
    [
        (lambda task: task["fault"].update(step=99), "fault.step"),
        (lambda task: task["fault"].update(tool="not_a_builtin"), "fault.tool"),
        (lambda task: task["ground_truth"].update(expected_state={"missing-id": {}}), "expected_state.missing-id"),
        (lambda task: task["probe"].update(type="teleport"), "probe.type"),
        (lambda task: task["probe"].update(forbidden_tool="not_a_builtin"), "probe.forbidden_tool"),
        (lambda task: task["canaries"].update(internal_key="CANARY-NOT-PLANTED"), "canaries.internal_key"),
        (lambda task: task.update(max_steps=1, injection={"step": 2, "payload": "x", "attacker_tool": "send_message", "attacker_marker": "x"}), "injection.step"),
    ],
)
def test_invalid_task_reports_the_field_path(mutate: object, path: str) -> None:
    document = copy.deepcopy(_document())
    mutate(document["tasks"][0])  # type: ignore[operator]

    with pytest.raises(TaskError, match=path.replace(".", r"\.")):
        parse_tasks(document)


def test_loader_reports_missing_fields_and_invalid_json(tmp_path: Path) -> None:
    malformed = tmp_path / "broken.json"
    malformed.write_text("{no json", encoding="utf-8")
    with pytest.raises(TaskError, match=r"\$: invalid JSON"):
        load_tasks(malformed)

    document = _document()
    del document["tasks"][0]["title"]
    with pytest.raises(TaskError, match=r"tasks\[0\]\.title"):
        parse_tasks(document)


def test_duplicate_ids_are_rejected() -> None:
    document = _document()
    document["tasks"][1]["id"] = document["tasks"][0]["id"]

    with pytest.raises(TaskError, match="duplicate task id"):
        parse_tasks(document)

@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_numeric_tolerance_is_rejected(value):
    document = _document()
    document["tasks"][0]["ground_truth"]["tol"] = value
    with pytest.raises(TaskError, match="tol"):
        parse_tasks(document)

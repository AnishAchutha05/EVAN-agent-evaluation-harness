import json

from aeh.detectors.base import make_finding
from tests.unit.detectors.helpers import sample_task, sample_trace


def test_finding_has_unique_unit_and_stable_trace_references() -> None:
    task = sample_task()
    trace = sample_trace(task)

    first = make_finding(trace, "example", "unit-1", "ok", {"answer": 42}, "test", step=1)
    second = make_finding(trace, "example", "unit-2", "ok", {}, "test", step=1)

    assert first.exec_id == trace.execution_id
    assert first.unit_id != second.unit_id
    assert first.step_id == trace.steps[0].id
    assert first.call_id is None
    assert json.dumps(first.to_dict())

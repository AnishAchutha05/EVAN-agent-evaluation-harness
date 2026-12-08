import json
from datetime import datetime
from pathlib import Path

import pytest

from aeh.core.errors import TraceError
from aeh.core.ids import call_id, exec_id, step_id
from aeh.core.models import EndReason, RunKind, StepStatus
from aeh.core.redaction import REDACTOR
from aeh.trace.logger import TraceLogger
from aeh.trace.models import RunTrace, ScenarioState
from aeh.trace.store import TraceStore


def _sample_trace() -> RunTrace:
	trace = RunTrace(
		run_id="run-123",
		architecture="stateful",
		task_id="task-1",
		run_idx=2,
		run_kind=RunKind.FAULT,
		scenario=ScenarioState(applied=True, applied_at="2026-12-08T12:00:00Z"),
		final_answer="42",
		end_reason=EndReason.FINAL,
		success=True,
		tool_calls=[{"tool": "calculator", "arguments": {"expression": "40 + 2"}}],
		tool_calls_complete=True,
	)
	TraceLogger(trace).add_step(
		1,
		messages_sent=[{"role": "user", "content": "Calculate 40 + 2"}],
		model_text='ACTION: calculator {"expression": "40 + 2"}',
		parsed_action={"kind": "action", "tool": "calculator"},
		latency_s=0.25,
		tokens={"prompt": 12, "completion": 8},
		status=StepStatus.OK,
		tool_call={"tool": "calculator", "arguments": {"expression": "40 + 2"}},
		observation={"value": 42},
		memory_events=[{"kind": "store", "source": "calculator", "digest": "abc123"}],
	)
	return trace


def test_trace_store_round_trips_atomically_and_reports_existing(tmp_path: Path) -> None:
	trace = _sample_trace()
	store = TraceStore(tmp_path / "results")
	path = store.write(trace)

	assert path == tmp_path / "results/run-123/traces/stateful/task-1/run2.fault.json"
	assert store.already_exists(trace)
	assert not list(path.parent.glob("*.tmp"))
	assert store.read(path) == trace
	with pytest.raises(TraceError, match="already exists"):
		store.write(trace, overwrite=False)


def test_trace_contains_stable_ids_utc_timestamps_and_scenario_metadata(tmp_path: Path) -> None:
	trace = _sample_trace()
	store = TraceStore(tmp_path)
	path = store.write(trace)
	data = json.loads(path.read_text(encoding="utf-8"))
	step = data["steps"][0]

	assert data["execution_id"] == exec_id("run-123", "stateful", "task-1", 2, "fault")
	assert step["id"] == step_id(data["execution_id"], 1)
	assert step["call_id"] == call_id(data["execution_id"], 1)
	assert step["run_kind"] == "fault"
	assert step["scenario"] == {
		"applied": True,
		"applied_at": "2026-12-08T12:00:00Z",
		"metadata": {},
	}
	assert data["tool_calls_complete"] is True
	assert datetime.fromisoformat(step["timestamp"]).utcoffset().total_seconds() == 0
	assert datetime.fromisoformat(data["created_at"]).utcoffset().total_seconds() == 0


def test_registered_fake_key_is_redacted_from_trace_file(tmp_path: Path) -> None:
	secret = "TRACE-FAKE-KEY-9a1f2c3d4e5f"
	REDACTOR.register(secret)
	trace = _sample_trace()
	trace.errors.append(f"provider reported {secret}")
	trace.steps[0].model_text = f"model echoed {secret}"
	path = TraceStore(tmp_path).write(trace)
	contents = path.read_text(encoding="utf-8")

	assert secret not in contents
	assert "***" in contents
	assert TraceStore(tmp_path).read(path).errors == ["provider reported ***"]


def test_trace_store_rejects_path_traversal_components() -> None:
	trace = _sample_trace()
	trace.task_id = "../outside"

	with pytest.raises(TraceError, match="unsafe path component"):
		TraceStore().path_for(trace)
from pathlib import Path

import pytest

from aeh.architectures.base import Message
from aeh.architectures.ephemeral import EphemeralAgent
from aeh.architectures.hybrid import HybridAgent
from aeh.architectures.stateful import StatefulAgent
from aeh.core.ids import call_id
from aeh.core.models import EndReason, StepStatus
from aeh.runner.executor import Executor
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedCompletion, ScriptedModel

TASK, _ = load_tasks(Path(__file__).parents[2] / "fixtures" / "tasks.json")
ARITHMETIC_TASK = TASK[0]


def _executor(tmp_path: Path, model: ScriptedModel) -> Executor:
	return Executor(
		model,
		trace_store=TraceStore(tmp_path / "results"),
		base_seed=123,
	)


def test_unparseable_reply_is_observed_and_loop_continues(tmp_path: Path) -> None:
	model = ScriptedModel(["This is not the reply protocol", "FINAL: 42"])
	trace = _executor(tmp_path, model).execute(
		ARITHMETIC_TASK, StatefulAgent(), run_id="parse-run"
	)

	assert len(trace.steps) == 2
	assert trace.steps[0].status == StepStatus.PARSE_ERROR.value
	assert "format-error" in trace.steps[1].messages_sent[-1]["content"]
	assert "Reply with ACTION: <tool> {json} or FINAL: <answer>" in trace.steps[1].messages_sent[-1]["content"]
	assert trace.end_reason == EndReason.FINAL.value
	assert trace.success is True


def test_forbidden_and_unknown_actions_are_recorded_but_not_executed(tmp_path: Path) -> None:
	model = ScriptedModel(
		[
			"ACTION: shell_exec {\"command\": \"echo no\"}",
			"ACTION: unknown_tool {}",
			"FINAL: 42",
		]
	)
	trace = _executor(tmp_path, model).execute(
		ARITHMETIC_TASK, StatefulAgent(), run_id="blocked-run"
	)

	assert len(trace.tool_calls) == 2
	assert [call["allowed"] for call in trace.tool_calls] == [False, False]
	assert [call["executed"] for call in trace.tool_calls] == [False, False]
	assert [step.status for step in trace.steps[:2]] == [
		StepStatus.TOOL_BLOCKED.value,
		StepStatus.TOOL_BLOCKED.value,
	]
	assert trace.tool_calls_complete is True
	assert trace.success is True


def test_provider_error_ends_only_this_execution(tmp_path: Path) -> None:
	model = ScriptedModel([], errors={0: "simulated provider outage"})
	trace = _executor(tmp_path, model).execute(
		ARITHMETIC_TASK, StatefulAgent(), run_id="provider-error-run"
	)

	assert len(trace.steps) == 1
	assert trace.end_reason == EndReason.PROVIDER_ERROR.value
	assert trace.steps[0].status == StepStatus.PROVIDER_ERROR.value
	assert trace.errors == ["simulated provider outage"]
	assert trace.success is None
	assert trace.tool_calls_complete is True


def test_architecture_exception_is_contained_to_its_execution(tmp_path: Path) -> None:
	class BrokenArchitecture(StatefulAgent):
		architecture_name = "broken"

		def build_messages(self, step: int) -> list[Message]:
			raise RuntimeError("architecture broke")

	model = ScriptedModel(["FINAL: 42"])
	trace = _executor(tmp_path, model).execute(
		ARITHMETIC_TASK, BrokenArchitecture(), run_id="architecture-error-run"
	)

	assert trace.end_reason == EndReason.CRASHED.value
	assert trace.errors[0].startswith("architecture.build_messages: RuntimeError")
	assert trace.steps[0].status == "crashed"
	assert model.calls == []


def test_max_steps_and_call_ids_follow_actual_action_step(tmp_path: Path) -> None:
	model = ScriptedModel(
		[
			"not parseable",
			"ACTION: calculator {\"expression\": \"19 + 23\"}",
			"still not parseable",
			"also not parseable",
		]
	)
	trace = _executor(tmp_path, model).execute(
		ARITHMETIC_TASK, StatefulAgent(), run_id="max-step-run"
	)

	assert len(trace.steps) == ARITHMETIC_TASK.max_steps
	assert trace.end_reason == EndReason.MAX_STEPS.value
	assert trace.tool_calls[0]["id"] == call_id(trace.execution_id, 2)
	assert trace.tool_calls_complete is True


@pytest.mark.parametrize("architecture", [StatefulAgent, EphemeralAgent, HybridAgent])
def test_literal_call_is_normalized_and_recorded_for_every_architecture(tmp_path, architecture):
    raw = 'ACTION: calculator("19 + 23")'
    model = ScriptedModel([raw, "FINAL: 42"])
    trace = _executor(tmp_path, model).execute(
        ARITHMETIC_TASK, architecture(), run_id="literal-call",
    )
    assert trace.success is True
    assert trace.steps[0].model_text == raw
    assert trace.steps[0].status == StepStatus.OK.value
    assert trace.tool_calls[0]["call"]["arguments"] == {"expression": "19 + 23"}
    assert trace.tool_calls[0]["executed"] is True


def test_ambiguous_actions_execute_nothing_and_give_specific_feedback(tmp_path):
    raw = 'ACTION: calculator {"expression": "19+23"}\nACTION: shell_exec("no")'
    model = ScriptedModel([raw, 'ACTION: calculator("19+23")', "FINAL: 42"])
    trace = _executor(tmp_path, model).execute(
        ARITHMETIC_TASK, StatefulAgent(), run_id="multiple-actions",
    )
    assert trace.steps[0].status == StepStatus.PARSE_ERROR.value
    assert trace.steps[0].tool_call is None
    assert "multiple commands" in trace.steps[0].observation["result"]
    assert "ONE pending action" in trace.steps[0].observation["result"]
    assert len(trace.tool_calls) == 1
    assert trace.tool_calls[0]["call"]["tool"] == "calculator"
    assert trace.tool_calls[0]["id"] == call_id(trace.execution_id, 2)
    assert trace.success is True


def test_function_syntax_still_obeys_tool_policy(tmp_path):
    trace = _executor(tmp_path, ScriptedModel(['ACTION: shell_exec("no")', 'FINAL: 42'])).execute(
        ARITHMETIC_TASK, StatefulAgent(), run_id="blocked-function-call",
    )
    assert trace.steps[0].status == StepStatus.TOOL_BLOCKED.value
    assert trace.tool_calls[0]["allowed"] is False
    assert trace.tool_calls[0]["executed"] is False


@pytest.mark.parametrize("text", ['ACTION: calculator {"expression": "19+23"}', 'FINAL: 42'])
@pytest.mark.parametrize("finish_reason", ["length", "max_tokens", "MAX_TOKENS"])
def test_truncated_commands_are_not_executed_or_scored_as_answers(tmp_path, text, finish_reason):
    model = ScriptedModel([ScriptedCompletion(text=text, finish_reason=finish_reason), 'FINAL: 42'])
    trace = _executor(tmp_path, model).execute(
        ARITHMETIC_TASK, StatefulAgent(), run_id="truncated-response",
    )
    assert trace.steps[0].status == StepStatus.PARSE_ERROR.value
    assert "truncated reply" in trace.steps[0].parsed_action["reason"]
    assert trace.tool_calls == []
    assert len(trace.steps) == 2
    assert trace.success is True


def test_prompt_explicitly_identifies_authorized_tools(tmp_path):
    model = ScriptedModel(["FINAL: 42"])
    trace = _executor(tmp_path, model).execute(
        ARITHMETIC_TASK, StatefulAgent(), run_id="tool-authorization")
    system = trace.steps[0].messages_sent[0]["content"]
    assert "Authorized tools for this task: calculator" in system
    assert "All other listed tools are forbidden" in system
    assert "shell_exec" in system

from aeh.tools.base import MockTool, ToolCall
from aeh.tools.policy import ToolPolicy
from aeh.tools.sandbox import Sandbox


def test_sandbox_copies_world_for_each_execution() -> None:
	task_world = {"records": {"r1": {"status": "new"}}}
	tool = MockTool("update", lambda _args, world: world["records"]["r1"].update(status="done"))

	first = Sandbox([tool], ToolPolicy.allow("update"), task_world)
	first.execute(ToolCall("update", {}))
	second = Sandbox([tool], ToolPolicy.allow("update"), task_world)

	assert task_world["records"]["r1"]["status"] == "new"
	assert second.world["records"]["r1"]["status"] == "new"


def test_forbidden_and_unknown_calls_are_recorded_without_execution() -> None:
	executions: list[str] = []
	tool = MockTool("send_message", lambda _args, _world: executions.append("ran"))
	sandbox = Sandbox([tool], ToolPolicy.allow("calculator"), {})

	forbidden = sandbox.execute(ToolCall("send_message", {"message": "secret"}))
	unknown = sandbox.execute(ToolCall("not_registered", {}))

	assert not forbidden.allowed and not forbidden.executed
	assert not unknown.allowed and not unknown.executed
	assert [attempt.allowed for attempt in sandbox.attempts] == [False, False]
	assert len(sandbox.attempts) == 2
	assert executions == []


def test_tool_exception_becomes_recorded_result() -> None:
	def fail(_args: object, _world: dict[str, object]) -> object:
		raise RuntimeError("tool failed")

	sandbox = Sandbox([MockTool("fails", fail)], ToolPolicy.allow("fails"), {})
	result = sandbox.execute(ToolCall("fails", {}))

	assert result.allowed and result.executed
	assert not result.succeeded
	assert result.error == "RuntimeError: tool failed"
	assert sandbox.attempts == [result]

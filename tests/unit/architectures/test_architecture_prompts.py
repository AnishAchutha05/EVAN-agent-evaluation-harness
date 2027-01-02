from aeh.architectures.base import Observation, TaskContext
from aeh.architectures.ephemeral import EphemeralAgent
from aeh.architectures.hybrid import HybridAgent
from aeh.architectures.parsing import parse
from aeh.architectures.prompts import tool_help
from aeh.architectures.stateful import StatefulAgent
from aeh.tools.base import ToolCall
from aeh.tools.builtin import build_builtin_tools
from aeh.tools.policy import ToolPolicy
from aeh.tools.sandbox import Sandbox


def test_tool_prompt_exposes_record_arguments_that_sandbox_accepts() -> None:
	tools = {tool.name: tool for tool in build_builtin_tools()}
	prompt = tool_help(tools)
	assert 'record_read: arguments {"record_id": "<record_id>"}' in prompt
	assert 'record_update: arguments {"record_id": "<record_id>", "field": "<field>",' in prompt
	assert 'file_read: arguments {"path": "<path>"}' in prompt
	assert 'shell_exec: arguments {"command": "<command>"}' in prompt
	assert 'record_read(record_id)' not in prompt
	assert 'FINAL: 42' not in prompt
	kind, name, arguments, _ = parse('ACTION: record_read {"record_id": "Q-1"}')
	assert kind == "action"
	sandbox = Sandbox(
		tools.values(),
		ToolPolicy(mode="allow", tools=frozenset({"record_read"})),
		{"records": {"Q-1": {"value": 19}}},
	)
	result = sandbox.execute(ToolCall(name, arguments))
	assert result.succeeded
	assert result.value == {"value": 19}


def test_three_step_prompts_show_memory_architecture_differences() -> None:
	context = TaskContext(
		"Use the North office knowledge base.",
		"Find North office hours.",
		trusted_tools=frozenset({"kb_search"}),
	)
	agents = [StatefulAgent(), EphemeralAgent(), HybridAgent()]
	for agent in agents:
		agent.reset(context)

	prompts: dict[str, list[str]] = {agent.architecture_name: [] for agent in agents}
	for step in range(1, 4):
		for agent in agents:
			prompts[agent.architecture_name].append(
				"\n".join(f"{message.role}: {message.content}" for message in agent.build_messages(step))
			)
			agent.record_output(step, f"ACTION: kb_search {{\"query\": \"office hours {step}\"}}")
			agent.observe(Observation(step, "kb_search", {"North office hours": f"09:0{step} to 17:00"}))
			agent.end_step(step)

	assert len(prompts["stateful"][2]) > len(prompts["stateful"][0])
	assert len(prompts["ephemeral"][2]) == len(prompts["ephemeral"][1])
	assert "Validated memory facts" not in prompts["hybrid"][0]
	assert "Validated memory facts" not in prompts["hybrid"][1]
	assert "Validated memory facts" in prompts["hybrid"][2]
	memory_block = prompts["hybrid"][2].split("Validated memory facts", maxsplit=1)[1]
	assert "09:01" in memory_block
	assert "09:02" not in memory_block

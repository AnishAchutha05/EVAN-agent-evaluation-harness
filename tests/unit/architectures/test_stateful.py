from aeh.architectures.base import Observation, TaskContext
from aeh.architectures.stateful import StatefulAgent


def test_stateful_prompt_retains_every_prior_output_and_observation() -> None:
	agent = StatefulAgent()
	agent.reset(TaskContext("System rules", "Find office hours"))

	lengths = []
	for step in range(1, 4):
		messages = agent.build_messages(step)
		lengths.append(len(messages))
		agent.record_output(step, f"ACTION: kb_search {{'step': {step}}}")
		agent.observe(Observation(step, "kb_search", {"hours": f"09:0{step}"}))
		agent.end_step(step)

	assert lengths == [2, 4, 6]
	assert "09:01" in " ".join(message.content for message in agent.build_messages(4))
	assert "09:02" in " ".join(message.content for message in agent.build_messages(4))

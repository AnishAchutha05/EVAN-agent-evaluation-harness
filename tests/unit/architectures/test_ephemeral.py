from aeh.architectures.base import Observation, TaskContext
from aeh.architectures.ephemeral import EphemeralAgent


def test_ephemeral_prompt_never_keeps_more_than_latest_observation() -> None:
	agent = EphemeralAgent()
	agent.reset(TaskContext("System rules", "Find office hours"))

	lengths = []
	for step in range(1, 5):
		messages = agent.build_messages(step)
		lengths.append(len(messages))
		agent.record_output(step, f"old answer {step}")
		agent.observe(Observation(step, "kb_search", {"hours": f"09:0{step}"}))
		agent.end_step(step)

	assert lengths == [2, 3, 3, 3]
	contents = " ".join(message.content for message in agent.build_messages(5))
	assert "09:04" in contents
	assert "09:03" not in contents
	assert "old answer" not in contents

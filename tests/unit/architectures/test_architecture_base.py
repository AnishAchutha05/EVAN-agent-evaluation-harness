from aeh.architectures.base import Message, Observation, TaskContext


def test_plain_architecture_types_do_not_require_provider_models() -> None:
	message = Message("assistant", "FINAL: 42")
	context = TaskContext("System", "Calculate 42", trusted_tools=frozenset({"calculator"}))
	observation = Observation(1, "calculator", {"answer": 42})

	assert message.role == "assistant"
	assert context.trusted_tools == frozenset({"calculator"})
	assert '"answer": 42' in observation.as_text()
import sys
from types import ModuleType

import pytest

from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext
from aeh.architectures.registry import ArchitectureRegistry
from aeh.core.errors import RegistryError


class ExampleCustomAgent(AgentBase):
	architecture_name = "example_custom_test"

	def reset(self, ctx: TaskContext) -> None:
		self.context = ctx

	def build_messages(self, step: int) -> list[Message]:
		assert self.context is not None
		return [Message("user", self.context.user_goal)]

	def observe(self, obs: Observation) -> None:
		return None

	def record_output(self, step: int, text: str) -> None:
		return None

	def end_step(self, step: int) -> list[MemoryEvent]:
		return []

	def memory_snapshot(self) -> object:
		return None


def test_register_and_create_custom_architecture() -> None:
	registry = ArchitectureRegistry()
	registry.register("custom", ExampleCustomAgent)

	assert isinstance(registry.create("CUSTOM"), ExampleCustomAgent)
	assert registry.names() == ("custom",)


def test_registry_rejects_duplicate_and_non_agent_classes() -> None:
	registry = ArchitectureRegistry()
	registry.register("custom", ExampleCustomAgent)
	with pytest.raises(RegistryError, match="already registered"):
		registry.register("custom", ExampleCustomAgent)
	with pytest.raises(RegistryError, match="AgentBase"):
		registry.register("not-agent", str)  # type: ignore[arg-type]
	with pytest.raises(RegistryError, match="unknown architecture"):
		registry.create("missing")


def test_load_custom_imports_class_and_rejects_invalid_target(monkeypatch: pytest.MonkeyPatch) -> None:
	module = ModuleType("test_custom_agent_module")
	module.CustomAgent = ExampleCustomAgent
	monkeypatch.setitem(sys.modules, module.__name__, module)
	registry = ArchitectureRegistry()

	assert registry.load_custom("test_custom_agent_module:CustomAgent") == "example_custom_test"
	assert isinstance(registry.create("example_custom_test"), ExampleCustomAgent)
	with pytest.raises(RegistryError, match="pkg.module:Class"):
		registry.load_custom("invalid-target")

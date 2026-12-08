import pytest

from aeh.core.errors import ScenarioError
from aeh.scenarios.base import Scenario


class ExampleScenario(Scenario):
	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, object]]:
		return text, self.metadata()


def test_scenario_rejects_non_positive_trigger_step() -> None:
	with pytest.raises(ScenarioError, match="at least one"):
		ExampleScenario(step=0)


def test_unapplied_metadata_is_explicit() -> None:
	_, metadata = ExampleScenario(step=2).intercept(1, "calculator", "42")
	assert metadata["applied"] is False
	assert metadata["applied_at"] is None
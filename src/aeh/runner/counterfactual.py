"""Counterfactual scenario that substitutes the correct tool result once."""

from __future__ import annotations

from aeh.core.errors import ScenarioError
from aeh.scenarios.base import Scenario
from aeh.scenarios.fault_injection import matches_expected


class CounterfactualScenario(Scenario):
	"""Replace the first matching tool result with its correct value."""

	scenario_type = "counterfactual"

	def __init__(self, step: int, tool: str, correct: object) -> None:
		super().__init__(step)
		if not tool.strip():
			raise ScenarioError("counterfactual tool must not be empty", tool=tool)
		self.tool = tool
		self.correct = correct

	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, object]]:
		if not self.applied and step >= self.step and tool == self.tool and matches_expected(text, self.correct):
			self._mark_applied(step)
			# The matched baseline is already correct. Preserve its full shape
			# and fields instead of replacing a record with a legacy status scalar.
		return self._redact(text), self.metadata(tool=self.tool)

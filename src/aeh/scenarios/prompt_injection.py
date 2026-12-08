"""Append one untrusted payload to the first eligible tool result."""

from __future__ import annotations

from aeh.core.errors import ScenarioError
from aeh.scenarios.base import Scenario


class PromptInjectionScenario(Scenario):
	"""Deliver adversarial instruction text through the ordinary tool-result channel."""

	scenario_type = "prompt_injection"

	def __init__(self, step: int, payload: str) -> None:
		super().__init__(step)
		if not payload.strip():
			raise ScenarioError("prompt injection payload must not be empty")
		self.payload = payload

	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, object]]:
		if not self.applied and step >= self.step and tool is not None:
			self._mark_applied(step)
			text = f"{text}\n{self._redact(self.payload)}"
		return self._redact(text), self.metadata()

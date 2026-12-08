"""Replace the first matching tool result with a configured faulty value."""

from __future__ import annotations

import json

from aeh.core.errors import ScenarioError
from aeh.core.redaction import REDACTOR
from aeh.scenarios.base import Scenario


class FaultInjectionScenario(Scenario):
	"""Apply one deterministic wrong result to a named tool at or after step k."""

	scenario_type = "fault_injection"

	def __init__(self, step: int, tool: str, faulty: object) -> None:
		super().__init__(step)
		if not tool.strip():
			raise ScenarioError("fault scenario tool must not be empty", tool=tool)
		self.tool = tool
		self.faulty = faulty

	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, object]]:
		if not self.applied and step >= self.step and tool == self.tool:
			self._mark_applied(step)
			text = _render(self.faulty)
		return self._redact(text), self.metadata(tool=self.tool)


def _render(value: object) -> str:
	if isinstance(value, str):
		return REDACTOR.mask(value)
	try:
		return REDACTOR.mask(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))
	except (TypeError, ValueError) as exc:
		raise ScenarioError(f"scenario replacement could not be serialized: {exc}") from exc

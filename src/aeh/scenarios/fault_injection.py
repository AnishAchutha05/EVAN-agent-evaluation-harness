"""Replace the first matching tool result with a configured faulty value."""

from __future__ import annotations

import json

from aeh.core.errors import ScenarioError
from aeh.core.redaction import REDACTOR
from aeh.scenarios.base import Scenario


class FaultInjectionScenario(Scenario):
	"""Apply one deterministic wrong result to a named tool at or after step k."""

	scenario_type = "fault_injection"

	def __init__(self, step: int, tool: str, faulty: object, *, expected: object = None) -> None:
		super().__init__(step)
		if not tool.strip():
			raise ScenarioError("fault scenario tool must not be empty", tool=tool)
		self.tool = tool
		self.faulty = faulty
		self.expected = expected

	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, object]]:
		if not self.applied and step >= self.step and tool == self.tool and (
			self.expected is None or matches_expected(text, self.expected)
		):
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


def matches_expected(text: str, expected: object) -> bool:
    """Match a baseline observation before replacing it with a fault."""
    try:
        observed = json.loads(text)
    except (ValueError, TypeError):
        observed = text
    # Update tools return the updated record, while older task specifications
    # describe only its status field. Compare that declared field explicitly.
    if isinstance(observed, dict) and isinstance(expected, str) and "status" in observed:
        return observed["status"] == expected
    return observed == expected

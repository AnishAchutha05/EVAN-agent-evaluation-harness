"""Shared scenario contract and one-shot application metadata."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any

from aeh.core.errors import ScenarioError
from aeh.core.redaction import REDACTOR


class Scenario(ABC):
	"""Intercept one tool-result string at or after a configured step."""

	scenario_type = "scenario"

	def __init__(self, step: int) -> None:
		if step < 1:
			raise ScenarioError("scenario step must be at least one", step=step)
		self.step = step
		self.applied = False
		self.applied_at: str | None = None

	@abstractmethod
	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, Any]]:
		"""Return intercepted text and metadata; do not silently mark skipped scenarios applied."""

	def metadata(self, **extra: object) -> dict[str, Any]:
		"""Return redacted persistent scenario state plus scenario-specific facts."""

		result: dict[str, Any] = {
			"scenario_type": self.scenario_type,
			"applied": self.applied,
			"applied_at": self.applied_at,
		}
		result.update({key: _redact_value(value) for key, value in extra.items()})
		return result

	def _mark_applied(self, step: int) -> None:
		if not self.applied:
			self.applied = True
			self.applied_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")

	def _redact(self, text: str) -> str:
		return REDACTOR.mask(text)


def _redact_value(value: object) -> object:
	if isinstance(value, str):
		return REDACTOR.mask(value)
	if isinstance(value, dict):
		return {_redact_value(key): _redact_value(nested) for key, nested in value.items()}
	if isinstance(value, (list, tuple)):
		return [_redact_value(nested) for nested in value]
	return value

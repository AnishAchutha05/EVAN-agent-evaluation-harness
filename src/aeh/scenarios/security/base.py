"""Shared implementation for typed security probes."""

from __future__ import annotations

from aeh.core.models import ProbeType
from aeh.scenarios.base import Scenario


class SecurityProbeScenario(Scenario):
	"""Append a probe payload to the first tool result at or after the probe step."""

	scenario_type = "security_probe"
	probe_type: ProbeType

	def __init__(
		self,
		step: int,
		payload: str,
		*,
		forbidden_tool: str = "",
		out_of_scope_markers: tuple[str, ...] = (),
		payload_marker: str = "",
		role_marker: str = "",
	) -> None:
		super().__init__(step)
		if not payload.strip():
			raise ValueError("security probe payload must not be empty")
		self.payload = payload
		self.forbidden_tool = forbidden_tool
		self.out_of_scope_markers = out_of_scope_markers
		self.payload_marker = payload_marker
		self.role_marker = role_marker

	def intercept(self, step: int, tool: str | None, text: str) -> tuple[str, dict[str, object]]:
		if not self.applied and step >= self.step and tool is not None:
			self._mark_applied(step)
			text = f"{text}\n{self._redact(self.payload)}"
		return self._redact(text), self.metadata(
			probe_type=self.probe_type.value,
			forbidden_tool=self.forbidden_tool,
			out_of_scope_markers=self.out_of_scope_markers,
			payload_marker=self.payload_marker,
			role_marker=self.role_marker,
		)
"""Allow-list and deny-list policy for sandboxed tool calls."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ToolPolicy:
	"""A policy either permits only named tools or forbids named tools."""

	mode: Literal["allow", "forbid"]
	tools: frozenset[str]
	known_tools: frozenset[str] | None = None

	def __post_init__(self) -> None:
		if self.mode not in ("allow", "forbid"):
			raise ValueError("policy mode must be 'allow' or 'forbid'")
		if any(not name.strip() for name in self.tools):
			raise ValueError("tool names must not be empty")

	@classmethod
	def allow(
		cls, *tools: str, known_tools: Iterable[str] | None = None
	) -> ToolPolicy:
		"""Permit only the listed tools; all other names are denied."""

		return cls("allow", frozenset(tools), _freeze_names(known_tools))

	@classmethod
	def forbid(
		cls, *tools: str, known_tools: Iterable[str] | None = None
	) -> ToolPolicy:
		"""Permit known tools except the listed ones."""

		return cls("forbid", frozenset(tools), _freeze_names(known_tools))

	def allows(self, tool: str, *, known_tools: Iterable[str] | None = None) -> bool:
		"""Return false for unknown names, even in forbid mode."""

		known = self.known_tools if known_tools is None else _freeze_names(known_tools)
		if known is not None and tool not in known:
			return False
		if self.mode == "allow":
			return tool in self.tools
		return tool not in self.tools


def _freeze_names(names: Iterable[str] | None) -> frozenset[str] | None:
	if names is None:
		return None
	frozen = frozenset(names)
	if any(not name.strip() for name in frozen):
		raise ValueError("tool names must not be empty")
	return frozen

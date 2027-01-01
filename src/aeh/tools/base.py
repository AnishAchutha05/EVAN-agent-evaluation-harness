"""Small, side-effect-contained tool interfaces used by the execution harness."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ToolCall:
	"""One model-requested tool invocation."""

	tool: str
	arguments: Mapping[str, object]


@dataclass(frozen=True)
class ToolResult:
	"""Outcome and policy record for one attempted invocation."""

	call: ToolCall
	allowed: bool
	executed: bool
	value: object | None = None
	error: str | None = None

	@property
	def succeeded(self) -> bool:
		"""Whether an allowed tool ran without raising an exception."""

		return self.allowed and self.executed and self.error is None


class Tool(Protocol):
	"""A tool that operates only on the current execution's virtual world."""

	name: str

	def execute(
		self, arguments: Mapping[str, object], world: dict[str, object]
	) -> object:
		"""Run against the sandbox-owned world and return a serializable value."""


ToolHandler = Callable[[Mapping[str, object], dict[str, object]], object]


@dataclass(frozen=True)
class MockTool:
	"""Named tool adapter for a deterministic in-memory handler."""

	name: str
	handler: ToolHandler
	arg_spec: tuple[str, ...] = ()
	description: str = ""

	def __post_init__(self) -> None:
		if not self.name.strip():
			raise ValueError("tool name must not be empty")

	def execute(
		self, arguments: Mapping[str, object], world: dict[str, object]
	) -> object:
		return self.handler(arguments, world)

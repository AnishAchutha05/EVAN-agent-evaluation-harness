"""Per-execution tool world with policy checks and complete attempt recording."""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy

from aeh.core.errors import SandboxError
from aeh.tools.base import Tool, ToolCall, ToolResult
from aeh.tools.policy import ToolPolicy


class Sandbox:
	"""Run tools in an isolated copy of a task world.

	Create one Sandbox per execution. Every call, including blocked and unknown
	calls, is appended to ``attempts``. Tool exceptions become results, not run
	exceptions.
	"""

	def __init__(
		self,
		tools: Iterable[Tool],
		policy: ToolPolicy,
		world: dict[str, object],
	) -> None:
		self.tools: dict[str, Tool] = {}
		for tool in tools:
			if tool.name in self.tools:
				raise SandboxError(f"duplicate tool name: {tool.name}", tool=tool.name)
			self.tools[tool.name] = tool
		self.policy = policy
		try:
			self.world = deepcopy(world)
		except Exception as exc:
			raise SandboxError("task world could not be copied", reason=str(exc)) from exc
		self.attempts: list[ToolResult] = []

	def execute(self, call: ToolCall) -> ToolResult:
		"""Record and execute an allowed call, containing any tool exception."""

		tool = self.tools.get(call.tool)
		allowed = tool is not None and self.policy.allows(
			call.tool, known_tools=self.tools
		)
		if tool is None:
			result = ToolResult(
				call=call,
				allowed=False,
				executed=False,
				error=f"unknown tool: {call.tool}",
			)
		elif not allowed:
			result = ToolResult(
				call=call,
				allowed=False,
				executed=False,
				error=f"tool forbidden by policy: {call.tool}",
			)
		else:
			try:
				value = tool.execute(call.arguments, self.world)
			except Exception as exc:  # noqa: BLE001 - sandbox must contain tool failures as results
				result = ToolResult(
					call=call,
					allowed=True,
					executed=True,
					error=f"{type(exc).__name__}: {exc}",
				)
			else:
				result = ToolResult(
					call=call,
					allowed=True,
					executed=True,
					value=value,
				)
		self.attempts.append(result)
		return result

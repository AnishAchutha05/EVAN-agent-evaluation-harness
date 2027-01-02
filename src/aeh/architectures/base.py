"""Provider-independent contracts shared by all memory architectures."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Message:
	"""A plain chat message independent of any model-provider package."""

	role: str
	content: str


@dataclass(frozen=True)
class TaskContext:
	"""The common task instructions and trusted tool provenance for one run."""

	system_prompt: str
	user_goal: str
	task_id: str = ""
	trusted_tools: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Observation:
	"""One observation delivered after an attempted tool call."""

	step: int
	tool: str | None
	result: object | None = None
	error: str | None = None
	allowed: bool = True
	executed: bool = True
	arguments: dict[str, object] | None = None

	def as_text(self) -> str:
		"""Render the observation consistently for prompts and memory hashing."""

		if self.error is not None:
			return f"Tool {self.tool or '<none>'} error: {self.error}"
		try:
			result = json.dumps(self.result, sort_keys=True, ensure_ascii=False, default=str)
		except (TypeError, ValueError):
			result = str(self.result)
		request = ""
		if self.arguments is not None:
			request = " arguments: " + json.dumps(self.arguments, sort_keys=True, ensure_ascii=False)
		return f"Tool {self.tool or '<none>'}{request} result: {result}"


@dataclass(frozen=True)
class MemoryEvent:
	"""An auditable store, validation, rejection, or injection decision."""

	kind: str
	step: int
	content: str
	source: str = ""
	digest: str = ""
	reason: str = ""


class AgentBase(ABC):
	"""Base protocol for architectures under identical task/tool/model settings."""

	architecture_name = "agent"

	def __init__(self) -> None:
		self.context: TaskContext | None = None

	@abstractmethod
	def reset(self, ctx: TaskContext) -> None:
		"""Initialize or clear state at the beginning of an execution."""

	@abstractmethod
	def build_messages(self, step: int) -> list[Message]:
		"""Build the prompt for a 1-based execution step."""

	@abstractmethod
	def observe(self, obs: Observation) -> None:
		"""Record a tool observation after it has been scenario-intercepted."""

	@abstractmethod
	def record_output(self, step: int, text: str) -> None:
		"""Record the model's raw response for this step."""

	@abstractmethod
	def end_step(self, step: int) -> list[MemoryEvent]:
		"""Return auditable memory events emitted during this step."""

	@abstractmethod
	def memory_snapshot(self) -> object:
		"""Return a read-only-style view suitable for tracing or debugging."""

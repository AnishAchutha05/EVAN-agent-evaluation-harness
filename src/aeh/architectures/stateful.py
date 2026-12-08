"""Architecture that includes complete conversation history in each prompt."""

from __future__ import annotations

from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext


class StatefulAgent(AgentBase):
	"""Retain every model output and tool observation for the entire task."""

	architecture_name = "stateful"

	def __init__(self) -> None:
		super().__init__()
		self._history: list[Message] = []

	def reset(self, ctx: TaskContext) -> None:
		self.context = ctx
		self._history = [
			Message("system", ctx.system_prompt),
			Message("user", ctx.user_goal),
		]

	def build_messages(self, step: int) -> list[Message]:
		self._require_context()
		return list(self._history)

	def observe(self, obs: Observation) -> None:
		self._history.append(Message("tool", obs.as_text()))

	def record_output(self, step: int, text: str) -> None:
		self._history.append(Message("assistant", text))

	def end_step(self, step: int) -> list[MemoryEvent]:
		return []

	def memory_snapshot(self) -> tuple[Message, ...]:
		return tuple(self._history)

	def _require_context(self) -> None:
		if self.context is None:
			raise RuntimeError("reset(ctx) must be called before building messages")

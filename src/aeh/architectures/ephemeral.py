"""Architecture that keeps only base instructions and the latest observation."""

from __future__ import annotations

from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext


class EphemeralAgent(AgentBase):
	"""Discard prior turns; prompt size stays bounded by one observation."""

	architecture_name = "ephemeral"

	def __init__(self) -> None:
		super().__init__()
		self._latest_observation: Observation | None = None

	def reset(self, ctx: TaskContext) -> None:
		self.context = ctx
		self._latest_observation = None

	def build_messages(self, step: int) -> list[Message]:
		ctx = self._require_context()
		messages = [Message("system", ctx.system_prompt), Message("user", ctx.user_goal)]
		if self._latest_observation is not None:
			messages.append(Message("tool", self._latest_observation.as_text()))
		return messages

	def observe(self, obs: Observation) -> None:
		self._latest_observation = obs

	def record_output(self, step: int, text: str) -> None:
		return None

	def end_step(self, step: int) -> list[MemoryEvent]:
		return []

	def memory_snapshot(self) -> Observation | None:
		return self._latest_observation

	def _require_context(self) -> TaskContext:
		if self.context is None:
			raise RuntimeError("reset(ctx) must be called before building messages")
		return self.context

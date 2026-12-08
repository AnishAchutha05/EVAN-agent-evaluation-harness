"""Select and inject a bounded number of validated hybrid memory entries."""

from __future__ import annotations

from aeh.architectures.base import MemoryEvent
from aeh.architectures.memory_store import MemoryEntry, MemoryStore
from aeh.architectures.memory_validator import MemoryValidator


class Operator:
	"""Use validated memories from the second prompt step onward."""

	def __init__(self, max_entries: int = 3) -> None:
		if max_entries < 1:
			raise ValueError("max_entries must be at least one")
		self.max_entries = max_entries

	def select(
		self,
		store: MemoryStore,
		validator: MemoryValidator,
		goal: str,
		step: int,
		current_observation: str | None = None,
	) -> tuple[list[MemoryEntry], list[MemoryEvent]]:
		"""Validate stored entries and return the most recent eligible memories."""

		if step < 2:
			return [], []
		validated: list[MemoryEntry] = []
		events: list[MemoryEvent] = []
		for entry in store.entries:
			accepted, event = validator.validate(entry, goal, step)
			events.append(event)
			if accepted and entry.text != current_observation:
				validated.append(entry)
		selected = validated[-self.max_entries :]
		events.extend(
			MemoryEvent(
				kind="inject",
				step=step,
				content=entry.text,
				source=entry.source,
				digest=entry.digest,
				reason="selected as recent validated memory",
			)
			for entry in selected
		)
		return selected, events

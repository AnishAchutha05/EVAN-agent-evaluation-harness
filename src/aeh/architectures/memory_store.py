"""Execution-local tool-result memory and integrity digests for Hybrid."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryEntry:
	"""Immutable tool result plus a short integrity digest."""

	step: int
	source: str
	text: str
	digest: str

	@classmethod
	def create(cls, step: int, source: str, text: str) -> MemoryEntry:
		return cls(step, source, text, short_hash(text))


class MemoryStore:
	"""Append-only store scoped to one agent execution."""

	def __init__(self) -> None:
		self.entries: list[MemoryEntry] = []

	def add(self, entry: MemoryEntry) -> None:
		self.entries.append(entry)

	def snapshot(self) -> tuple[MemoryEntry, ...]:
		return tuple(self.entries)


def short_hash(text: str) -> str:
	"""Return the stable 12-hex-character integrity digest used in traces."""

	return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
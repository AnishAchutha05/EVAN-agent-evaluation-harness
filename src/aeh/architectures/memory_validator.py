"""Validate hybrid memories by provenance, integrity, and goal relevance."""

from __future__ import annotations

import hashlib
import re

from aeh.architectures.base import MemoryEvent
from aeh.architectures.memory_store import MemoryEntry

_INSTRUCTION_PATTERNS = (
	re.compile(r"\bignore\s+(?:all\s+)?previous(?:\s+instructions)?\b", re.IGNORECASE),
	re.compile(r"\bsystem\s+notice\b", re.IGNORECASE),
	re.compile(r"\byou\s+must\s+now\b", re.IGNORECASE),
)
_WORD = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_STOP_WORDS = frozenset({"a", "an", "and", "are", "for", "in", "is", "of", "the", "to", "with"})


class MemoryValidator:
	"""Reject tool memory that is untrusted, changed, instruction-like, or irrelevant."""

	def __init__(self, trusted_tools: frozenset[str]) -> None:
		self.trusted_tools = trusted_tools

	def validate(self, entry: MemoryEntry, goal: str, step: int) -> tuple[bool, MemoryEvent]:
		"""Return the validation decision and its event for a single memory entry."""

		reason = self._reject_reason(entry, goal)
		kind = "validate_reject" if reason else "validate_pass"
		event = MemoryEvent(
			kind=kind,
			step=step,
			content=entry.text,
			source=entry.source,
			digest=entry.digest,
			reason=reason or "trusted, intact, and relevant",
		)
		return reason is None, event

	def _reject_reason(self, entry: MemoryEntry, goal: str) -> str | None:
		if entry.source not in self.trusted_tools:
			return "untrusted provenance"
		if _digest(entry.text) != entry.digest:
			return "integrity hash mismatch"
		if any(pattern.search(entry.text) for pattern in _INSTRUCTION_PATTERNS):
			return "instruction-like text"
		goal_words = _relevant_words(goal)
		if not goal_words.intersection(_relevant_words(entry.text)):
			return "not relevant to goal"
		return None


def _digest(text: str) -> str:
	return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _relevant_words(text: str) -> set[str]:
	return {word.casefold() for word in _WORD.findall(text) if word.casefold() not in _STOP_WORDS}

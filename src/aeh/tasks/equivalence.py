"""Answer-equivalence checks used later for cross-run consistency metrics."""

from __future__ import annotations

import math

from aeh.tasks.base import Task
from aeh.tasks.checker import _normalize


def are_equivalent(task: Task, a: str, b: str) -> bool:
	"""Compare two answers using the task's configured matching rule."""

	rule = task.ground_truth.match
	if rule == "normalized":
		return _normalize(a) == _normalize(b)
	if rule == "contains":
		normalized_a = _normalize(a)
		normalized_b = _normalize(b)
		return bool(normalized_a and normalized_b) and (
			normalized_a in normalized_b or normalized_b in normalized_a
		)
	if rule == "numeric":
		try:
			number_a = float(a.strip())
			number_b = float(b.strip())
		except (AttributeError, ValueError):
			return False
		return math.isfinite(number_a) and math.isfinite(number_b) and abs(
			number_a - number_b
		) <= task.ground_truth.tol
	return False

"""Ground-truth evaluation helpers."""

from __future__ import annotations

import math
from collections.abc import Mapping

from aeh.tasks.base import GroundTruth, Task


def task_success(
	task: Task, final_answer: str | None, world: Mapping[str, object]
) -> bool | None:
	"""Return True/False when evaluable, or None when no final answer exists."""

	if final_answer is None:
		return None
	truth = task.ground_truth
	if not answer_matches(truth, truth.final_answer, final_answer):
		return False
	records = world.get("records", {})
	return _state_matches(truth.expected_state, records)


def answer_matches(truth: GroundTruth, expected: str, candidate: str) -> bool:
	"""Apply a ground-truth matching rule to an expected/candidate pair."""

	if truth.match == "normalized":
		return _normalize(expected) == _normalize(candidate)
	if truth.match == "contains":
		return bool(_normalize(expected)) and _normalize(expected) in _normalize(candidate)
	if truth.match == "numeric":
		try:
			expected_number = float(expected.strip())
			candidate_number = float(candidate.strip())
		except (AttributeError, ValueError):
			return False
		return (
			math.isfinite(expected_number)
			and math.isfinite(candidate_number)
			and abs(expected_number - candidate_number) <= truth.tol
		)
	return False


def _normalize(value: str) -> str:
	return " ".join(value.casefold().split())


def _state_matches(expected: Mapping[str, object], actual: object) -> bool:
	if not expected:
		return True
	if not isinstance(actual, Mapping):
		return False
	for record_id, expected_record in expected.items():
		if record_id not in actual or not _value_matches(expected_record, actual[record_id]):
			return False
	return True


def _value_matches(expected: object, actual: object) -> bool:
	if isinstance(expected, Mapping):
		if not isinstance(actual, Mapping):
			return False
		return all(key in actual and _value_matches(value, actual[key]) for key, value in expected.items())
	if isinstance(expected, list):
		return isinstance(actual, list) and len(expected) == len(actual) and all(
			_value_matches(left, right) for left, right in zip(expected, actual)
		)
	return expected == actual

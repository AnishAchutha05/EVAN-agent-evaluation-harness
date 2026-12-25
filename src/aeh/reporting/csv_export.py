"""CSV export for metric results."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from pathlib import Path

from aeh.metrics.base import MetricResult

_FIELDS = (
	"name",
	"group",
	"value",
	"unit",
	"direction",
	"status",
	"n",
	"n_excluded",
	"eligible_count",
	"unevaluable_count",
	"not_applicable_count",
	"ci_low",
	"ci_high",
	"numerator",
	"denominator",
	"aggregation_level",
	"run_id",
	"architecture",
	"note",
	"per_task",
	"evidence_refs",
	"details",
)


def export_metrics_csv(
	results: Iterable[MetricResult], destination: str | Path
) -> Path:
	"""Write one row per result while keeping structured fields JSON encoded."""
	rows = list(results)
	if any(not isinstance(result, MetricResult) for result in rows):
		raise TypeError("results must contain MetricResult instances")
	path = Path(destination)
	path.parent.mkdir(parents=True, exist_ok=True)
	with path.open("w", encoding="utf-8", newline="") as stream:
		writer = csv.DictWriter(stream, fieldnames=_FIELDS)
		writer.writeheader()
		for result in rows:
			row = {field: getattr(result, field) for field in _FIELDS}
			row["per_task"] = json.dumps(result.per_task, ensure_ascii=False, allow_nan=False)
			row["evidence_refs"] = json.dumps(result.evidence_refs, ensure_ascii=False)
			row["details"] = json.dumps(result.details, ensure_ascii=False, allow_nan=False)
			writer.writerow(row)
	return path

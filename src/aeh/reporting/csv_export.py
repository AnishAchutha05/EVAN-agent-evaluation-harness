"""CSV export for metric results."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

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
	"experiment_mode",
	"experiment_mode_label",
	"experiment_mode_advisory",
	"benchmark_scope",
	"benchmark_coverage",
	"selected_task_ids",
	"selected_architectures",
	"selected_run_kinds",
	"repetitions",
	"experiment_warnings",
	"experiment_fingerprint",
	"experiment_status",
	"planned_executions",
	"completed_executions",
	"skipped_executions",
	"failed_executions",
	"remaining_executions",
	"stop_reason",
	"invocation_count",
	"max_executions",
	"model_revision_status",
	"model_revision",
	"provider_timeout_s",
	"provider_retries",
	"provider_retry_backoff_s",
)

_METADATA_ONLY_FIELDS = {
	"benchmark_scope",
	"benchmark_coverage",
	"selected_task_ids",
	"selected_architectures",
	"selected_run_kinds",
	"repetitions",
	"experiment_status",
	"planned_executions",
	"completed_executions",
	"skipped_executions",
	"failed_executions",
	"remaining_executions",
	"stop_reason",
	"invocation_count",
	"max_executions",
	"model_revision_status",
	"model_revision",
	"provider_timeout_s",
	"provider_retries",
	"provider_retry_backoff_s",
}
_METRIC_FIELDS = tuple(
	field
	for field in _FIELDS
	if not field.startswith("experiment_") and field not in _METADATA_ONLY_FIELDS
)


def _state_value(state: Mapping[str, Any], key: str) -> Any:
	value = state.get(key)
	return "" if value is None else value


def _metadata_columns(
	experiment_metadata: Mapping[str, Any] | None,
	experiment_fingerprint: str | None,
	run_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
	metadata = experiment_metadata if isinstance(experiment_metadata, Mapping) else {}
	state = run_state if isinstance(run_state, Mapping) else {}
	complete = bool(metadata.get("complete_benchmark_coverage", False))
	repetitions = metadata.get("repetitions")
	provider_settings = metadata.get("provider_settings")
	if not isinstance(provider_settings, Mapping):
		provider_settings = {}
	model_revision = metadata.get("model_revision")
	if not isinstance(model_revision, Mapping):
		model_revision = {}
	return {
		"experiment_mode": metadata.get("evaluation_mode", ""),
		"experiment_mode_label": metadata.get("evaluation_mode_label", ""),
		"experiment_mode_advisory": metadata.get("evaluation_mode_advisory") or "",
		"benchmark_scope": metadata.get("benchmark_scope", ""),
		"benchmark_coverage": "complete" if complete else "reduced",
		"selected_task_ids": json.dumps(
			list(metadata.get("selected_task_ids") or []),
			ensure_ascii=False,
		),
		"selected_architectures": json.dumps(
			list(metadata.get("selected_architectures") or []),
			ensure_ascii=False,
		),
		"selected_run_kinds": json.dumps(
			list(metadata.get("selected_run_kinds") or []),
			ensure_ascii=False,
		),
		"repetitions": "" if repetitions is None else repetitions,
		"experiment_warnings": json.dumps(
			list(metadata.get("planned_metric_warnings") or []),
			ensure_ascii=False,
			allow_nan=False,
		),
		"experiment_fingerprint": experiment_fingerprint or "",
		"experiment_status": _state_value(state, "status"),
		"planned_executions": _state_value(state, "planned"),
		"completed_executions": _state_value(state, "completed"),
		"skipped_executions": _state_value(state, "skipped"),
		"failed_executions": _state_value(state, "failed"),
		"remaining_executions": _state_value(state, "remaining"),
		"stop_reason": _state_value(state, "stop_reason"),
		"invocation_count": _state_value(state, "invocation_count"),
		"max_executions": _state_value(state, "max_executions"),
		"model_revision_status": model_revision.get("status", ""),
		"model_revision": model_revision.get("revision") or "",
		"provider_timeout_s": provider_settings.get("timeout_s", ""),
		"provider_retries": provider_settings.get("retries", ""),
		"provider_retry_backoff_s": provider_settings.get("retry_backoff_s", ""),
	}


def export_metrics_csv(
	results: Iterable[MetricResult],
	destination: str | Path,
	*,
	experiment_metadata: Mapping[str, Any] | None = None,
	experiment_fingerprint: str | None = None,
	run_state: Mapping[str, Any] | None = None,
) -> Path:
	"""Write one row per result while keeping structured fields JSON encoded.

	Resolved experiment metadata is appended as additive columns so existing
	metric columns remain unchanged and readable.
	"""
	rows = list(results)
	if any(not isinstance(result, MetricResult) for result in rows):
		raise TypeError("results must contain MetricResult instances")
	metadata_columns = _metadata_columns(
		experiment_metadata, experiment_fingerprint, run_state
	)
	path = Path(destination)
	path.parent.mkdir(parents=True, exist_ok=True)
	with path.open("w", encoding="utf-8", newline="") as stream:
		writer = csv.DictWriter(stream, fieldnames=_FIELDS)
		writer.writeheader()
		for result in rows:
			row = {field: getattr(result, field) for field in _METRIC_FIELDS}
			row["per_task"] = json.dumps(result.per_task, ensure_ascii=False, allow_nan=False)
			row["evidence_refs"] = json.dumps(result.evidence_refs, ensure_ascii=False)
			row["details"] = json.dumps(result.details, ensure_ascii=False, allow_nan=False)
			row.update(metadata_columns)
			writer.writerow(row)
	return path

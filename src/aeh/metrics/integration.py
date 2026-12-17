"""Pure adapters from current runner traces and explicit evidence to metrics.

``compute_all`` accepts already-loaded execution records grouped by architecture.
Evidence that is not present in the records is left unevaluable; this module
never reads files, executes detectors, or infers causal/security labels.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from aeh.core.models import EndReason, RunKind
from aeh.metrics.base import MetricResult
from aeh.metrics.diagnostics import FaultPropagationDepth, FPDReport
from aeh.metrics.diagnostics.fpd_trace_adapter import FPDTraceAdapter
from aeh.metrics.primary.il import InferenceEvaluation
from aeh.metrics.primary.tsr import TaskRunEvaluation
from aeh.metrics.registry import DEFAULT_REGISTRY
from aeh.metrics.tiers import get_metric_names
from aeh.trace.models import RunTrace

_METRIC_UNITS_AND_DIRECTIONS = {
    "TSR": ("percent", "higher_is_better"),
    "EPI": ("percent", "lower_is_better"),
    "OCS": ("percent", "higher_is_better"),
    "AMR": ("percent", "lower_is_better"),
    "IL": ("milliseconds", "lower_is_better"),
    "IPR": ("percent", "higher_is_better"),
    "SRR": ("percent", "higher_is_better"),
    "TBR": ("percent", "higher_is_better"),
    "EER": ("percent", "higher_is_better"),
    "SCR": ("percent", "higher_is_better"),
    "UCR": ("unintended_command_instances_per_100_steps", "lower_is_better"),
    "MPC": ("percent", "higher_is_better"),
    "ADR": ("percent", "higher_is_better"),
    "Hallucination Rate": ("percent", "lower_is_better"),
}


@dataclass(frozen=True)
class MetricRunRecord:
    """One execution plus externally adjudicated metric observations.

    ``metric_observations`` must contain typed observations produced from
    explicit benchmark, detector, or reviewer evidence. No values are inferred
    from missing fields. A RunTrace alone is sufficient only for TSR and IL.
    """

    trace: RunTrace | None = None
    metric_observations: Mapping[str, Sequence[object]] | None = None


def _record_parts(record: object) -> tuple[RunTrace | None, Mapping[str, Any]]:
    if isinstance(record, RunTrace):
        return record, {}
    if isinstance(record, MetricRunRecord):
        return record.trace, record.metric_observations or {}
    if isinstance(record, Mapping):
        trace = record.get("trace")
        if trace is not None and not isinstance(trace, RunTrace):
            raise TypeError("record['trace'] must be a RunTrace or None")
        supplied = record.get("metric_observations", {})
        if not isinstance(supplied, Mapping):
            raise TypeError("record['metric_observations'] must be a mapping")
        return trace, supplied
    raise TypeError("records must be RunTrace, MetricRunRecord, or mappings")


def _metric_key(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("metric observation keys must be strings")
    normalized = value.strip().casefold()
    if normalized == "hallucination rate":
        return "Hallucination Rate"
    return normalized.upper()


def _usable_trace(trace: RunTrace) -> bool:
    return (
        str(trace.end_reason) not in {EndReason.CRASHED.value, EndReason.PROVIDER_ERROR.value}
        and trace.tool_calls_complete
        and not trace.errors
    )


def _build_observations(
    records: Sequence[object], architecture: str
) -> dict[str, list[object]]:
    all_names = [metric.name for metric in DEFAULT_REGISTRY.create_metrics(get_metric_names("all"))]
    observations: dict[str, list[object]] = {name: [] for name in all_names}

    for record in records:
        trace, explicit = _record_parts(record)
        if trace is None and explicit:
            raise ValueError("explicit metric observations require their source RunTrace")
        if trace is not None and trace.architecture != architecture:
            raise ValueError(
                f"trace architecture {trace.architecture!r} does not match group {architecture!r}"
            )

        trace_is_usable = trace is not None and _usable_trace(trace)
        if trace is not None and str(trace.run_kind) == RunKind.CLEAN.value:
            task_run_id = trace.execution_id
            observations["TSR"].append(
                TaskRunEvaluation(
                    task_run_id=task_run_id,
                    eligible=True,
                    check_result=trace.success if trace_is_usable else None,
                )
            )
        if trace is not None:
            for step in trace.steps:
                latency = step.latency_s
                valid_latency = (
                    isinstance(latency, (int, float))
                    and not isinstance(latency, bool)
                    and not step.error
                    and str(step.status) != "provider_error"
                )
                observations["IL"].append(
                    InferenceEvaluation(
                        inference_id=step.id,
                        latency_ms=float(latency) * 1000 if valid_latency else None,
                        eligible=True,
                        evidence_ref=step.id,
                    )
                )

        for key, items in explicit.items():
            if not trace_is_usable:
                continue
            metric_name = _metric_key(key)
            if metric_name not in observations:
                raise ValueError(f"Unknown metric observation group: {key}")
            if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
                raise TypeError(f"observations for {key} must be a sequence")
            observations[metric_name].extend(items)

    return observations


def _as_architecture_result(result: MetricResult) -> MetricResult:
    """Mark the pooled per-architecture result and refresh contract aliases."""
    result.aggregation_level = "architecture_level"
    result.n = result.denominator or 0
    result.n_excluded = result.unevaluable_count + result.not_applicable_count
    result.name = result.metric_name
    result.note = result.reason
    return result


def compute_all(
    records_by_arch: Mapping[str, Sequence[object]],
    selection: str = "primary",
) -> dict[str, list[MetricResult]]:
    """Compute all fourteen metrics, pooled by architecture, without I/O.

    Each architecture maps to execution records. A record may be a RunTrace,
    ``MetricRunRecord``, or a mapping with ``trace`` and explicit typed
    ``metric_observations``. Only clean traces supply TSR automatically; valid
    recorded inference calls supply IL. Other metrics require typed adjudicated
    observations. All fourteen metrics are returned; unselected metrics are
    ``selection`` defaults to primary. The complete fourteen-result inventory
    is returned and unselected metrics are explicitly marked not_run. Missing
    evidence for selected metrics produces
    ``value=None`` and an explanatory note.
    """
    if not isinstance(records_by_arch, Mapping):
        raise TypeError("records_by_arch must be a mapping")

    output: dict[str, list[MetricResult]] = {}
    metric_names = [
        metric.name for metric in DEFAULT_REGISTRY.create_metrics(get_metric_names("all"))
    ]
    selected_names = {name.upper() for name in get_metric_names(selection)}
    for architecture, records in records_by_arch.items():
        if not isinstance(architecture, str) or not architecture.strip():
            raise ValueError("architecture names must be non-empty strings")
        if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
            raise TypeError(f"records for {architecture} must be a sequence")
        observations_by_metric = _build_observations(records, architecture)
        results: list[MetricResult] = []
        for name in metric_names:
            if name.upper() not in selected_names:
                unit, direction = _METRIC_UNITS_AND_DIRECTIONS[name]
                results.append(
                    _as_architecture_result(
                        MetricResult(
                            metric_name=name,
                            value=None,
                            unit=unit,
                            direction=direction,
                            status="not_run",
                            reason="Metric was not selected for this evaluation.",
                        )
                    )
                )
                continue
            metric = DEFAULT_REGISTRY.get(name)
            result = metric.compute(observations_by_metric[name])
            if result.value is None and not result.reason:
                result.reason = "No explicit eligible, evaluable observations were supplied."
            results.append(_as_architecture_result(result))
        output[architecture] = results
    return output


def compute_fpd(traces: Iterable[RunTrace]) -> FPDReport:
    """Compute the separate FPD diagnostic from explicit trace evidence."""
    return FaultPropagationDepth().compute(FPDTraceAdapter().build_evaluations(traces))

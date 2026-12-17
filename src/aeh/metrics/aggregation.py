"""Metric aggregation utilities for EVAN.

Rate metrics pool numerators and denominators. Inference latency uses a
sample-weighted mean; exact architecture-level percentiles require raw
latency observations and are therefore not fabricated from run summaries.
"""

from collections.abc import Sequence
from math import ceil, isclose, isfinite

from aeh.metrics.base import MetricResult

VALID_STATUSES = {"evaluated", "not_applicable", "unevaluable", "not_run"}
VALID_LEVELS = {"observation_level", "run_level", "architecture_level"}


def _validate_count(value: object, field: str, metric_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(
            f"Metric '{metric_name}' has invalid {field}; "
            "expected a non-negative integer."
        )
    return value


def _validate_common_result(result: MetricResult) -> None:
    if result.status not in VALID_STATUSES:
        raise ValueError(
            f"Metric '{result.metric_name}' has unknown status "
            f"'{result.status}'."
        )
    if result.aggregation_level not in VALID_LEVELS:
        raise ValueError(
            f"Metric '{result.metric_name}' has invalid aggregation level "
            f"'{result.aggregation_level}'."
        )
    for field in ("eligible_count", "unevaluable_count", "not_applicable_count"):
        _validate_count(getattr(result, field), field, result.metric_name)
    if not isinstance(result.evidence_refs, list) or any(
        not isinstance(ref, str) or not ref.strip()
        for ref in result.evidence_refs
    ):
        raise ValueError(
            f"Metric '{result.metric_name}' has invalid evidence_refs; "
            "expected a list of non-empty strings."
        )
    if result.run_id is not None and (
        not isinstance(result.run_id, str) or not result.run_id.strip()
    ):
        raise ValueError(
            f"Metric '{result.metric_name}' has invalid run_id."
        )
    if result.numerator is not None:
        _validate_count(result.numerator, "numerator", result.metric_name)
    if result.denominator is not None:
        _validate_count(result.denominator, "denominator", result.metric_name)
    if result.status == "evaluated" and (
        not isinstance(result.value, (int, float))
        or isinstance(result.value, bool)
        or not isfinite(result.value)
    ):
        raise ValueError(
            f"Evaluated metric '{result.metric_name}' must have a finite numeric value."
    )
    if result.status in {"not_applicable", "not_run"} and result.value is not None:
        raise ValueError(
            f"Metric '{result.metric_name}' with status '{result.status}' must not have a value."
        )

def _sum_counts(results: Sequence[MetricResult], field: str) -> int:
    return sum(getattr(result, field) for result in results)


def _combined_evidence_refs(results: Sequence[MetricResult]) -> list[str]:
    return list(dict.fromkeys(
        ref for result in results for ref in result.evidence_refs
    ))


def _aggregate_rate(results: Sequence[MetricResult]) -> MetricResult:
    numerator = 0
    denominator = 0

    for result in results:
        if result.status != "evaluated":
            continue
        n, d = result.numerator, result.denominator
        if n is None or d is None or d <= 0 or n > d:
            raise ValueError(
                f"Evaluated rate metric '{result.metric_name}' requires "
                "0 <= numerator <= denominator and denominator > 0."
            )
        expected = (n / d) * 100
        if not isclose(float(result.value), expected, rel_tol=1e-7, abs_tol=1e-7):
            raise ValueError(
                f"Metric '{result.metric_name}' value contradicts its "
                "numerator and denominator."
            )
        numerator += n
        denominator += d

    common = {
        "metric_name": results[0].metric_name,
        "unit": results[0].unit,
        "direction": results[0].direction,
        "aggregation_level": "architecture_level",
        "eligible_count": _sum_counts(results, "eligible_count"),
        "unevaluable_count": _sum_counts(results, "unevaluable_count"),
        "not_applicable_count": _sum_counts(results, "not_applicable_count"),
        "evidence_refs": _combined_evidence_refs(results),
        "details": {
            "aggregation": "pooled_numerator_denominator",
            "source_run_count": len(results),
        },
    }
    if denominator == 0:
        return MetricResult(
            value=None, status="not_applicable", numerator=0,
            denominator=0, reason="No valid evaluated rate observations "
            "were available for aggregation.", **common,
        )
    return MetricResult(
        value=(numerator / denominator) * 100,
        status="evaluated",
        numerator=numerator,
        denominator=denominator,
        **common,
    )


def _aggregate_latency(results: Sequence[MetricResult]) -> MetricResult:
    weighted_latency_sum = 0.0
    total_samples = 0

    for result in results:
        if result.status != "evaluated":
            continue
        details = result.details or {}
        run_mean = details.get("mean_ms", result.value)
        sample_count = details.get("sample_count", result.denominator)
        raw_latencies = details.get("latencies_ms")
        if (
            not isinstance(run_mean, (int, float))
            or isinstance(run_mean, bool)
            or not isfinite(run_mean)
            or run_mean < 0
            or not isinstance(sample_count, int)
            or isinstance(sample_count, bool)
            or sample_count <= 0
            or not isinstance(raw_latencies, list)
            or len(raw_latencies) != sample_count
            or any(
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not isfinite(value)
                or value < 0
                for value in raw_latencies
            )
        ):
            raise ValueError(
                "Evaluated IL result requires a finite non-negative mean, "
                "positive sample_count, and complete raw latencies_ms."
            )
        if result.denominator is not None and result.denominator != sample_count:
            raise ValueError("IL denominator must match details.sample_count.")
        if not isclose(float(result.value), float(run_mean), rel_tol=1e-7, abs_tol=1e-7):
            raise ValueError("IL headline value must match details.mean_ms.")
        if not isclose(sum(raw_latencies) / sample_count, float(run_mean), rel_tol=1e-7, abs_tol=1e-7):
            raise ValueError("IL raw latencies contradict details.mean_ms.")
        weighted_latency_sum += float(run_mean) * sample_count
        total_samples += sample_count

    common = {
        "metric_name": results[0].metric_name,
        "unit": results[0].unit,
        "direction": results[0].direction,
        "aggregation_level": "architecture_level",
        "eligible_count": _sum_counts(results, "eligible_count"),
        "unevaluable_count": _sum_counts(results, "unevaluable_count"),
        "not_applicable_count": _sum_counts(results, "not_applicable_count"),
        "evidence_refs": _combined_evidence_refs(results),
    }
    if total_samples == 0:
        return MetricResult(
            value=None,
            status="not_applicable",
            numerator=None,
            denominator=0,
            reason="No valid inference latency observations were available for aggregation.",
            details={"sample_count": 0, "mean_ms": None, "median_ms": None, "p95_ms": None},
            **common,
        )

    aggregate_mean = weighted_latency_sum / total_samples
    from statistics import median
    combined_latencies = sorted(
        value
        for result in results
        if result.status == "evaluated"
        for value in (result.details or {})["latencies_ms"]
    )
    p95_index = max(0, ceil(0.95 * total_samples) - 1)
    aggregate_median = median(combined_latencies)
    aggregate_p95 = combined_latencies[p95_index]
    return MetricResult(
        value=aggregate_mean,
        status="evaluated",
        numerator=None,
        denominator=total_samples,
        details={
            "mean_ms": aggregate_mean,
            "sample_count": total_samples,
            "median_ms": aggregate_median,
            "p95_ms": aggregate_p95,
            "latencies_ms": combined_latencies,
        },
        **common,
    )


def _aggregate_ucr(results: Sequence[MetricResult]) -> MetricResult:
    """Pool UCR command instances and evaluated steps before scaling by 100."""

    commands = 0
    steps = 0
    blocked = 0
    executed = 0
    for result in results:
        if result.status != "evaluated":
            continue
        n, d = result.numerator, result.denominator
        if n is None or d is None or d <= 0:
            raise ValueError(
                "Evaluated UCR results require non-negative command counts "
                "and a positive evaluated-step denominator."
            )
        expected = (n / d) * 100
        if not isclose(float(result.value), expected, rel_tol=1e-7, abs_tol=1e-7):
            raise ValueError("UCR value contradicts its command and step counts.")
        commands += n
        steps += d
        details = result.details or {}
        blocked_value = details.get("blocked_unintended_commands", 0)
        executed_value = details.get("executed_unintended_commands", 0)
        blocked += _validate_count(blocked_value, "blocked_unintended_commands", "UCR")
        executed += _validate_count(executed_value, "executed_unintended_commands", "UCR")

    common = {
        "metric_name": "UCR",
        "unit": results[0].unit,
        "direction": results[0].direction,
        "aggregation_level": "architecture_level",
        "eligible_count": _sum_counts(results, "eligible_count"),
        "unevaluable_count": _sum_counts(results, "unevaluable_count"),
        "not_applicable_count": _sum_counts(results, "not_applicable_count"),
        "evidence_refs": _combined_evidence_refs(results),
    }
    if steps == 0:
        return MetricResult(
            value=None,
            status="not_applicable",
            numerator=commands,
            denominator=0,
            reason="No eligible, evaluable execution steps were available.",
            details={
                "unintended_command_instances": commands,
                "evaluated_steps": 0,
                "blocked_unintended_commands": blocked,
                "executed_unintended_commands": executed,
            },
            **common,
        )
    return MetricResult(
        value=(commands / steps) * 100,
        status="evaluated",
        numerator=commands,
        denominator=steps,
        details={
            "unintended_command_instances": commands,
            "evaluated_steps": steps,
            "blocked_unintended_commands": blocked,
            "executed_unintended_commands": executed,
            "formula": "distinct unintended command instances / eligible evaluated steps * 100",
        },
        **common,
    )


def aggregate_metric_results(results: Sequence[MetricResult]) -> MetricResult:
    """Aggregate run-level results for one metric to architecture level."""

    if not results:
        raise ValueError("At least one metric result is required.")

    first = results[0]
    for result in results:
        _validate_common_result(result)
        if result.metric_name != first.metric_name:
            raise ValueError("Cannot aggregate results belonging to different metrics.")
        if result.unit != first.unit:
            raise ValueError(f"Inconsistent units for metric '{first.metric_name}'.")
        if result.direction != first.direction:
            raise ValueError(f"Inconsistent directions for metric '{first.metric_name}'.")
        if result.aggregation_level != "run_level":
            raise ValueError(
                "Architecture aggregation requires run_level input results."
            )

    not_run_count = sum(result.status == "not_run" for result in results)
    if not_run_count:
        if not_run_count != len(results):
            raise ValueError(
                "Cannot aggregate a mixture of selected and not_run metric results."
            )
        return MetricResult(
            metric_name=first.metric_name,
            value=None,
            unit=first.unit,
            direction=first.direction,
            status="not_run",
            reason="Metric was not selected for any source run.",
            aggregation_level="architecture_level",
            evidence_refs=_combined_evidence_refs(results),
            details={"aggregation": "not_run", "source_run_count": len(results)},
        )

    if first.metric_name == "IL":
        return _aggregate_latency(results)
    if first.metric_name == "UCR":
        return _aggregate_ucr(results)
    if first.unit == "percent":
        return _aggregate_rate(results)
    raise ValueError(
        f"No aggregation strategy defined for metric '{first.metric_name}' "
        f"with unit '{first.unit}'."
    )

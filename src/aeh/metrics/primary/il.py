
"""Inference Latency (IL) metric for EVAN.

Reports mean, median (P50), and P95 inference latency.
The mean is the headline metric value.
"""

from dataclasses import dataclass
from math import ceil, isfinite
from statistics import mean, median

from aeh.metrics.base import Metric, MetricResult


@dataclass(frozen=True)
class InferenceEvaluation:
    """Latency observation for one inference operation."""

    inference_id: str
    latency_ms: float | None
    eligible: bool = True
    evidence_ref: str | None = None


class InferenceLatency(Metric):
    """Calculate inference latency statistics."""

    name = "IL"
    tier = "primary"

    def compute(
        self,
        observations: list[InferenceEvaluation],
    ) -> MetricResult:

        valid_latencies = []
        eligible_count = 0
        unevaluable_count = 0
        not_applicable_count = 0

        seen_inference_ids: set[str] = set()
        evidence_refs: list[str] = []

        for observation in observations:
            if not isinstance(observation, InferenceEvaluation):
                raise TypeError(
                    "IL observations must be InferenceEvaluation instances."
                )
            if not isinstance(observation.inference_id, str) or not observation.inference_id.strip():
                raise ValueError("inference_id must be a non-empty string.")
            if observation.inference_id in seen_inference_ids:
                raise ValueError(
                    f"Duplicate inference_id: {observation.inference_id}"
                )
            seen_inference_ids.add(observation.inference_id)
            if observation.evidence_ref is not None:
                if not isinstance(observation.evidence_ref, str) or not observation.evidence_ref.strip():
                    raise ValueError("evidence_ref must be a non-empty string or None.")
                evidence_refs.append(observation.evidence_ref)

            if not isinstance(observation.eligible, bool):
                raise TypeError("eligible must be a boolean.")

            if not observation.eligible:
                not_applicable_count += 1
                continue

            eligible_count += 1
            latency = observation.latency_ms

            if (
                not isinstance(latency, (int, float))
                or isinstance(latency, bool)
                or not isfinite(latency)
                or latency < 0
            ):
                unevaluable_count += 1
                continue

            valid_latencies.append(float(latency))

        evaluated_count = len(valid_latencies)

        if evaluated_count == 0:
            return MetricResult(
                metric_name=self.name,
                value=None,
                unit="milliseconds",
                direction="lower_is_better",
                status="not_applicable",
                numerator=None,
                denominator=0,
                eligible_count=eligible_count,
                unevaluable_count=unevaluable_count,
                not_applicable_count=not_applicable_count,
                reason="No eligible inference observations "
                       "with valid latency measurements.",
                evidence_refs=list(dict.fromkeys(evidence_refs)),
            )

        sorted_latencies = sorted(valid_latencies)

        mean_latency = mean(sorted_latencies)
        median_latency = median(sorted_latencies)

        # Nearest-rank percentile method.
        p95_index = max(0, ceil(0.95 * evaluated_count) - 1)
        p95_latency = sorted_latencies[p95_index]

        return MetricResult(
            metric_name=self.name,
            value=mean_latency,
            unit="milliseconds",
            direction="lower_is_better",
            status="evaluated",
            numerator=None,
            denominator=evaluated_count,
            eligible_count=eligible_count,
            unevaluable_count=unevaluable_count,
            not_applicable_count=not_applicable_count,
            details={
                "mean_ms": mean_latency,
                "median_ms": median_latency,
                "p95_ms": p95_latency,
                "sample_count": evaluated_count,
                "latencies_ms": sorted_latencies,
            },
            evidence_refs=list(dict.fromkeys(evidence_refs)),
        )

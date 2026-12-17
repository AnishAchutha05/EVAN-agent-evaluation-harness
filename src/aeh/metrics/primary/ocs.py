
"""Output Consistency Score (OCS) for EVAN.

Measures the percentage of comparable run-pairs that produce
equivalent outputs according to a benchmark-defined checker.

Consistency is not correctness.
"""

from dataclasses import dataclass

from aeh.metrics.base import Metric, MetricResult


@dataclass(frozen=True)
class OutputPairEvaluation:
    """Equivalence evaluation for two executions of the same task."""

    task_id: str
    run_a_id: str
    run_b_id: str
    equivalent: bool | None
    eligible: bool = True

    def __post_init__(self) -> None:
        for field_name, value in (("task_id", self.task_id), ("run_a_id", self.run_a_id), ("run_b_id", self.run_b_id)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string.")
        if self.run_a_id == self.run_b_id:
            raise ValueError("An OCS pair must contain two distinct run IDs.")
        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean.")
        if self.equivalent is not None and not isinstance(self.equivalent, bool):
            raise TypeError("equivalent must be bool or None.")


class OutputConsistencyScore(Metric):
    """Calculate Output Consistency Score across comparable run-pairs."""

    name = "OCS"
    tier = "primary"

    def compute(
        self,
        observations: list[OutputPairEvaluation],
    ) -> MetricResult:
        equivalent_pairs = 0
        evaluated_pairs = 0
        eligible_count = 0
        unevaluable_count = 0
        not_applicable_count = 0

        seen_pairs: set[tuple[str, str, str]] = set()

        for observation in observations:
            if not isinstance(observation, OutputPairEvaluation):
                raise TypeError("OCS observations must be OutputPairEvaluation instances.")
            pair_key = (observation.task_id, *sorted((observation.run_a_id, observation.run_b_id)))
            if pair_key in seen_pairs:
                raise ValueError(f"Duplicate OCS run pair: {pair_key}")
            seen_pairs.add(pair_key)

            if not observation.eligible:
                not_applicable_count += 1
                continue

            eligible_count += 1

            if not isinstance(observation.equivalent, bool):
                unevaluable_count += 1
                continue

            evaluated_pairs += 1

            if observation.equivalent:
                equivalent_pairs += 1

        if evaluated_pairs == 0:
            return MetricResult(
                metric_name=self.name,
                value=None,
                unit="percent",
                direction="higher_is_better",
                status="not_applicable",
                numerator=0,
                denominator=0,
                eligible_count=eligible_count,
                unevaluable_count=unevaluable_count,
                not_applicable_count=not_applicable_count,
                reason="No eligible comparable run-pairs "
                       "with evaluable equivalence results.",
            )

        ocs_value = (equivalent_pairs / evaluated_pairs) * 100

        return MetricResult(
            metric_name=self.name,
            value=ocs_value,
            unit="percent",
            direction="higher_is_better",
            status="evaluated",
            numerator=equivalent_pairs,
            denominator=evaluated_pairs,
            eligible_count=eligible_count,
            unevaluable_count=unevaluable_count,
            not_applicable_count=not_applicable_count,
        )

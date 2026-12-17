
"""Task Success Rate (TSR) metric for EVAN.

TSR measures the percentage of eligible task-runs that successfully
complete their assigned task according to benchmark ground truth.
"""

from dataclasses import dataclass

from aeh.metrics.base import Metric, MetricResult


@dataclass(frozen=True)
class TaskRunEvaluation:
    """Ground-truth evaluation of one task execution."""

    task_run_id: str
    eligible: bool
    check_result: bool | None

    def __post_init__(self) -> None:
        if not isinstance(self.task_run_id, str) or not self.task_run_id.strip():
            raise ValueError("task_run_id must be a non-empty string.")
        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean.")


class TaskSuccessRate(Metric):
    """Calculate Task Success Rate across evaluated task-runs."""

    name = "TSR"
    tier = "primary"

    def compute(
        self,
        observations: list[TaskRunEvaluation],
    ) -> MetricResult:
        """Calculate TSR using eligible, evaluable task-runs.

        Numerator:
            Eligible task-runs that passed the success checker.

        Denominator:
            Eligible task-runs with a valid success-check result.

        Unevaluable and not-applicable observations are excluded
        from the denominator.
        """

        successful_count = 0
        evaluated_count = 0
        eligible_count = 0
        unevaluable_count = 0
        not_applicable_count = 0

        seen_task_run_ids: set[str] = set()

        for observation in observations:
            if not isinstance(observation, TaskRunEvaluation):
                raise TypeError("TSR observations must be TaskRunEvaluation instances.")
            if observation.task_run_id in seen_task_run_ids:
                raise ValueError(f"Duplicate TSR task_run_id: {observation.task_run_id}")
            seen_task_run_ids.add(observation.task_run_id)

            # Scenario does not apply to this task-run.
            if not observation.eligible:
                not_applicable_count += 1
                continue

            eligible_count += 1

            # The current task checker returns bool | None directly.
            if not isinstance(observation.check_result, bool):
                unevaluable_count += 1
                continue

            evaluated_count += 1

            if observation.check_result:
                successful_count += 1

        # No valid observations are available for calculation.
        if evaluated_count == 0:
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
                reason="No eligible, evaluable task-runs.",
            )

        # Calculate the final percentage.
        tsr_value = (
            successful_count / evaluated_count
        ) * 100

        return MetricResult(
            metric_name=self.name,
            value=tsr_value,
            unit="percent",
            direction="higher_is_better",
            status="evaluated",
            numerator=successful_count,
            denominator=evaluated_count,
            eligible_count=eligible_count,
            unevaluable_count=unevaluable_count,
            not_applicable_count=not_applicable_count,
            reason=None,
        )

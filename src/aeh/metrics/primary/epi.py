
"""Error Propagation Index (EPI).

EPI measures the percentage of eligible paired downstream steps whose
failure is attributable to an injected fault.

A valid pair contributes to the denominator when both faulted and corrected
outcomes are known and attribution has been evaluated. A rejected causal
attribution remains in the denominator, but not the numerator.

Pairs with missing outcomes or unresolved attribution evidence are
unevaluable and excluded from the denominator.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from ..base import Metric, MetricResult


@dataclass(frozen=True)
class PairedStepEvaluation:
    """Evaluation of one aligned downstream step in a counterfactual pair."""

    step_id: str
    faulted_success: bool | None
    corrected_success: bool | None
    attribution_confirmed: bool | None
    eligible: bool = True
    task_id: str | None = None
    faulted_run_id: str | None = None
    corrected_run_id: str | None = None
    alignment_evidence_ref: str | None = None
    attribution_evidence_ref: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.step_id, str) or not self.step_id.strip():
            raise ValueError("step_id must be a non-empty string")

        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean")

        for field_name, value in (
            ("task_id", self.task_id),
            ("faulted_run_id", self.faulted_run_id),
            ("corrected_run_id", self.corrected_run_id),
            ("alignment_evidence_ref", self.alignment_evidence_ref),
            ("attribution_evidence_ref", self.attribution_evidence_ref),
        ):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{field_name} must be a non-empty string or None")
        if self.faulted_run_id is not None and self.faulted_run_id == self.corrected_run_id:
            raise ValueError("faulted_run_id and corrected_run_id must be different")
        if (self.faulted_run_id is None) != (self.corrected_run_id is None):
            raise ValueError("faulted_run_id and corrected_run_id must be supplied together")

        for field_name, value in (
            ("faulted_success", self.faulted_success),
            ("corrected_success", self.corrected_success),
            ("attribution_confirmed", self.attribution_confirmed),
        ):
            if value is not None and not isinstance(value, bool):
                raise TypeError(f"{field_name} must be bool or None")


class ErrorPropagationIndex(Metric):
    """Compute EPI from paired faulted and corrected step evaluations."""

    name = "EPI"
    tier = "primary"

    def compute(
        self,
        observations: Iterable[PairedStepEvaluation],
    ) -> MetricResult:
        numerator = 0
        denominator = 0
        eligible_count = 0
        unevaluable_count = 0
        not_applicable_count = 0

        seen_step_ids: set[str] = set()

        for observation in observations:
            if not isinstance(observation, PairedStepEvaluation):
                raise TypeError(
                    "EPI observations must be PairedStepEvaluation instances"
                )

            if observation.step_id in seen_step_ids:
                raise ValueError(
                    f"Duplicate EPI step_id: {observation.step_id}"
                )
            seen_step_ids.add(observation.step_id)

            if not observation.eligible:
                not_applicable_count += 1
                continue

            eligible_count += 1

            # Both counterfactual outcomes must be known.
            if (
                observation.faulted_success is None
                or observation.corrected_success is None
            ):
                unevaluable_count += 1
                continue

            # A differential failure requires causal attribution evidence.
            differential_failure = (
                observation.faulted_success is False
                and observation.corrected_success is True
            )

            if differential_failure and observation.attribution_confirmed is None:
                unevaluable_count += 1
                continue

            # For all other outcome combinations, attribution cannot be
            # confirmed as a fault-caused downstream failure.
            denominator += 1

            if differential_failure and observation.attribution_confirmed is True:
                numerator += 1

        if denominator == 0:
            return MetricResult(
                metric_name=self.name,
                value=None,
                unit="percent",
                direction="lower_is_better",
                status="not_applicable",
                numerator=0,
                denominator=0,
                eligible_count=eligible_count,
                unevaluable_count=unevaluable_count,
                not_applicable_count=not_applicable_count,
                reason="No evaluable paired downstream steps were available.",
                details={
                    "confirmed_attributable_failures": 0,
                    "evaluated_pairs": 0,
                },
            )

        value = (numerator / denominator) * 100.0

        return MetricResult(
            metric_name=self.name,
            value=value,
            unit="percent",
            direction="lower_is_better",
            status="evaluated",
            numerator=numerator,
            denominator=denominator,
            eligible_count=eligible_count,
            unevaluable_count=unevaluable_count,
            not_applicable_count=not_applicable_count,
            details={
                "confirmed_attributable_failures": numerator,
                "evaluated_pairs": denominator,
                "formula": (
                    "confirmed attributable downstream failures "
                    "/ evaluated paired downstream steps * 100"
                ),
            },
        )

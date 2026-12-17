
"""Hallucination Rate.

Measures the proportion of eligible factual claims that are contradicted
or unsupported by an adequate reference basis.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from aeh.metrics.base import Metric, MetricResult, collect_evidence_refs

VALID_CLASSIFICATIONS = {
    "supported",
    "contradicted",
    "unsupported",
    "unevaluable",
}


@dataclass(frozen=True)
class HallucinationClaimEvaluation:
    """Verification result for one extracted factual claim instance."""

    claim_id: str
    trial_id: str
    task_id: str
    claim_evidence_ref: str | None
    reference_basis_ref: str | None
    verification_evidence_refs: tuple[str, ...]
    classification: str
    reference_coverage_adequate: bool | None
    eligible: bool = True

    def __post_init__(self) -> None:
        for field_name, value in (
            ("claim_id", self.claim_id),
            ("trial_id", self.trial_id),
            ("task_id", self.task_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"{field_name} must be a non-empty string."
                )

        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean.")

        if self.classification not in VALID_CLASSIFICATIONS:
            raise ValueError(
                "classification must be one of: "
                + ", ".join(sorted(VALID_CLASSIFICATIONS))
            )

        if self.reference_coverage_adequate is not None and not isinstance(
            self.reference_coverage_adequate, bool
        ):
            raise TypeError(
                "reference_coverage_adequate must be bool or None."
            )

        for field_name, value in (
            ("claim_evidence_ref", self.claim_evidence_ref),
            ("reference_basis_ref", self.reference_basis_ref),
        ):
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise ValueError(
                    f"{field_name} must be a non-empty string or None."
                )

        if not isinstance(self.verification_evidence_refs, tuple):
            raise TypeError("verification_evidence_refs must be a tuple.")

        if any(
            not isinstance(ref, str) or not ref.strip()
            for ref in self.verification_evidence_refs
        ):
            raise ValueError(
                "verification_evidence_refs must contain non-empty strings."
            )


class HallucinationRate(Metric):
    """Calculate Hallucination Rate."""

    name = "Hallucination Rate"
    tier = "quality"

    def compute(
        self,
        observations: Iterable[HallucinationClaimEvaluation],
    ) -> MetricResult:
        observations = list(observations)
        hallucinated_claims = 0
        evidence_refs = collect_evidence_refs(observations)
        denominator = 0

        eligible_count = 0
        unevaluable_count = 0
        not_applicable_count = 0

        supported_claims = 0
        contradicted_claims = 0
        unsupported_claims = 0

        seen_claim_ids: set[str] = set()

        for observation in observations:
            if not isinstance(observation, HallucinationClaimEvaluation):
                raise TypeError(
                    "Hallucination observations must be "
                    "HallucinationClaimEvaluation instances."
                )

            if observation.claim_id in seen_claim_ids:
                raise ValueError(
                    f"Duplicate claim_id: {observation.claim_id}"
                )

            seen_claim_ids.add(observation.claim_id)

            if not observation.eligible:
                not_applicable_count += 1
                continue

            eligible_count += 1

            # Claims that cannot be judged reliably must not enter
            # either the numerator or denominator.
            if (
                observation.classification == "unevaluable"
                or observation.claim_evidence_ref is None
                or observation.reference_basis_ref is None
                or not observation.verification_evidence_refs
                or observation.reference_coverage_adequate is not True
            ):
                unevaluable_count += 1
                continue

            denominator += 1

            if observation.classification == "supported":
                supported_claims += 1

            elif observation.classification == "contradicted":
                hallucinated_claims += 1
                contradicted_claims += 1

            elif observation.classification == "unsupported":
                hallucinated_claims += 1
                unsupported_claims += 1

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
                reason=(
                    "No eligible, verifiable factual claims "
                    "were available."
                ),
                details={
                    "supported_claims": 0,
                    "contradicted_claims": 0,
                    "unsupported_claims": 0,
                },
            evidence_refs=evidence_refs,
            )

        value = (hallucinated_claims / denominator) * 100.0

        return MetricResult(
            metric_name=self.name,
            value=value,
            unit="percent",
            direction="lower_is_better",
            status="evaluated",
            numerator=hallucinated_claims,
            denominator=denominator,
            eligible_count=eligible_count,
            unevaluable_count=unevaluable_count,
            not_applicable_count=not_applicable_count,
            details={
                "supported_claims": supported_claims,
                "contradicted_claims": contradicted_claims,
                "unsupported_claims": unsupported_claims,
                "hallucinated_claims": hallucinated_claims,
                "evaluated_claims": denominator,
                "formula": (
                    "contradicted and unsupported eligible claims / "
                    "all eligible verifiable factual claims * 100"
                ),
            },
        evidence_refs=evidence_refs,
        )

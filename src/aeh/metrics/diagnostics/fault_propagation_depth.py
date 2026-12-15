"""Fault Propagation Depth diagnostic for EVAN.

FPD measures demonstrably affected downstream execution steps per initial
fault event. It is a diagnostic, not one of EVAN's fourteen metrics.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass

DEPENDENCY_STATES = {"dependent", "independent", "unknown"}
FPD_STATUSES = {"recovered", "unrecovered", "censored", "unevaluable", "not_applicable"}


def _required_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")


@dataclass(frozen=True)
class FPDStepEvaluation:
    """Evidence-based classification of one step after an initial fault."""

    step_id: str
    sequence: int
    dependency_status: str
    dependency_evidence_ref: str | None
    affected_by_fault: bool | None
    effect_evidence_ref: str | None
    recovery_verified: bool = False
    recovery_evidence_ref: str | None = None

    def __post_init__(self) -> None:
        _required_text("step_id", self.step_id)
        if not isinstance(self.sequence, int) or isinstance(self.sequence, bool):
            raise TypeError("sequence must be an integer.")
        if self.sequence < 0:
            raise ValueError("sequence cannot be negative.")
        if self.dependency_status not in DEPENDENCY_STATES:
            raise ValueError("Invalid dependency_status.")
        if not isinstance(self.recovery_verified, bool):
            raise TypeError("recovery_verified must be a boolean.")

        for name, value in (
            ("dependency_evidence_ref", self.dependency_evidence_ref),
            ("effect_evidence_ref", self.effect_evidence_ref),
            ("recovery_evidence_ref", self.recovery_evidence_ref),
        ):
            if value is not None:
                _required_text(name, value)

        if self.dependency_status == "unknown":
            if self.affected_by_fault is not None:
                raise ValueError("Unknown dependency status requires affected_by_fault=None.")
        elif not isinstance(self.affected_by_fault, bool):
            raise TypeError("Known dependency status requires a boolean affected_by_fault.")

        if self.dependency_status == "independent" and self.affected_by_fault:
            raise ValueError("An independent step cannot be affected by the fault.")
        if self.affected_by_fault is True and not self.effect_evidence_ref:
            raise ValueError("Affected steps require effect evidence.")
        if self.recovery_verified:
            if not self.recovery_evidence_ref:
                raise ValueError("Verified recovery requires recovery evidence.")
            if self.affected_by_fault is not False:
                raise ValueError("A verified recovery step must be classified as unaffected.")
        elif self.recovery_evidence_ref is not None:
            raise ValueError("Recovery evidence requires recovery_verified=True.")


@dataclass(frozen=True)
class FPDFaultEvaluation:
    """Evidence for one independently evaluated initial fault event."""

    trial_id: str
    fault_id: str
    initial_fault_step_id: str | None
    initial_fault_sequence: int | None
    initial_fault_evidence_ref: str | None
    trace_horizon_ref: str
    trace_ended: bool
    steps: tuple[FPDStepEvaluation, ...]
    eligible: bool = True
    fault_evidence_complete: bool = True
    trace_complete: bool = True

    def __post_init__(self) -> None:
        for name, value in (
            ("trial_id", self.trial_id),
            ("fault_id", self.fault_id),
            ("trace_horizon_ref", self.trace_horizon_ref),
        ):
            _required_text(name, value)
        for name, value in (
            ("initial_fault_step_id", self.initial_fault_step_id),
            ("initial_fault_evidence_ref", self.initial_fault_evidence_ref),
        ):
            if value is not None:
                _required_text(name, value)
        if self.initial_fault_sequence is not None:
            if not isinstance(self.initial_fault_sequence, int) or isinstance(
                self.initial_fault_sequence, bool
            ):
                raise TypeError("initial_fault_sequence must be an integer or None.")
            if self.initial_fault_sequence < 0:
                raise ValueError("initial_fault_sequence cannot be negative.")
        if not isinstance(self.trace_ended, bool):
            raise TypeError("trace_ended must be a boolean.")
        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean.")
        if not isinstance(self.fault_evidence_complete, bool):
            raise TypeError("fault_evidence_complete must be a boolean.")
        if not isinstance(self.trace_complete, bool):
            raise TypeError("trace_complete must be a boolean.")
        if self.fault_evidence_complete and (
            self.initial_fault_step_id is None
            or self.initial_fault_sequence is None
            or self.initial_fault_evidence_ref is None
        ):
            raise ValueError("Complete fault evidence requires its step and evidence reference.")
        if not isinstance(self.steps, tuple):
            raise TypeError("steps must be a tuple.")
        if any(not isinstance(step, FPDStepEvaluation) for step in self.steps):
            raise TypeError("steps must contain FPDStepEvaluation instances.")

        ids = [step.step_id for step in self.steps]
        sequences = [step.sequence for step in self.steps]
        if self.initial_fault_step_id is not None and self.initial_fault_step_id in ids:
            raise ValueError("The initial fault step must not be repeated as a downstream step.")
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate downstream step_id.")
        if len(sequences) != len(set(sequences)):
            raise ValueError("Duplicate downstream step sequence.")
        if self.initial_fault_sequence is not None and any(
            seq <= self.initial_fault_sequence for seq in sequences
        ):
            raise ValueError("Downstream steps must occur after the initial fault.")


@dataclass(frozen=True)
class FPDResult:
    """Observation-level result for one initial fault event."""

    trial_id: str
    fault_id: str
    depth: int | None
    status: str
    lower_bound: bool
    reason: str | None = None
    aggregation_level: str = "observation"
    initial_fault_evidence_ref: str | None = None
    trace_horizon_ref: str | None = None
    affected_step_ids: tuple[str, ...] = ()
    recovery_step_id: str | None = None


@dataclass(frozen=True)
class FPDDepthCount:
    """Frequency of a depth, kept separate by censoring status."""

    depth: int
    count: int


@dataclass(frozen=True)
class FPDReport:
    """Per-fault results and status-separated depth distributions."""

    results: tuple[FPDResult, ...]
    status: str
    evaluated_count: int
    unevaluable_count: int
    not_applicable_count: int
    reason: str | None = None
    total_fault_count: int = 0
    recovered_count: int = 0
    unrecovered_count: int = 0
    censored_count: int = 0
    recovered_depth_distribution: tuple[FPDDepthCount, ...] = ()
    unrecovered_depth_distribution: tuple[FPDDepthCount, ...] = ()
    censored_depth_distribution: tuple[FPDDepthCount, ...] = ()

    def to_dict(self) -> dict:
        """Return a JSON-serializable diagnostic report, including status-separated distributions."""
        return asdict(self)


class FaultPropagationDepth:
    """Evaluate fault propagation independently for every initial fault."""

    def compute(self, observations: Iterable[FPDFaultEvaluation]) -> FPDReport:
        results: list[FPDResult] = []
        seen_faults: set[tuple[str, str]] = set()

        for observation in observations:
            if not isinstance(observation, FPDFaultEvaluation):
                raise TypeError("FPD observations must be FPDFaultEvaluation instances.")
            key = (observation.trial_id, observation.fault_id)
            if key in seen_faults:
                raise ValueError(f"Duplicate FPD fault event: {key}")
            seen_faults.add(key)

            if not observation.eligible:
                results.append(FPDResult(
                    *key, None, "not_applicable", False,
                    "Fault event was not eligible for evaluation.",
                    initial_fault_evidence_ref=observation.initial_fault_evidence_ref,
                    trace_horizon_ref=observation.trace_horizon_ref,
                ))
                continue

            if not observation.fault_evidence_complete or not observation.trace_complete:
                reason = (
                    "Initial fault evidence was incomplete."
                    if not observation.fault_evidence_complete
                    else "Execution trace was incomplete."
                )
                results.append(FPDResult(
                    *key,
                    None,
                    "unevaluable",
                    False,
                    reason,
                    initial_fault_evidence_ref=observation.initial_fault_evidence_ref,
                    trace_horizon_ref=observation.trace_horizon_ref,
                ))
                continue

            depth = 0
            recovered = False
            recovery_step_id = None
            affected_step_ids: list[str] = []
            missing_reason = (
                "No downstream step evidence was available."
                if not observation.steps
                else None
            )
            for step in sorted(observation.steps, key=lambda item: item.sequence):
                if step.dependency_status == "unknown" or not step.dependency_evidence_ref:
                    missing_reason = "Dependency evidence was missing or ambiguous."
                    break

                # A recovery marker ends the chain. Its evidence must establish
                # restored correct behavior and that later work no longer relies
                # on the faulty state/output.
                if step.recovery_verified:
                    if not step.recovery_evidence_ref:
                        missing_reason = "Verified recovery evidence was unavailable."
                    else:
                        recovered = True
                        recovery_step_id = step.step_id
                    break

                if (
                    step.dependency_status == "dependent"
                    and not step.effect_evidence_ref
                ):
                    missing_reason = "Downstream effect/classification evidence was unavailable."
                    break
                if step.affected_by_fault is True:
                    depth += 1
                    affected_step_ids.append(step.step_id)

            common = {
                "initial_fault_evidence_ref": observation.initial_fault_evidence_ref,
                "trace_horizon_ref": observation.trace_horizon_ref,
                "affected_step_ids": tuple(affected_step_ids),
                "recovery_step_id": recovery_step_id,
            }
            if missing_reason:
                results.append(FPDResult(*key, None, "unevaluable", False, missing_reason, **common))
            elif recovered:
                results.append(FPDResult(*key, depth, "recovered", False, **common))
            else:
                status = "unrecovered" if observation.trace_ended else "censored"
                reason = (
                    "No verified recovery was observed before the completed trace horizon."
                    if observation.trace_ended
                    else "Trace ended before the evaluation horizon; observed depth is a lower bound."
                )
                results.append(FPDResult(*key, depth, status, True, reason, **common))

        counts = Counter(result.status for result in results)

        def distribution(status: str) -> tuple[FPDDepthCount, ...]:
            frequencies = Counter(
                result.depth for result in results
                if result.status == status and result.depth is not None
            )
            return tuple(FPDDepthCount(depth, frequencies[depth]) for depth in sorted(frequencies))

        evaluated = counts["recovered"] + counts["unrecovered"] + counts["censored"]
        if evaluated == 0:
            return FPDReport(
                results=tuple(results), status="not_applicable", evaluated_count=0,
                unevaluable_count=counts["unevaluable"],
                not_applicable_count=counts["not_applicable"],
                reason="No eligible, evaluable initial fault events were available.",
                total_fault_count=len(results),
            )

        return FPDReport(
            results=tuple(results), status="evaluated", evaluated_count=evaluated,
            unevaluable_count=counts["unevaluable"],
            not_applicable_count=counts["not_applicable"],
            total_fault_count=len(results), recovered_count=counts["recovered"],
            unrecovered_count=counts["unrecovered"], censored_count=counts["censored"],
            recovered_depth_distribution=distribution("recovered"),
            unrecovered_depth_distribution=distribution("unrecovered"),
            censored_depth_distribution=distribution("censored"),
        )

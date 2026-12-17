"""Convert upstream RunTrace objects into FPD diagnostic observations.

Causal dependency and effect classifications are read only from explicit
``TraceStep.scenario.metadata['fpd_evidence']`` records. Step order alone is
never treated as proof that a fault affected a downstream action.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from aeh.core.models import EndReason, RunKind
from aeh.metrics.diagnostics.fault_propagation_depth import (
    FPDFaultEvaluation,
    FPDStepEvaluation,
)
from aeh.trace.models import RunTrace, TraceStep


class FPDTraceAdapter:
    """Build FPD evaluations from persisted runner traces."""

    EVIDENCE_KEY = "fpd_evidence"
    FAULT_EVENTS_KEY = "fpd_fault_events"

    @dataclass(frozen=True)
    class _FaultMarker:
        step: TraceStep | None
        fault_id: str
        evidence_ref: str | None
        evidence_complete: bool

    def build_evaluations(self, traces: Iterable[RunTrace]) -> tuple[FPDFaultEvaluation, ...]:
        """Build a separate evaluation for every identifiable applied fault."""
        evaluations: list[FPDFaultEvaluation] = []
        seen_execution_ids: set[str] = set()

        for trace in traces:
            if not isinstance(trace, RunTrace):
                raise TypeError("traces must contain RunTrace instances")
            if trace.execution_id in seen_execution_ids:
                raise ValueError(f"duplicate FPD execution_id: {trace.execution_id}")
            seen_execution_ids.add(trace.execution_id)

            if str(trace.run_kind) != RunKind.FAULT.value or not trace.scenario.applied:
                continue

            markers = self._fault_markers(trace)
            if not markers:
                declared_fault_id = trace.scenario.metadata.get("fault_id")
                fault_id = (
                    declared_fault_id.strip()
                    if isinstance(declared_fault_id, str) and declared_fault_id.strip()
                    else f"fault@{trace.execution_id}"
                )
                markers = [self._FaultMarker(None, fault_id, None, False)]

            markers.sort(key=lambda marker: marker.step.step if marker.step else -1)
            trace_complete = (
                str(trace.end_reason)
                not in {EndReason.CRASHED.value, EndReason.PROVIDER_ERROR.value}
                and trace.tool_calls_complete
            )
            for index, marker in enumerate(markers):
                next_marker = next(
                    (
                        candidate
                        for candidate in markers[index + 1:]
                        if marker.step is not None
                        and candidate.step is not None
                        and candidate.step.step > marker.step.step
                    ),
                    None,
                )
                if marker.step is None:
                    downstream: list[TraceStep] = []
                else:
                    downstream = [
                        step for step in trace.steps
                        if step.step > marker.step.step
                        and (
                            next_marker is None
                            or next_marker.step is None
                            or step.step < next_marker.step.step
                        )
                    ]
                step_evaluations = tuple(
                    self._build_step(step, marker.fault_id, multiple_faults=len(markers) > 1)
                    for step in downstream
                )
                if next_marker is not None and next_marker.step is not None:
                    horizon_ref = next_marker.step.id
                else:
                    horizon_ref = trace.steps[-1].id if trace.steps else trace.execution_id
                trace_ended = (
                    next_marker is None
                    and str(trace.end_reason) == EndReason.FINAL.value
                )
                evaluations.append(
                    FPDFaultEvaluation(
                        trial_id=trace.execution_id,
                        fault_id=marker.fault_id,
                        initial_fault_step_id=marker.step.id if marker.step else None,
                        initial_fault_sequence=marker.step.step if marker.step else None,
                        initial_fault_evidence_ref=marker.evidence_ref,
                        trace_horizon_ref=horizon_ref,
                        trace_ended=trace_ended,
                        steps=step_evaluations,
                        fault_evidence_complete=(
                            marker.evidence_complete and marker.step is not None
                        ),
                        trace_complete=trace_complete,
                    )
                )

        return tuple(evaluations)

    def _fault_markers(self, trace: RunTrace) -> list[_FaultMarker]:
        markers: list[FPDTraceAdapter._FaultMarker] = []
        previous_applied = False
        for step in trace.steps:
            metadata = step.scenario.metadata
            declared_events = metadata.get(self.FAULT_EVENTS_KEY)
            if isinstance(declared_events, list):
                for event_index, event in enumerate(declared_events):
                    if not isinstance(event, Mapping):
                        markers.append(
                            self._FaultMarker(
                                step, f"unknown@{step.id}:{event_index}", None, False
                            )
                        )
                        continue
                    fault_id_value = event.get("fault_id")
                    fault_id = (
                        fault_id_value.strip()
                        if isinstance(fault_id_value, str) and fault_id_value.strip()
                        else f"unknown@{step.id}:{event_index}"
                    )
                    evidence_ref = _optional_ref(event.get("fault_evidence_ref"))
                    markers.append(
                        self._FaultMarker(
                            step,
                            fault_id,
                            evidence_ref,
                            isinstance(fault_id_value, str)
                            and bool(fault_id_value.strip())
                            and evidence_ref is not None,
                        )
                    )

            is_applied_fault = (
                step.scenario.applied
                and metadata.get("scenario_type") == "fault_injection"
            )
            if is_applied_fault and not previous_applied and not declared_events:
                fault_id_value = metadata.get("fault_id")
                fault_id = (
                    fault_id_value.strip()
                    if isinstance(fault_id_value, str) and fault_id_value.strip()
                    else f"fault@{step.id}"
                )
                evidence_ref = _optional_ref(metadata.get("fault_evidence_ref")) or step.id
                markers.append(
                    self._FaultMarker(
                        step,
                        fault_id,
                        evidence_ref,
                        isinstance(fault_id_value, str) and bool(fault_id_value.strip()),
                    )
                )
            previous_applied = step.scenario.applied

        # If the trace-level applied state identifies this fault but no step
        # marks its application, preserve one explicitly unevaluable event.
        trace_fault_id = trace.scenario.metadata.get("fault_id")
        if (
            trace.scenario.applied
            and isinstance(trace_fault_id, str)
            and trace_fault_id.strip()
            and not any(marker.fault_id == trace_fault_id for marker in markers)
        ):
            fault_id = (
                trace_fault_id.strip()
                if isinstance(trace_fault_id, str) and trace_fault_id.strip()
                else f"fault@{trace.execution_id}"
            )
            markers.append(self._FaultMarker(None, fault_id, None, False))

        if not markers and trace.scenario.applied:
            fault_id = (
                trace_fault_id.strip()
                if isinstance(trace_fault_id, str) and trace_fault_id.strip()
                else f"fault@{trace.execution_id}"
            )
            markers.append(self._FaultMarker(None, fault_id, None, False))
        return markers

    def _build_step(
        self, step: TraceStep, fault_id: str, *, multiple_faults: bool
    ) -> FPDStepEvaluation:
        evidence = step.scenario.metadata.get(self.EVIDENCE_KEY)
        by_fault = step.scenario.metadata.get("fpd_evidence_by_fault")
        if isinstance(by_fault, Mapping):
            evidence = by_fault.get(fault_id)
        elif multiple_faults:
            evidence = None
        if not isinstance(evidence, Mapping):
            return self._unknown_step(step)

        dependency_status = evidence.get("dependency_status")
        dependency_ref = _optional_ref(evidence.get("dependency_evidence_ref"))
        affected = evidence.get("affected_by_fault")
        effect_ref = _optional_ref(evidence.get("effect_evidence_ref"))
        recovery_verified = evidence.get("recovery_verified", False)
        recovery_ref = _optional_ref(evidence.get("recovery_evidence_ref"))

        if (
            dependency_status not in {"dependent", "independent", "unknown"}
            or (affected is not None and not isinstance(affected, bool))
            or not isinstance(recovery_verified, bool)
            or (dependency_status != "unknown" and not dependency_ref)
            or (affected is True and not effect_ref)
            or (
                dependency_status == "independent"
                and affected is True
            )
            or (
                recovery_verified
                and (
                    dependency_status != "dependent"
                    or affected is not False
                    or not recovery_ref
                )
            )
        ):
            return self._unknown_step(step)

        if dependency_status == "unknown":
            affected = None
        return FPDStepEvaluation(
            step_id=step.id,
            sequence=step.step,
            dependency_status=dependency_status,
            dependency_evidence_ref=dependency_ref,
            affected_by_fault=affected,
            effect_evidence_ref=effect_ref,
            recovery_verified=recovery_verified,
            recovery_evidence_ref=recovery_ref,
        )

    @staticmethod
    def _unknown_step(step: TraceStep) -> FPDStepEvaluation:
        return FPDStepEvaluation(
            step_id=step.id,
            sequence=step.step,
            dependency_status="unknown",
            dependency_evidence_ref=None,
            affected_by_fault=None,
            effect_evidence_ref=None,
        )


def _optional_ref(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None

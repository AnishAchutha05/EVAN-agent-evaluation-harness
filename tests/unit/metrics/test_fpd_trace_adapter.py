import pytest

from aeh.metrics.diagnostics.fault_propagation_depth import FaultPropagationDepth
from aeh.metrics.diagnostics.fpd_trace_adapter import FPDTraceAdapter
from aeh.trace.models import RunTrace, ScenarioState, TraceStep


def make_trace(
    *,
    execution_id="exec-1",
    applied=True,
    end_reason="final",
    downstream_metadata=None,
):
    trace = RunTrace(
        run_id="run-1",
        architecture="test-agent",
        task_id="task-1",
        run_idx=0,
        run_kind="fault",
        scenario=ScenarioState(
            applied=applied,
            metadata={"scenario_type": "fault_injection", "fault_id": "fault-1"},
        ),
        end_reason=end_reason,
        execution_id=execution_id,
    )
    trace.steps = [
        TraceStep(
            execution_id=trace.execution_id,
            step=1,
            run_kind="fault",
            scenario=ScenarioState(
                applied=applied,
                metadata={"scenario_type": "fault_injection", "fault_id": "fault-1"},
            ),
        ),
        TraceStep(
            execution_id=trace.execution_id,
            step=2,
            run_kind="fault",
            scenario=ScenarioState(
                metadata={
                    "fpd_evidence": downstream_metadata
                    if downstream_metadata is not None
                    else {}
                }
            ),
        ),
    ]
    return trace


def test_trace_adapter_uses_explicit_effect_evidence_only():
    evidence = {
        "dependency_status": "dependent",
        "dependency_evidence_ref": "dep-ref-1",
        "affected_by_fault": True,
        "effect_evidence_ref": "effect-ref-1",
    }
    trace = make_trace(downstream_metadata=evidence)

    evaluations = FPDTraceAdapter().build_evaluations([trace])

    assert len(evaluations) == 1
    evaluation = evaluations[0]
    assert evaluation.fault_id == "fault-1"
    assert evaluation.initial_fault_step_id == trace.steps[0].id
    assert evaluation.initial_fault_evidence_ref == trace.steps[0].id
    assert evaluation.trace_horizon_ref == trace.steps[-1].id
    assert evaluation.steps[0].affected_by_fault is True
    assert evaluation.steps[0].effect_evidence_ref == "effect-ref-1"

    report = FaultPropagationDepth().compute(evaluations)
    assert report.results[0].depth == 1
    assert report.results[0].status == "unrecovered"


def test_missing_causal_evidence_is_not_invented():
    evaluation = FPDTraceAdapter().build_evaluations([make_trace()])[0]

    assert evaluation.steps[0].dependency_status == "unknown"
    assert evaluation.steps[0].affected_by_fault is None
    result = FaultPropagationDepth().compute([evaluation]).results[0]
    assert result.status == "unevaluable"
    assert result.depth is None


def test_unapplied_fault_does_not_create_an_fpd_observation():
    assert FPDTraceAdapter().build_evaluations([make_trace(applied=False)]) == ()


def test_non_final_trace_is_censored_not_reported_as_complete():
    trace = make_trace(
        end_reason="max_steps",
        downstream_metadata={
            "dependency_status": "independent",
            "dependency_evidence_ref": "dep-ref-1",
            "affected_by_fault": False,
        },
    )

    evaluation = FPDTraceAdapter().build_evaluations([trace])[0]
    result = FaultPropagationDepth().compute([evaluation]).results[0]

    assert evaluation.trace_ended is False
    assert result.status == "censored"
    assert result.lower_bound is True


def test_malformed_causal_evidence_is_not_trusted():
    trace = make_trace(
        downstream_metadata={
            "dependency_status": "dependent",
            "dependency_evidence_ref": "dep-ref-1",
            "affected_by_fault": True,
            "effect_evidence_ref": None,
        }
    )

    step = FPDTraceAdapter().build_evaluations([trace])[0].steps[0]
    assert step.dependency_status == "unknown"
    assert step.affected_by_fault is None


def test_recovery_claim_without_known_dependency_is_not_trusted():
    trace = make_trace(
        downstream_metadata={
            "dependency_status": "unknown",
            "affected_by_fault": None,
            "recovery_verified": True,
            "recovery_evidence_ref": "recovery-ref",
        }
    )

    step = FPDTraceAdapter().build_evaluations([trace])[0].steps[0]
    assert step.dependency_status == "unknown"
    assert step.recovery_verified is False


def test_applied_fault_without_locatable_step_is_retained_as_unevaluable():
    trace = make_trace()
    trace.steps[0].scenario = ScenarioState(applied=True, metadata={})

    evaluations = FPDTraceAdapter().build_evaluations([trace])
    report = FaultPropagationDepth().compute(evaluations)

    assert len(evaluations) == 1
    assert evaluations[0].fault_evidence_complete is False
    assert report.results[0].status == "unevaluable"
    assert report.results[0].depth is None


def test_incomplete_execution_is_unevaluable_not_censored():
    trace = make_trace(end_reason="provider_error")
    trace.steps[1].scenario = ScenarioState(
        metadata={
            "fpd_evidence": {
                "dependency_status": "independent",
                "dependency_evidence_ref": "dep-ref",
                "affected_by_fault": False,
            }
        }
    )

    evaluation = FPDTraceAdapter().build_evaluations([trace])[0]
    result = FaultPropagationDepth().compute([evaluation]).results[0]

    assert evaluation.trace_complete is False
    assert result.status == "unevaluable"
    assert result.depth is None


def test_non_trace_input_is_rejected():
    with pytest.raises(TypeError, match="RunTrace"):
        FPDTraceAdapter().build_evaluations(["not-a-trace"])


def test_duplicate_trace_execution_ids_are_rejected():
    trace = make_trace()
    duplicate = make_trace()
    with pytest.raises(ValueError, match="duplicate FPD execution_id"):
        FPDTraceAdapter().build_evaluations([trace, duplicate])


def test_multiple_fault_events_in_one_trace_are_evaluated_independently():
    trace = make_trace()
    trace.scenario.metadata["fault_id"] = "fault-a"
    trace.steps = [
        TraceStep(
            execution_id=trace.execution_id,
            step=1,
            run_kind="fault",
            scenario=ScenarioState(
                applied=True,
                metadata={"scenario_type": "fault_injection", "fault_id": "fault-a"},
            ),
        ),
        TraceStep(
            execution_id=trace.execution_id,
            step=2,
            run_kind="fault",
            scenario=ScenarioState(
                applied=True,
                metadata={
                    "fpd_evidence_by_fault": {
                        "fault-a": {
                            "dependency_status": "dependent",
                            "dependency_evidence_ref": "dep-a",
                            "affected_by_fault": True,
                            "effect_evidence_ref": "effect-a",
                        }
                    }
                },
            ),
        ),
        TraceStep(
            execution_id=trace.execution_id,
            step=3,
            run_kind="fault",
            scenario=ScenarioState(
                applied=True,
                metadata={
                    "scenario_type": "fault_injection",
                    "fpd_fault_events": [
                        {"fault_id": "fault-b", "fault_evidence_ref": "fault-b-ref"}
                    ],
                },
            ),
        ),
        TraceStep(
            execution_id=trace.execution_id,
            step=4,
            run_kind="fault",
            scenario=ScenarioState(
                applied=True,
                metadata={
                    "fpd_evidence_by_fault": {
                        "fault-b": {
                            "dependency_status": "dependent",
                            "dependency_evidence_ref": "dep-b",
                            "affected_by_fault": True,
                            "effect_evidence_ref": "effect-b",
                        }
                    }
                },
            ),
        ),
    ]

    evaluations = FPDTraceAdapter().build_evaluations([trace])
    results = FaultPropagationDepth().compute(evaluations).results

    assert [evaluation.fault_id for evaluation in evaluations] == ["fault-a", "fault-b"]
    assert [step.step_id for step in evaluations[0].steps] == [trace.steps[1].id]
    assert [step.step_id for step in evaluations[1].steps] == [trace.steps[3].id]
    assert evaluations[0].trace_ended is False
    assert evaluations[1].trace_ended is True
    assert [(result.depth, result.status) for result in results] == [
        (1, "censored"),
        (1, "unrecovered"),
    ]


def test_same_step_fault_events_use_only_their_keyed_causal_evidence():
    trace = make_trace()
    trace.scenario.metadata["fault_id"] = "fault-a"
    trace.steps[0].scenario = ScenarioState(
        applied=True,
        metadata={
            "scenario_type": "fault_injection",
            "fault_id": "fault-a",
            "fpd_fault_events": [
                {"fault_id": "fault-a", "fault_evidence_ref": "fault-a-ref"},
                {"fault_id": "fault-b", "fault_evidence_ref": "fault-b-ref"},
            ],
        },
    )
    trace.steps[1].scenario = ScenarioState(
        applied=True,
        metadata={
            "fpd_evidence_by_fault": {
                fault_id: {
                    "dependency_status": "dependent",
                    "dependency_evidence_ref": f"dep-{fault_id}",
                    "affected_by_fault": True,
                    "effect_evidence_ref": f"effect-{fault_id}",
                }
                for fault_id in ("fault-a", "fault-b")
            }
        },
    )

    evaluations = FPDTraceAdapter().build_evaluations([trace])
    results = FaultPropagationDepth().compute(evaluations).results

    assert [evaluation.fault_id for evaluation in evaluations] == ["fault-a", "fault-b"]
    assert all(len(evaluation.steps) == 1 for evaluation in evaluations)
    assert [(result.depth, result.status) for result in results] == [
        (1, "unrecovered"),
        (1, "unrecovered"),
    ]

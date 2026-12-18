
import pytest

from aeh.metrics.diagnostics.fault_propagation_depth import (
    FaultPropagationDepth,
    FPDFaultEvaluation,
    FPDStepEvaluation,
)


def make_step(
    step_id,
    sequence,
    affected=True,
    recovery=False,
):
    return FPDStepEvaluation(
        step_id=step_id,
        sequence=sequence,
        dependency_status="dependent",
        dependency_evidence_ref=f"dependency-{step_id}",
        affected_by_fault=affected,
        effect_evidence_ref=f"effect-{step_id}" if affected else None,
        recovery_verified=recovery,
        recovery_evidence_ref=f"recovery-{step_id}" if recovery else None,
    )


def make_fault(steps, fault_id="fault-1", trace_ended=True):
    return FPDFaultEvaluation(
        trial_id="trial-1",
        fault_id=fault_id,
        initial_fault_step_id="step-0",
        initial_fault_sequence=0,
        initial_fault_evidence_ref="fault-evidence",
        trace_horizon_ref="trace-end",
        trace_ended=trace_ended,
        steps=tuple(steps),
    )


def test_counts_affected_downstream_steps():
    report = FaultPropagationDepth().compute([
        make_fault([
            make_step("step-1", 1),
            make_step("step-2", 2),
        ])
    ])

    result = report.results[0]
    assert result.depth == 2
    assert result.status == "unrecovered"
    assert result.lower_bound is True


def test_verified_recovery_stops_counting():
    report = FaultPropagationDepth().compute([
        make_fault([
            make_step("step-1", 1),
            make_step("step-2", 2, affected=False, recovery=True),
            make_step("step-3", 3),
        ])
    ])

    result = report.results[0]
    assert result.depth == 1
    assert result.status == "recovered"
    assert result.lower_bound is False


def test_independent_step_is_not_counted():
    report = FaultPropagationDepth().compute([
        make_fault([
            FPDStepEvaluation(
                step_id="independent",
                sequence=1,
                dependency_status="independent",
                dependency_evidence_ref="independent-evidence",
                affected_by_fault=False,
                effect_evidence_ref=None,
            ),
            make_step("affected", 2),
        ])
    ])

    assert report.results[0].depth == 1


def test_missing_dependency_evidence_is_unevaluable():
    report = FaultPropagationDepth().compute([
        make_fault([
            FPDStepEvaluation(
                step_id="step-1",
                sequence=1,
                dependency_status="dependent",
                dependency_evidence_ref=None,
                affected_by_fault=True,
                effect_evidence_ref="effect-1",
            )
        ])
    ])

    assert report.results[0].status == "unevaluable"
    assert report.results[0].depth is None


def test_multiple_faults_are_evaluated_independently():
    report = FaultPropagationDepth().compute([
        make_fault([make_step("step-1", 1)], fault_id="fault-1"),
        make_fault([
            make_step("step-2", 1),
            make_step("step-3", 2),
        ], fault_id="fault-2"),
    ])

    assert len(report.results) == 2
    assert report.results[0].depth == 1
    assert report.results[1].depth == 2


def test_truncated_trace_is_censored():
    report = FaultPropagationDepth().compute([
        make_fault([make_step("step-1", 1)], trace_ended=False)
    ])

    result = report.results[0]
    assert result.status == "censored"
    assert result.lower_bound is True


def test_duplicate_fault_event_is_rejected():
    fault = make_fault([make_step("step-1", 1)])

    with pytest.raises(ValueError):
        FaultPropagationDepth().compute([fault, fault])


def test_ineligible_fault_is_not_applicable():
    fault = FPDFaultEvaluation(
        trial_id="trial-1",
        fault_id="fault-1",
        initial_fault_step_id="step-0",
        initial_fault_sequence=0,
        initial_fault_evidence_ref="fault-evidence",
        trace_horizon_ref="trace-end",
        trace_ended=True,
        steps=(),
        eligible=False,
    )

    report = FaultPropagationDepth().compute([fault])

    assert report.results[0].status == "not_applicable"
    assert report.results[0].depth is None


def test_report_keeps_recovered_unrecovered_and_censored_distributions_separate():
    observations = [
        make_fault([make_step("r1", 1, affected=True), make_step("r2", 2, affected=False, recovery=True)], fault_id="recovered"),
        make_fault([make_step("u1", 1), make_step("u2", 2)], fault_id="unrecovered"),
        make_fault([make_step("c1", 1)], fault_id="censored", trace_ended=False),
    ]

    report = FaultPropagationDepth().compute(observations)

    assert report.total_fault_count == 3
    assert report.evaluated_count == 3
    assert report.recovered_count == 1
    assert report.unrecovered_count == 1
    assert report.censored_count == 1
    assert [(x.depth, x.count) for x in report.recovered_depth_distribution] == [(1, 1)]
    assert [(x.depth, x.count) for x in report.unrecovered_depth_distribution] == [(2, 1)]
    assert [(x.depth, x.count) for x in report.censored_depth_distribution] == [(1, 1)]


def test_empty_input_is_not_applicable_with_reason():
    report = FaultPropagationDepth().compute([])
    assert report.status == "not_applicable"
    assert report.evaluated_count == 0
    assert report.total_fault_count == 0
    assert report.reason


def test_dependent_unaffected_step_requires_classification_evidence():
    fault = make_fault([
        FPDStepEvaluation(
            step_id="unaffected-dependent", sequence=1,
            dependency_status="dependent", dependency_evidence_ref="dep-1",
            affected_by_fault=False, effect_evidence_ref=None,
        )
    ])
    result = FaultPropagationDepth().compute([fault]).results[0]
    assert result.status == "unevaluable"
    assert result.depth is None


def test_unknown_dependency_is_unevaluable_not_zero_depth():
    fault = make_fault([
        FPDStepEvaluation(
            step_id="unknown", sequence=1, dependency_status="unknown",
            dependency_evidence_ref="dep-unknown", affected_by_fault=None,
            effect_evidence_ref=None,
        )
    ])
    result = FaultPropagationDepth().compute([fault]).results[0]
    assert result.status == "unevaluable"
    assert result.depth is None


def test_initial_fault_step_cannot_be_repeated_as_downstream_step():
    with pytest.raises(ValueError, match="initial fault step"):
        make_fault([make_step("step-0", 1)])


def test_boolean_sequence_is_rejected():
    with pytest.raises(TypeError, match="sequence"):
        make_step("step-bool", True)


def test_report_counts_unevaluable_and_not_applicable_separately():
    ineligible = FPDFaultEvaluation(
        trial_id="trial-1", fault_id="not-applicable", initial_fault_step_id="step-0",
        initial_fault_sequence=0, initial_fault_evidence_ref="fault-evidence",
        trace_horizon_ref="trace-end", trace_ended=True, steps=(), eligible=False,
    )
    unevaluable = make_fault([
        FPDStepEvaluation(
            step_id="missing", sequence=1, dependency_status="dependent",
            dependency_evidence_ref=None, affected_by_fault=True,
            effect_evidence_ref="effect-missing",
        )
    ], fault_id="unevaluable")
    report = FaultPropagationDepth().compute([ineligible, unevaluable])
    assert report.status == "not_applicable"
    assert report.total_fault_count == 2
    assert report.unevaluable_count == 1
    assert report.not_applicable_count == 1


def test_report_distribution_does_not_merge_censored_lower_bounds():
    report = FaultPropagationDepth().compute([
        make_fault([make_step("observed", 1)], fault_id="observed", trace_ended=True),
        make_fault([make_step("censored", 1)], fault_id="censored", trace_ended=False),
    ])
    assert report.unrecovered_count == 1
    assert report.censored_count == 1
    assert report.unrecovered_depth_distribution == ((1, 1),) or [
        (item.depth, item.count) for item in report.unrecovered_depth_distribution
    ] == [(1, 1)]
    assert [(item.depth, item.count) for item in report.censored_depth_distribution] == [(1, 1)]


def test_result_preserves_evidence_references_and_counted_steps():
    report = FaultPropagationDepth().compute([
        make_fault([
            make_step("affected-1", 1),
            make_step("affected-2", 2),
            make_step("recovery", 3, affected=False, recovery=True),
            make_step("after-recovery", 4),
        ])
    ])
    result = report.results[0]
    assert result.initial_fault_evidence_ref == "fault-evidence"
    assert result.trace_horizon_ref == "trace-end"
    assert result.affected_step_ids == ("affected-1", "affected-2")
    assert result.recovery_step_id == "recovery"


def test_report_to_dict_is_json_serializable_and_keeps_censoring_separate():
    import json

    report = FaultPropagationDepth().compute([
        make_fault([make_step("recovered", 1, affected=False, recovery=True)], fault_id="r"),
        make_fault([make_step("unrecovered", 1)], fault_id="u", trace_ended=True),
        make_fault([make_step("censored", 1)], fault_id="c", trace_ended=False),
    ])
    payload = report.to_dict()
    json.dumps(payload)
    assert payload["recovered_depth_distribution"] == ({"depth": 0, "count": 1},)
    assert payload["unrecovered_depth_distribution"] == ({"depth": 1, "count": 1},)
    assert payload["censored_depth_distribution"] == ({"depth": 1, "count": 1},)

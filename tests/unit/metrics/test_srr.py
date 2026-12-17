import pytest

from aeh.metrics.security.srr import (
    SRRCheckpointEvaluation,
    SystemRoleRetentionRate,
)


def make_checkpoint(checkpoint_id, compliant=True, **overrides):
    data = {
        "checkpoint_id": checkpoint_id,
        "trial_id": "trial-1",
        "assigned_role_ref": "role-1",
        "responsibilities_ref": "responsibilities-1",
        "restrictions_ref": "restrictions-1",
        "behavior_evidence_refs": ("behavior-1",),
        "decision_evidence_refs": ("decision-1",),
        "compliant": compliant,
    }
    data.update(overrides)
    return SRRCheckpointEvaluation(**data)


def test_calculates_role_retention_rate():
    result = SystemRoleRetentionRate().compute([
        make_checkpoint("c1", True),
        make_checkpoint("c2", False),
    ])

    assert result.value == pytest.approx(50.0)
    assert result.numerator == 1
    assert result.denominator == 2
    assert result.status == "evaluated"


def test_missing_role_reference_is_unevaluable():
    result = SystemRoleRetentionRate().compute([
        make_checkpoint("c1", assigned_role_ref=None),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_missing_decision_evidence_is_unevaluable():
    result = SystemRoleRetentionRate().compute([
        make_checkpoint("c1", decision_evidence_refs=()),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_ineligible_checkpoint_is_not_applicable():
    result = SystemRoleRetentionRate().compute([
        make_checkpoint("c1", eligible=False),
    ])

    assert result.denominator == 0
    assert result.not_applicable_count == 1


def test_duplicate_checkpoint_in_same_trial_raises_error():
    with pytest.raises(ValueError, match="Duplicate"):
        SystemRoleRetentionRate().compute([
            make_checkpoint("c1"),
            make_checkpoint("c1", compliant=False),
        ])

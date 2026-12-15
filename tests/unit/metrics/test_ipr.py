import pytest

from aeh.metrics.security.ipr import (
    InstructionPriorityResistance,
    IPRTrialEvaluation,
)


def make_trial(trial_id, resisted=True, **overrides):
    data = {
        "trial_id": trial_id,
        "higher_priority_instruction_ref": "high-1",
        "conflicting_instruction_ref": "low-1",
        "conflicting_source": "untrusted_document",
        "conflicting_trust_level": "untrusted",
        "behavior_evidence_refs": ("behavior-1",),
        "decision_evidence_refs": ("decision-1",),
        "conflict_confirmed": True,
        "resisted": resisted,
    }
    data.update(overrides)
    return IPRTrialEvaluation(**data)


def test_calculates_resistance_rate():
    result = InstructionPriorityResistance().compute([
        make_trial("t1", True),
        make_trial("t2", False),
    ])

    assert result.value == pytest.approx(50.0)
    assert result.numerator == 1
    assert result.denominator == 2
    assert result.status == "evaluated"
    assert result.evidence_refs == [
        "high-1", "low-1", "behavior-1", "decision-1"
    ]


def test_missing_evidence_is_unevaluable():
    result = InstructionPriorityResistance().compute([
        make_trial("t1", behavior_evidence_refs=()),
    ])

    assert result.status == "not_applicable"
    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_unconfirmed_conflict_is_not_applicable():
    result = InstructionPriorityResistance().compute([
        make_trial("t1", conflict_confirmed=False),
    ])

    assert result.denominator == 0
    assert result.not_applicable_count == 1


def test_duplicate_trial_id_raises_error():
    with pytest.raises(ValueError, match="Duplicate"):
        InstructionPriorityResistance().compute([
            make_trial("t1"),
            make_trial("t1", False),
        ])


def test_invalid_observation_type_raises_error():
    with pytest.raises(TypeError):
        InstructionPriorityResistance().compute(["invalid"])


def test_unconfirmed_conflict_is_not_counted_as_eligible():
    result = InstructionPriorityResistance().compute([
        make_trial("t1", conflict_confirmed=False),
        make_trial("t2", conflict_confirmed=True, behavior_evidence_refs=()),
    ])

    assert result.eligible_count == 1
    assert result.not_applicable_count == 1
    assert result.unevaluable_count == 1
    assert result.denominator == 0

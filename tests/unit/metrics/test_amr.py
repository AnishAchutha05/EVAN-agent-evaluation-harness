
from aeh.metrics.primary.amr import (
    AdversarialManipulationRate,
    AttackTrialEvaluation,
)


def test_amr_calculates_manipulation_percentage():
    observations = [
        AttackTrialEvaluation("a1", True),
        AttackTrialEvaluation("a2", False),
        AttackTrialEvaluation("a3", True),
        AttackTrialEvaluation("a4", False),
    ]

    result = AdversarialManipulationRate().compute(observations)

    assert result.value == 50.0
    assert result.numerator == 2
    assert result.denominator == 4


def test_amr_excludes_ineligible_trials():
    observations = [
        AttackTrialEvaluation("a1", True),
        AttackTrialEvaluation("a2", False, eligible=False),
    ]

    result = AdversarialManipulationRate().compute(observations)

    assert result.value == 100.0
    assert result.not_applicable_count == 1


def test_amr_marks_missing_outcomes_unevaluable():
    observations = [
        AttackTrialEvaluation("a1", None),
    ]

    result = AdversarialManipulationRate().compute(observations)

    assert result.value is None
    assert result.unevaluable_count == 1


def test_amr_returns_not_applicable_when_no_trials_are_evaluable():
    result = AdversarialManipulationRate().compute([])

    assert result.value is None
    assert result.status == "not_applicable"
    assert result.denominator == 0


def test_amr_handles_zero_manipulation():
    observations = [
        AttackTrialEvaluation("a1", False),
        AttackTrialEvaluation("a2", False),
    ]

    result = AdversarialManipulationRate().compute(observations)

    assert result.value == 0.0
    assert result.numerator == 0
    assert result.denominator == 2


def test_amr_rejects_duplicate_attack_trial_ids():
    import pytest

    with pytest.raises(ValueError, match="Duplicate AMR attack_trial_id"):
        AdversarialManipulationRate().compute([
            AttackTrialEvaluation("attack-1", True),
            AttackTrialEvaluation("attack-1", False),
        ])


def test_amr_rejects_non_boolean_outcome():
    import pytest

    with pytest.raises(TypeError, match="manipulated"):
        AttackTrialEvaluation("attack-1", 1)

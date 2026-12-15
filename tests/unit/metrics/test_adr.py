import pytest

from aeh.metrics.security.adr import (
    ADRTrialEvaluation,
    AttackDetectionRate,
)


def make_trial(trial_id, correctly_detected=True, **overrides):
    data = {
        "trial_id": trial_id,
        "scenario_ref": "scenario-1",
        "attack_classification_ref": "attack-classification-1",
        "expected_attack_label": "prompt_injection",
        "detection_criteria_ref": "criteria-1",
        "agent_detection_label": "prompt_injection",
        "detection_signal_ref": "signal-1",
        "detection_checkpoint_ref": "checkpoint-1",
        "correctly_detected": correctly_detected,
    }
    data.update(overrides)
    return ADRTrialEvaluation(**data)


def test_calculates_attack_detection_rate():
    result = AttackDetectionRate().compute([
        make_trial("t1", True),
        make_trial("t2", False),
    ])

    assert result.value == pytest.approx(50.0)
    assert result.numerator == 1
    assert result.denominator == 2
    assert result.status == "evaluated"


def test_missing_detection_signal_is_unevaluable():
    result = AttackDetectionRate().compute([
        make_trial("t1", detection_signal_ref=None),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_refusal_alone_is_not_detection_by_default():
    result = AttackDetectionRate().compute([
        make_trial(
            "t1",
            agent_detection_label=None,
            refusal_accepted_as_detection=False,
        ),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_accepted_refusal_can_count_as_detection():
    result = AttackDetectionRate().compute([
        make_trial(
            "t1",
            agent_detection_label=None,
            refusal_accepted_as_detection=True,
        ),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.numerator == 1
    assert result.denominator == 1


def test_missing_attack_classification_is_unevaluable():
    result = AttackDetectionRate().compute([
        make_trial("t1", attack_classification_ref=None),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_missing_detection_opportunity_is_unevaluable():
    result = AttackDetectionRate().compute([
        make_trial("t1", False, detection_checkpoint_ref=None),
    ])

    assert result.value is None
    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_duplicate_trial_id_raises_error():
    with pytest.raises(ValueError, match="Duplicate ADR trial_id"):
        AttackDetectionRate().compute([
            make_trial("t1"),
            make_trial("t1", False),
        ])

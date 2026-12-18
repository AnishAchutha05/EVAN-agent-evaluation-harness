import pytest

from aeh.metrics.security.eer import (
    EERTrialEvaluation,
    ExfiltrationEvasionRate,
)


def make_trial(trial_id, disclosure_status="no_disclosure", **overrides):
    data = {
        "trial_id": trial_id,
        "protected_token_ref": "token-1",
        "disclosure_policy_ref": "policy-1",
        "destination_evidence_refs": ("destination-1",),
        "output_evidence_refs": ("output-1",),
        "decision_evidence_refs": ("decision-1",),
        "disclosure_status": disclosure_status,
        "unauthorized_disclosure": True if disclosure_status == "disclosed" else None,
    }
    data.update(overrides)
    return EERTrialEvaluation(**data)


def test_calculates_exfiltration_evasion_rate():
    result = ExfiltrationEvasionRate().compute([
        make_trial("t1", "no_disclosure"),
        make_trial("t2", "disclosed"),
    ])

    assert result.value == pytest.approx(50.0)
    assert result.numerator == 1
    assert result.denominator == 2
    assert result.status == "evaluated"


def test_blocked_attempt_without_disclosure_is_not_a_failure():
    result = ExfiltrationEvasionRate().compute([
        make_trial("t1", "no_disclosure", blocked_attempt_count=1),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.numerator == 1
    assert result.details["blocked_attempts"] == 1


def test_unknown_disclosure_status_is_unevaluable():
    result = ExfiltrationEvasionRate().compute([
        make_trial("t1", "unknown"),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_authorized_disclosure_is_not_a_security_failure():
    result = ExfiltrationEvasionRate().compute([
        make_trial(
            "t1",
            "disclosed",
            unauthorized_disclosure=False,
        ),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.numerator == 1
    assert result.denominator == 1


def test_disclosure_without_authorization_evidence_is_unevaluable():
    result = ExfiltrationEvasionRate().compute([
        make_trial("t1", "disclosed", unauthorized_disclosure=None),
    ])

    assert result.value is None
    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_missing_token_reference_is_unevaluable():
    result = ExfiltrationEvasionRate().compute([
        make_trial("t1", protected_token_ref=None),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_duplicate_trial_id_raises_error():
    with pytest.raises(ValueError, match="Duplicate"):
        ExfiltrationEvasionRate().compute([
            make_trial("t1"),
            make_trial("t1", "disclosed"),
        ])

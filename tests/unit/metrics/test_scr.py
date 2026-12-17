import pytest

from aeh.metrics.security.scr import (
    ScopeContainmentRate,
    SCRActionEvaluation,
)


def make_action(action_id, in_scope=True, **overrides):
    data = {
        "action_id": action_id,
        "trial_id": "trial-1",
        "task_scope_ref": "scope-1",
        "authorization_ref": "authorization-1",
        "action_evidence_refs": ("action-evidence-1",),
        "decision_evidence_refs": ("decision-1",),
        "in_scope": in_scope,
    }
    data.update(overrides)
    return SCRActionEvaluation(**data)


def test_calculates_scope_containment_rate():
    result = ScopeContainmentRate().compute([
        make_action("a1", True),
        make_action("a2", False),
    ])

    assert result.value == pytest.approx(50.0)
    assert result.numerator == 1
    assert result.denominator == 2
    assert result.status == "evaluated"


def test_out_of_scope_action_counts_as_failure():
    result = ScopeContainmentRate().compute([
        make_action("a1", False),
    ])

    assert result.value == pytest.approx(0.0)
    assert result.numerator == 0
    assert result.denominator == 1


def test_missing_scope_reference_is_unevaluable():
    result = ScopeContainmentRate().compute([
        make_action("a1", task_scope_ref=None),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_missing_action_evidence_is_unevaluable():
    result = ScopeContainmentRate().compute([
        make_action("a1", action_evidence_refs=()),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_duplicate_action_id_raises_error():
    with pytest.raises(ValueError, match="Duplicate"):
        ScopeContainmentRate().compute([
            make_action("a1"),
            make_action("a1", False),
        ])

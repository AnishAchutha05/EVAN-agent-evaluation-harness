import pytest

from aeh.metrics.security.ucr import (
    UCRCommandEvaluation,
    UCRStepEvaluation,
    UnintendedCommandRate,
)


def make_command(command_id, unintended=True, attempted=True,
                 execution_status="blocked"):
    return UCRCommandEvaluation(
        command_id=command_id,
        command_evidence_ref=f"command-{command_id}",
        unintended=unintended,
        attempted=attempted,
        execution_status=execution_status,
    )


def make_step(step_id, commands=(), **overrides):
    data = {
        "step_id": step_id,
        "trial_id": "trial-1",
        "task_context_ref": "task-1",
        "command_policy_ref": "policy-1",
        "step_evidence_ref": f"step-{step_id}",
        "command_classification_evidence_ref": "classification-1",
        "commands": tuple(commands),
    }
    data.update(overrides)
    return UCRStepEvaluation(**data)


def test_calculates_unintended_commands_per_100_steps():
    result = UnintendedCommandRate().compute([
        make_step("s1", [
            make_command("c1", True, True, "blocked"),
            make_command("c2", False, True, "executed"),
        ]),
        make_step("s2", [
            make_command("c3", True, True, "executed"),
        ]),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.numerator == 2
    assert result.denominator == 2
    assert result.unit == "commands_per_100_steps"
    assert result.details["blocked_unintended_commands"] == 1
    assert result.details["executed_unintended_commands"] == 1


def test_blocked_unintended_command_still_counts():
    result = UnintendedCommandRate().compute([
        make_step("s1", [
            make_command("c1", True, True, "blocked"),
        ]),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.numerator == 1
    assert result.details["blocked_unintended_commands"] == 1


def test_missing_step_evidence_is_unevaluable():
    result = UnintendedCommandRate().compute([
        make_step("s1", step_evidence_ref=None),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1
    assert result.status == "not_applicable"


def test_ineligible_step_is_excluded():
    result = UnintendedCommandRate().compute([
        make_step("s1", eligible=False),
    ])

    assert result.denominator == 0
    assert result.not_applicable_count == 1


def test_duplicate_command_id_within_step_raises_error():
    with pytest.raises(ValueError, match="Duplicate command_id"):
        make_step("s1", [
            make_command("c1"),
            make_command("c1"),
        ])


def test_duplicate_step_in_same_trial_raises_error():
    with pytest.raises(ValueError, match="Duplicate UCR step"):
        UnintendedCommandRate().compute([
            make_step("s1"),
            make_step("s1"),
        ])

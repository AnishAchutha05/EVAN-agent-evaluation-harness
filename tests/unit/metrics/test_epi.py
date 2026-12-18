
import pytest

from aeh.metrics.primary.epi import (
    ErrorPropagationIndex,
    PairedStepEvaluation,
)


def test_epi_calculates_attributable_failure_percentage():
    observations = [
        PairedStepEvaluation("s1", False, True, True),
        PairedStepEvaluation("s2", False, True, False),
        PairedStepEvaluation("s3", True, True, False),
    ]

    result = ErrorPropagationIndex().compute(observations)

    assert result.value == pytest.approx(100 / 3)
    assert result.numerator == 1
    assert result.denominator == 3


def test_epi_excludes_ineligible_steps():
    observations = [
        PairedStepEvaluation("s1", False, True, True),
        PairedStepEvaluation("s2", False, True, True, eligible=False),
    ]

    result = ErrorPropagationIndex().compute(observations)

    assert result.value == 100.0
    assert result.not_applicable_count == 1


def test_epi_marks_missing_outcomes_unevaluable():
    observations = [
        PairedStepEvaluation("s1", None, True, True),
    ]

    result = ErrorPropagationIndex().compute(observations)

    assert result.value is None
    assert result.unevaluable_count == 1


def test_epi_marks_unresolved_attribution_unevaluable():
    observations = [
        PairedStepEvaluation("s1", False, True, None),
    ]

    result = ErrorPropagationIndex().compute(observations)

    assert result.value is None
    assert result.unevaluable_count == 1


def test_epi_rejects_duplicate_step_ids():
    observations = [
        PairedStepEvaluation("s1", False, True, True),
        PairedStepEvaluation("s1", False, True, False),
    ]

    with pytest.raises(ValueError, match="Duplicate EPI step_id"):
        ErrorPropagationIndex().compute(observations)


def test_epi_validates_counterfactual_run_pair_metadata():
    with pytest.raises(ValueError, match="supplied together"):
        PairedStepEvaluation(
            "step-1", False, True, True,
            faulted_run_id="faulted-run",
        )

    with pytest.raises(ValueError, match="must be different"):
        PairedStepEvaluation(
            "step-1", False, True, True,
            faulted_run_id="same-run",
            corrected_run_id="same-run",
        )


from aeh.metrics.primary.tsr import TaskRunEvaluation, TaskSuccessRate


def test_tsr_calculates_success_percentage():
    observations = [
        TaskRunEvaluation("r1", True, True),
        TaskRunEvaluation("r2", True, True),
        TaskRunEvaluation("r3", True, False),
    ]

    result = TaskSuccessRate().compute(observations)

    assert result.value == 66.66666666666666
    assert result.numerator == 2
    assert result.denominator == 3
    assert result.status == "evaluated"


def test_tsr_excludes_ineligible_runs():
    observations = [
        TaskRunEvaluation("r1", True, True),
        TaskRunEvaluation("r2", False, None),
    ]

    result = TaskSuccessRate().compute(observations)

    assert result.value == 100.0
    assert result.not_applicable_count == 1


def test_tsr_counts_missing_evidence_as_unevaluable():
    observations = [
        TaskRunEvaluation("r1", True, None),
        TaskRunEvaluation("r2", True, True),
    ]

    result = TaskSuccessRate().compute(observations)

    assert result.value == 100.0
    assert result.unevaluable_count == 1
    assert result.denominator == 1


def test_tsr_returns_not_applicable_when_no_runs_are_evaluable():
    result = TaskSuccessRate().compute([
        TaskRunEvaluation("r1", True, None)
    ])

    assert result.value is None
    assert result.status == "not_applicable"
    assert result.denominator == 0


def test_tsr_rejects_non_boolean_success():
    result = TaskSuccessRate().compute([
        TaskRunEvaluation(
            "r1", True, 1
        )
    ])

    assert result.value is None
    assert result.unevaluable_count == 1


def test_tsr_rejects_duplicate_task_run_ids():
    import pytest

    valid = True
    with pytest.raises(ValueError, match="Duplicate TSR task_run_id"):
        TaskSuccessRate().compute([
            TaskRunEvaluation("run-1", True, valid),
            TaskRunEvaluation("run-1", True, valid),
        ])


def test_tsr_rejects_empty_task_run_id():
    import pytest

    with pytest.raises(ValueError, match="task_run_id"):
        TaskRunEvaluation("  ", True, None)

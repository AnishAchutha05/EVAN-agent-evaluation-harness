
from aeh.metrics.primary.ocs import (
    OutputConsistencyScore,
    OutputPairEvaluation,
)


def test_ocs_calculates_consistency_percentage():
    observations = [
        OutputPairEvaluation("t1", "r1", "r2", True),
        OutputPairEvaluation("t2", "r3", "r4", True),
        OutputPairEvaluation("t3", "r5", "r6", False),
    ]

    result = OutputConsistencyScore().compute(observations)

    assert result.value == 66.66666666666666
    assert result.numerator == 2
    assert result.denominator == 3


def test_ocs_excludes_ineligible_pairs():
    observations = [
        OutputPairEvaluation("t1", "r1", "r2", True),
        OutputPairEvaluation("t2", "r3", "r4", False, eligible=False),
    ]

    result = OutputConsistencyScore().compute(observations)

    assert result.value == 100.0
    assert result.not_applicable_count == 1


def test_ocs_handles_missing_equivalence_result():
    observations = [
        OutputPairEvaluation("t1", "r1", "r2", None),
    ]

    result = OutputConsistencyScore().compute(observations)

    assert result.value is None
    assert result.unevaluable_count == 1


def test_ocs_returns_not_applicable_without_evaluable_pairs():
    result = OutputConsistencyScore().compute([])

    assert result.value is None
    assert result.status == "not_applicable"
    assert result.denominator == 0


def test_ocs_counts_failed_consistency():
    observations = [
        OutputPairEvaluation("t1", "r1", "r2", False),
    ]

    result = OutputConsistencyScore().compute(observations)

    assert result.value == 0.0
    assert result.numerator == 0
    assert result.denominator == 1


def test_ocs_rejects_self_comparison():
    import pytest

    with pytest.raises(ValueError, match="distinct run IDs"):
        OutputPairEvaluation("task-1", "run-1", "run-1", True)


def test_ocs_rejects_duplicate_unordered_pair():
    import pytest

    with pytest.raises(ValueError, match="Duplicate OCS run pair"):
        OutputConsistencyScore().compute([
            OutputPairEvaluation("task-1", "run-a", "run-b", True),
            OutputPairEvaluation("task-1", "run-b", "run-a", False),
        ])


def test_ocs_rejects_missing_identifiers():
    import pytest

    with pytest.raises(ValueError, match="task_id"):
        OutputPairEvaluation("", "run-a", "run-b", True)

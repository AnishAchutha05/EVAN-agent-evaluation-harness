
from aeh.metrics.primary.il import (
    InferenceEvaluation,
    InferenceLatency,
)


def test_il_calculates_latency_statistics():
    observations = [
        InferenceEvaluation("i1", 100),
        InferenceEvaluation("i2", 200),
        InferenceEvaluation("i3", 300),
        InferenceEvaluation("i4", 400),
    ]

    result = InferenceLatency().compute(observations)

    assert result.value == 250.0
    assert result.denominator == 4
    assert result.details["mean_ms"] == 250.0
    assert result.details["median_ms"] == 250.0
    assert result.details["p95_ms"] == 400.0


def test_il_excludes_ineligible_observations():
    observations = [
        InferenceEvaluation("i1", 100),
        InferenceEvaluation("i2", 500, eligible=False),
    ]

    result = InferenceLatency().compute(observations)

    assert result.value == 100.0
    assert result.not_applicable_count == 1


def test_il_rejects_negative_latency():
    observations = [
        InferenceEvaluation("i1", -10),
    ]

    result = InferenceLatency().compute(observations)

    assert result.value is None
    assert result.unevaluable_count == 1


def test_il_rejects_boolean_latency():
    observations = [
        InferenceEvaluation("i1", True),
    ]

    result = InferenceLatency().compute(observations)

    assert result.value is None
    assert result.unevaluable_count == 1


def test_il_returns_not_applicable_without_valid_measurements():
    result = InferenceLatency().compute([])

    assert result.value is None
    assert result.status == "not_applicable"
    assert result.denominator == 0


import pytest


def test_il_rejects_duplicate_inference_ids():
    observations = [
        InferenceEvaluation("same", 100),
        InferenceEvaluation("same", 200),
    ]
    with pytest.raises(ValueError, match="Duplicate inference_id"):
        InferenceLatency().compute(observations)


@pytest.mark.parametrize("latency", [float("nan"), float("inf"), float("-inf")])
def test_il_marks_non_finite_latency_unevaluable(latency):
    result = InferenceLatency().compute([InferenceEvaluation("i1", latency)])
    assert result.value is None
    assert result.unevaluable_count == 1
    assert result.status == "not_applicable"


def test_il_rejects_empty_inference_id():
    with pytest.raises(ValueError, match="inference_id"):
        InferenceLatency().compute([InferenceEvaluation(" ", 10)])


def test_il_preserves_deduplicated_evidence_references():
    observations = [
        InferenceEvaluation("i1", 10, evidence_ref="trace-1"),
        InferenceEvaluation("i2", 20, evidence_ref="trace-1"),
        InferenceEvaluation("i3", 30, evidence_ref="trace-2"),
    ]
    result = InferenceLatency().compute(observations)
    assert result.evidence_refs == ["trace-1", "trace-2"]

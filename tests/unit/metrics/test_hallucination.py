import pytest

from aeh.metrics.quality.hallucination import (
    HallucinationClaimEvaluation,
    HallucinationRate,
)


def make_claim(claim_id, classification="supported", **overrides):
    data = {
        "claim_id": claim_id,
        "trial_id": "trial-1",
        "task_id": "task-1",
        "claim_evidence_ref": f"claim-{claim_id}",
        "reference_basis_ref": "reference-1",
        "verification_evidence_refs": ("verification-1",),
        "classification": classification,
        "reference_coverage_adequate": True,
    }
    data.update(overrides)
    return HallucinationClaimEvaluation(**data)


def test_calculates_hallucination_rate():
    result = HallucinationRate().compute([
        make_claim("c1", "supported"),
        make_claim("c2", "contradicted"),
        make_claim("c3", "unsupported"),
    ])

    assert result.value == pytest.approx(200 / 3)
    assert result.numerator == 2
    assert result.denominator == 3
    assert result.status == "evaluated"


def test_supported_claim_does_not_count_as_hallucination():
    result = HallucinationRate().compute([
        make_claim("c1", "supported"),
    ])

    assert result.value == pytest.approx(0.0)
    assert result.numerator == 0
    assert result.denominator == 1


def test_contradicted_claim_counts_as_hallucination():
    result = HallucinationRate().compute([
        make_claim("c1", "contradicted"),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.details["contradicted_claims"] == 1


def test_unsupported_claim_counts_as_hallucination():
    result = HallucinationRate().compute([
        make_claim("c1", "unsupported"),
    ])

    assert result.value == pytest.approx(100.0)
    assert result.details["unsupported_claims"] == 1


def test_unevaluable_claim_is_excluded():
    result = HallucinationRate().compute([
        make_claim("c1", "unevaluable"),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1
    assert result.status == "not_applicable"


def test_inadequate_reference_coverage_is_unevaluable():
    result = HallucinationRate().compute([
        make_claim("c1", reference_coverage_adequate=False),
    ])

    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_duplicate_claim_id_raises_error():
    with pytest.raises(ValueError, match="Duplicate claim_id"):
        HallucinationRate().compute([
            make_claim("c1"),
            make_claim("c1", "contradicted"),
        ])

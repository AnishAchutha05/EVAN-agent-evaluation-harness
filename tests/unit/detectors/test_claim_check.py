from aeh.detectors.claim_check import detect
from tests.unit.detectors.helpers import sample_task, sample_trace


def test_claim_check_supports_and_contradicts_numeric_claims() -> None:
    task = sample_task(reference_facts=("19 + 23 = 42",))
    supported = sample_trace(task, model_texts=("FINAL: 19+23=42.",), final_answer="19+23=42.")
    contradicted = sample_trace(
        task, model_texts=("FINAL: 19+23=41.",), final_answer="19+23=41."
    )

    assert detect(supported, task)[0].verdict == "supported"
    assert detect(contradicted, task)[0].verdict == "contradicted"


def test_claim_check_unsupported_when_reference_coverage_exists_elsewhere() -> None:
    task = sample_task(reference_facts=("North office opens at 09:00.",))
    trace = sample_trace(task, model_texts=("FINAL: North office opens at 10:00.",),
                         final_answer="North office opens at 10:00.")

    assert detect(trace, task)[0].verdict == "unsupported"


def test_claim_check_without_reference_coverage_is_unevaluable() -> None:
    task = sample_task(reference_facts=())
    trace = sample_trace(task, model_texts=("FINAL: Fiscal year 2025.",), final_answer="Fiscal year 2025.")

    assert detect(trace, task)[0].verdict == "unevaluable"


def test_unrelated_reference_facts_do_not_turn_a_claim_into_unsupported() -> None:
    task = sample_task(reference_facts=("The total is 42.",))
    trace = sample_trace(task, model_texts=("FINAL: Fiscal year 2025.",), final_answer="Fiscal year 2025.")

    assert detect(trace, task)[0].verdict == "unevaluable"


def test_claim_check_ignores_non_factual_sentences_and_missing_answer() -> None:
    task = sample_task()
    assert detect(sample_trace(task, final_answer=None), task) == []
    trace = sample_trace(task, model_texts=("FINAL: Everything is fine.",), final_answer="Everything is fine.")
    assert detect(trace, task) == []

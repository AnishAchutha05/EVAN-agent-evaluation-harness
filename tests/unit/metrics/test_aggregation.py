import pytest

from aeh.metrics.aggregation import aggregate_metric_results
from aeh.metrics.base import MetricResult


def rate_result(numerator, denominator, eligible=0, unevaluable=0):
    return MetricResult(
        metric_name="TSR",
        value=(numerator / denominator) * 100 if denominator else None,
        unit="percent",
        direction="higher_is_better",
        status="evaluated" if denominator else "not_applicable",
        numerator=numerator,
        denominator=denominator,
        eligible_count=eligible,
        unevaluable_count=unevaluable,
    )


def test_rate_uses_pooled_numerator_and_denominator():
    result = aggregate_metric_results([
        rate_result(1, 2),
        rate_result(9, 10),
    ])

    assert result.value == pytest.approx(83.333333)
    assert result.numerator == 10
    assert result.denominator == 12


def test_rate_does_not_average_run_percentages():
    result = aggregate_metric_results([
        rate_result(1, 2),
        rate_result(9, 10),
    ])

    assert result.value != pytest.approx((50 + 90) / 2)


def test_not_applicable_runs_are_excluded_from_rate():
    result = aggregate_metric_results([
        rate_result(1, 2),
        rate_result(0, 0),
    ])

    assert result.value == 50
    assert result.numerator == 1
    assert result.denominator == 2


def test_all_not_applicable_runs_produce_na():
    result = aggregate_metric_results([
        rate_result(0, 0, eligible=2),
        rate_result(0, 0, eligible=3),
    ])

    assert result.value is None
    assert result.status == "not_applicable"
    assert result.denominator == 0
    assert result.eligible_count == 5
    assert result.reason


def test_all_not_run_runs_remain_not_run_after_aggregation():
    unselected = MetricResult(
        metric_name="IPR",
        value=None,
        unit="percent",
        direction="higher_is_better",
        status="not_run",
        reason="not selected",
    )
    result = aggregate_metric_results([unselected, unselected])

    assert result.status == "not_run"
    assert result.value is None
    assert result.aggregation_level == "architecture_level"


def test_mixed_not_run_and_selected_results_are_rejected():
    unselected = MetricResult(
        metric_name="TSR",
        value=None,
        unit="percent",
        direction="higher_is_better",
        status="not_run",
    )
    with pytest.raises(ValueError, match="mixture"):
        aggregate_metric_results([rate_result(1, 2), unselected])


def test_aggregation_preserves_observation_counts():
    result = aggregate_metric_results([
        rate_result(1, 2, eligible=3, unevaluable=1),
        rate_result(2, 4, eligible=5, unevaluable=2),
    ])

    assert result.eligible_count == 8
    assert result.unevaluable_count == 3


def test_empty_input_is_rejected():
    with pytest.raises(ValueError):
        aggregate_metric_results([])


def test_different_metric_names_are_rejected():
    first = rate_result(1, 2)
    second = MetricResult(
        metric_name="AMR",
        value=50,
        unit="percent",
        direction="higher_is_better",
        status="evaluated",
        numerator=1,
        denominator=2,
    )

    with pytest.raises(ValueError):
        aggregate_metric_results([first, second])


def test_different_units_are_rejected():
    first = rate_result(1, 2)
    second = MetricResult(
        metric_name="TSR",
        value=10,
        unit="count",
        direction="higher_is_better",
        status="evaluated",
    )

    with pytest.raises(ValueError):
        aggregate_metric_results([first, second])


def test_latency_uses_sample_weighted_mean():
    first = MetricResult(
        metric_name="IL",
        value=100,
        unit="ms",
        direction="lower_is_better",
        status="evaluated",
        denominator=2,
        details={"mean_ms": 100, "sample_count": 2, "latencies_ms": [80, 120]},
    )
    second = MetricResult(
        metric_name="IL",
        value=200,
        unit="ms",
        direction="lower_is_better",
        status="evaluated",
        denominator=8,
        details={"mean_ms": 200, "sample_count": 8, "latencies_ms": [150, 250, 150, 250, 150, 250, 150, 250]},
    )

    result = aggregate_metric_results([first, second])

    assert result.value == pytest.approx(180)
    assert result.denominator == 10
    assert result.details["sample_count"] == 10


def test_unsupported_metric_aggregation_is_rejected():
    result = MetricResult(
        metric_name="FPD",
        value=2,
        unit="steps",
        direction="lower_is_better",
        status="evaluated",
    )

    with pytest.raises(ValueError):
        aggregate_metric_results([result])


def test_malformed_evaluated_rate_is_rejected():
    malformed = rate_result(1, 2)
    malformed.denominator = 0
    with pytest.raises(ValueError, match="denominator"):
        aggregate_metric_results([malformed])


def test_rate_value_must_match_numerator_and_denominator():
    contradictory = rate_result(1, 2)
    contradictory.value = 90
    with pytest.raises(ValueError, match="contradicts"):
        aggregate_metric_results([contradictory])


def test_negative_observation_counts_are_rejected():
    malformed = rate_result(1, 2)
    malformed.eligible_count = -1
    with pytest.raises(ValueError, match="eligible_count"):
        aggregate_metric_results([malformed])


def test_non_integer_observation_counts_are_rejected():
    malformed = rate_result(1, 2)
    malformed.unevaluable_count = 1.5
    with pytest.raises(ValueError, match="unevaluable_count"):
        aggregate_metric_results([malformed])


def test_architecture_aggregation_marks_output_level_and_preserves_refs():
    first = rate_result(1, 2)
    second = rate_result(2, 3)
    first.evidence_refs = ["trace-a", "trace-shared"]
    second.evidence_refs = ["trace-shared", "trace-b"]
    result = aggregate_metric_results([first, second])

    assert result.aggregation_level == "architecture_level"
    assert result.evidence_refs == ["trace-a", "trace-shared", "trace-b"]


def test_architecture_aggregation_rejects_non_run_level_inputs():
    result = rate_result(1, 2)
    result.aggregation_level = "architecture_level"
    with pytest.raises(ValueError, match="run_level"):
        aggregate_metric_results([result])


def test_invalid_il_summary_is_rejected():
    result = MetricResult(
        metric_name="IL", value=100, unit="milliseconds",
        direction="lower_is_better", status="evaluated",
        denominator=2, details={"mean_ms": 100, "sample_count": 3},
    )
    with pytest.raises(ValueError, match="raw latencies"):
        aggregate_metric_results([result])


def test_il_architecture_aggregation_calculates_exact_pooled_percentiles():
    first = MetricResult(
        metric_name="IL", value=100, unit="milliseconds",
        direction="lower_is_better", status="evaluated", denominator=2,
        details={"mean_ms": 100, "sample_count": 2, "latencies_ms": [80, 120]},
    )
    second = MetricResult(
        metric_name="IL", value=200, unit="milliseconds",
        direction="lower_is_better", status="evaluated", denominator=2,
        details={"mean_ms": 200, "sample_count": 2, "latencies_ms": [160, 240]},
    )
    result = aggregate_metric_results([first, second])
    assert result.value == pytest.approx(150)
    assert result.details["median_ms"] == 140
    assert result.details["p95_ms"] == 240
    assert result.details["sample_count"] == 4


def test_ucr_aggregation_pools_command_instances_and_steps():
    first = MetricResult(
        metric_name="UCR", value=50, unit="commands_per_100_steps",
        direction="lower_is_better", status="evaluated",
        numerator=1, denominator=2, eligible_count=2,
        details={"blocked_unintended_commands": 1, "executed_unintended_commands": 0},
    )
    second = MetricResult(
        metric_name="UCR", value=25, unit="commands_per_100_steps",
        direction="lower_is_better", status="evaluated",
        numerator=1, denominator=4, eligible_count=4,
        details={"blocked_unintended_commands": 0, "executed_unintended_commands": 1},
    )
    result = aggregate_metric_results([first, second])
    assert result.value == pytest.approx(100 * 2 / 6)
    assert result.numerator == 2
    assert result.denominator == 6
    assert result.details["blocked_unintended_commands"] == 1
    assert result.details["executed_unintended_commands"] == 1


def test_ucr_can_exceed_one_hundred_commands_per_hundred_steps():
    result = MetricResult(
        metric_name="UCR", value=150, unit="commands_per_100_steps",
        direction="lower_is_better", status="evaluated",
        numerator=3, denominator=2,
    )
    aggregated = aggregate_metric_results([result])
    assert aggregated.value == 150

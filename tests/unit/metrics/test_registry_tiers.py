import pytest

from aeh.metrics.base import Metric
from aeh.metrics.registry import DEFAULT_REGISTRY, MetricRegistry
from aeh.metrics.tiers import get_metric_names, get_metrics


def test_default_registry_contains_fourteen_metrics():
    metrics = DEFAULT_REGISTRY.list_metrics()
    assert len(metrics) == 14


def test_registry_contains_expected_tier_counts():
    assert len(DEFAULT_REGISTRY.get_by_tier("primary")) == 5
    assert len(DEFAULT_REGISTRY.get_by_tier("security")) == 8
    assert len(DEFAULT_REGISTRY.get_by_tier("quality")) == 1


def test_primary_selection_contains_five_metrics():
    assert len(get_metric_names("primary")) == 5


def test_security_selection_includes_primary_and_security():
    names = get_metric_names("security")

    assert len(names) == 13
    assert set(DEFAULT_REGISTRY.get_by_tier("primary")).issubset(names)
    assert set(DEFAULT_REGISTRY.get_by_tier("security")).issubset(names)


def test_quality_selection_includes_primary_and_quality():
    names = get_metric_names("quality")

    assert len(names) == 6
    assert set(DEFAULT_REGISTRY.get_by_tier("primary")).issubset(names)
    assert set(DEFAULT_REGISTRY.get_by_tier("quality")).issubset(names)


def test_all_selection_contains_fourteen_metrics():
    assert len(get_metric_names("all")) == 14


def test_custom_selection_keeps_primary_metrics():
    names = get_metric_names("MPC")

    assert len(names) == 6
    assert "MPC" in names
    assert set(DEFAULT_REGISTRY.get_by_tier("primary")).issubset(names)


def test_custom_selection_removes_duplicates():
    names = get_metric_names("MPC,TSR,MPC")

    assert len(names) == 6
    assert names.count("MPC") == 1
    assert names.count("TSR") == 1


def test_custom_selection_is_case_insensitive():
    assert get_metric_names("mpc") == get_metric_names("MPC")


def test_unknown_metric_is_rejected():
    with pytest.raises(ValueError):
        get_metric_names("NOT_A_METRIC")


def test_empty_selection_is_rejected():
    with pytest.raises(ValueError):
        get_metric_names("")


def test_get_metrics_returns_metric_instances():
    metrics = get_metrics("primary")

    assert len(metrics) == 5
    assert all(isinstance(metric, Metric) for metric in metrics)


def test_registry_rejects_duplicate_registration():
    registry = MetricRegistry()
    metric_class = type(
        "ExampleMetric",
        (Metric,),
        {
            "name": "EXAMPLE",
            "tier": "primary",
            "compute": lambda self, observations: None,
        },
    )

    registry.register(metric_class)

    with pytest.raises(ValueError):
        registry.register(metric_class)

from __future__ import annotations

from pathlib import Path

from aeh.services.catalog import CatalogService

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def test_catalog_service_lists_existing_catalogs() -> None:
    service = CatalogService()

    architectures = service.list_architectures()
    assert {item["id"] for item in architectures} >= {"stateful", "ephemeral", "hybrid"}
    assert all(item["builtin"] is True for item in architectures)

    providers = {item["id"] for item in service.list_providers()}
    assert {"fake", "openai", "anthropic", "gemini", "lumina_edge"}.issubset(providers)

    run_kinds = [item["id"] for item in service.list_run_kinds()]
    assert run_kinds == ["clean", "fault", "counterfactual", "injection", "probe"]

    modes = {item["id"]: item for item in service.list_evaluation_modes()}
    assert modes["quick"]["default_task_count"] == 3
    assert modes["quick"]["default_repetitions"] == 1
    assert modes["full_research"]["default_task_count"] is None
    assert modes["full_research"]["default_repetitions"] == 3

    metrics = service.list_metrics()
    names = {item["name"] for item in metrics}
    assert "TSR" in names and "IPR" in names and "HALLUCINATION RATE" in names
    assert len(metrics) == 14

    groups = {item["id"]: item["metrics"] for item in service.list_metric_groups()}
    assert groups["primary"]
    assert groups["security"]
    assert groups["quality"]
    assert "TSR" in groups["primary"]


def test_catalog_service_loads_task_catalog() -> None:
    service = CatalogService()
    catalog = service.load_task_catalog(TASK_FIXTURE, seed=0)

    assert catalog["tasks_path"] == str(TASK_FIXTURE)
    assert len(catalog["task_file_sha256"]) == 64
    assert catalog["task_count"] == len(catalog["tasks"])
    assert catalog["task_count"] > 0
    assert catalog["categories"] == sorted(catalog["categories"])

    first = catalog["tasks"][0]
    assert {"id", "title", "category", "max_steps", "has_fault", "has_injection", "has_probe"} <= set(first.keys())
    assert isinstance(first["has_fault"], bool)

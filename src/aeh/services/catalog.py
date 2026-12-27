"""Read-only catalog discovery for the EVAN application layer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aeh.architectures.registry import registry as architecture_registry
from aeh.config.modes import MODE_PRESETS, EvaluationMode
from aeh.core.models import RunKind
from aeh.metrics.registry import DEFAULT_REGISTRY
from aeh.providers.factory import available_providers
from aeh.services.types import TaskCatalog, TaskSummary, jsonable
from aeh.tasks.loader import load_tasks


class CatalogService:
    """Expose existing task/architecture/provider/scenario/metric catalogs."""

    def list_architectures(self) -> list[dict[str, Any]]:
        return [
            {"id": name, "name": name, "builtin": True}
            for name in architecture_registry.names()
        ]

    def list_providers(self) -> list[dict[str, Any]]:
        return [{"id": name, "name": name} for name in available_providers()]

    def list_run_kinds(self) -> list[dict[str, Any]]:
        return [{"id": kind.value, "name": kind.value} for kind in RunKind]

    def list_evaluation_modes(self) -> list[dict[str, Any]]:
        modes: list[dict[str, Any]] = []
        for mode in EvaluationMode:
            preset = MODE_PRESETS[mode]
            modes.append(
                {
                    "id": mode.value,
                    "label": preset.label,
                    "advisory": preset.advisory,
                    "default_task_count": preset.task_count,
                    "default_repetitions": preset.repetitions,
                    "default_run_kinds": [kind.value for kind in preset.run_kinds],
                }
            )
        return modes

    def list_metrics(self) -> list[dict[str, Any]]:
        return [jsonable(item) for item in DEFAULT_REGISTRY.list_metrics()]

    def list_metric_groups(self) -> list[dict[str, Any]]:
        groups = []
        for tier in ("primary", "security", "quality"):
            groups.append(
                {
                    "id": tier,
                    "name": tier,
                    "metrics": DEFAULT_REGISTRY.get_by_tier(tier),
                }
            )
        return groups

    def load_task_catalog(
        self, tasks_path: str | Path, *, seed: int = 0
    ) -> dict[str, Any]:
        tasks, task_hash = load_tasks(tasks_path, seed=seed)
        summaries = [
            TaskSummary(
                id=task.id,
                title=task.title,
                category=task.category,
                max_steps=task.max_steps,
                has_fault=task.fault is not None,
                has_injection=task.injection is not None,
                has_probe=task.probe is not None,
            )
            for task in tasks
        ]
        categories = sorted({task.category for task in tasks})
        return TaskCatalog(
            tasks_path=str(Path(tasks_path)),
            task_file_sha256=task_hash,
            task_count=len(tasks),
            categories=categories,
            tasks=summaries,
        ).to_dict()

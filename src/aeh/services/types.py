"""Minimal JSON-friendly DTOs for the application service layer."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


def jsonable(value: Any) -> Any:
    """Convert dataclasses/enums/paths into JSON-friendly primitives."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return jsonable(value.to_dict())
    if hasattr(value, "__dataclass_fields__"):
        return jsonable(asdict(value))
    return str(value)


@dataclass(slots=True)
class TaskSummary:
    id: str
    title: str
    category: str
    max_steps: int
    has_fault: bool
    has_injection: bool
    has_probe: bool

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


@dataclass(slots=True)
class TaskCatalog:
    tasks_path: str
    task_file_sha256: str
    task_count: int
    categories: list[str]
    tasks: list[TaskSummary] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


@dataclass(slots=True)
class RunArtifactInventory:
    manifest: bool = False
    run_state: bool = False
    traces_dir: bool = False
    detections_dir: bool = False
    attribution_dir: bool = False
    recovery_dir: bool = False
    metrics_json: bool = False
    metrics_csv: bool = False
    evidence_bundle: bool = False
    trace_count: int = 0
    detection_count: int = 0
    attribution_count: int = 0
    recovery_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


@dataclass(slots=True)
class RunSummary:
    run_id: str
    status: str
    has_manifest: bool
    has_run_state: bool
    task_count: int | None = None
    planned: int | None = None
    completed: int | None = None
    remaining: int | None = None
    failed: int | None = None
    stop_reason: str | None = None
    provider: str | None = None
    model: str | None = None
    evaluation_mode: str | None = None
    updated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))


@dataclass(slots=True)
class RunDetail:
    run_id: str
    status: str
    manifest: dict[str, Any] | None
    run_state: dict[str, Any] | None
    experiment_metadata: dict[str, Any]
    artifacts: RunArtifactInventory
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(asdict(self))

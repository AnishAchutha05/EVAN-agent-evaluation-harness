"""In-memory UI state and async generation tracking for Quiet Bench."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class Place:
    """A navigable Quiet Bench place."""

    place_id: str
    title: str
    section: str = "primary"
    unavailable_note: str | None = None


PLACES: tuple[Place, ...] = (
    Place("home", "Home & Readiness", "primary", "unavailable in M1"),
    Place("designer", "Experiment Designer", "primary"),
    Place("runs", "Runs", "primary"),
    Place("run_detail", "Run Detail", "context", "opens from Runs or here"),
    Place("plan_review", "Plan Review", "primary", "opens from Designer"),
    Place("live_monitor", "Live Monitor", "unavailable", "unavailable in M1"),
    Place("export", "Export", "unavailable", "unavailable in M1"),
)

PLACE_BY_ID: dict[str, Place] = {place.place_id: place for place in PLACES}


@dataclass(slots=True)
class ActiveRunPlaceholder:
    """Display model for a future active-run strip; never fabricated."""

    summary: str
    processed: int | None = None
    total: int | None = None


@dataclass(slots=True)
class DesignerDraft:
    """In-memory experiment draft. Never persisted, never executed."""

    config_path: str = "configs/pilot.yaml"
    provider: str = ""
    model: str = ""
    base_url: str = ""
    evaluation_mode: str = "quick"
    repetitions: str = "1"
    task_limit: str = ""
    max_executions: str = ""
    selected_architectures: list[str] = field(default_factory=list)
    selected_run_kinds: list[str] = field(default_factory=list)
    selected_task_ids: list[str] = field(default_factory=list)
    task_selection_mode: str = "default"  # default | explicit


@dataclass(slots=True)
class PreviewState:
    """Latest preview result for the current draft."""

    signature: str = ""
    status: str = "idle"  # idle | loading | ready | error
    error: str | None = None
    result: dict[str, Any] | None = None


@dataclass(slots=True)
class UiState:
    """Process-local UI state. Nothing here is persisted."""

    results_root: Path
    selected_run_id: str | None = None
    runs_filter: str = ""
    full_ids: bool = False
    active_run: ActiveRunPlaceholder | None = None
    draft: DesignerDraft = field(default_factory=DesignerDraft)
    preview: PreviewState = field(default_factory=PreviewState)
    plan_acknowledged: bool = False
    plan_confirm_text: str = ""


@dataclass(slots=True)
class AsyncGate:
    """Generation counters used to discard stale background results."""

    _versions: dict[str, int] = field(default_factory=dict)

    def issue(self, key: str) -> int:
        version = self._versions.get(key, 0) + 1
        self._versions[key] = version
        return version

    def invalidate(self, key: str) -> None:
        self.issue(key)

    def invalidate_all(self) -> None:
        for key in list(self._versions):
            self.issue(key)

    def is_current(self, key: str, token: int) -> bool:
        return self._versions.get(key) == token

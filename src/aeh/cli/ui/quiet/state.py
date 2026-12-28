"""In-memory UI state and async generation tracking for Quiet Bench."""

from __future__ import annotations

from collections.abc import Mapping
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
    Place("live_monitor", "Live Monitor", "primary"),
    Place("export", "Export", "unavailable", "unavailable in M1"),
)

PLACE_BY_ID: dict[str, Place] = {place.place_id: place for place in PLACES}

TERMINAL_RUN_STATUSES = frozenset(
    {"complete", "completed", "failed", "cancelled", "interrupted", "partial"}
)
MAX_MONITOR_EVENTS = 200


@dataclass(slots=True)
class ActiveRunState:
    """Process-local view of one in-session RunExecutionService job."""

    job_id: str
    run_id: str = "<pending>"
    status: str = "queued"
    created_at: str | None = None
    updated_at: str | None = None
    planned: int = 0
    completed: int = 0
    skipped: int = 0
    failed: int = 0
    remaining: int = 0
    stop_reason: str | None = None
    error: str | None = None
    cancel_requested: bool = False
    event_count: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    monitor_error: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status.strip().casefold() in TERMINAL_RUN_STATUSES

    @property
    def is_live(self) -> bool:
        return not self.is_terminal

    def apply_snapshot(self, job: Mapping[str, Any]) -> None:
        """Apply a service job snapshot without inventing missing values."""
        if not isinstance(job, Mapping):
            return
        if job.get("run_id"):
            self.run_id = str(job.get("run_id"))
        if job.get("status"):
            self.status = str(job.get("status"))
        for attr in (
            "created_at",
            "updated_at",
            "stop_reason",
            "error",
        ):
            if attr in job:
                value = job.get(attr)
                setattr(self, attr, str(value) if value is not None else None)
        for attr in (
            "planned",
            "completed",
            "skipped",
            "failed",
            "remaining",
            "event_count",
        ):
            value = job.get(attr)
            if isinstance(value, int) and not isinstance(value, bool):
                setattr(self, attr, value)
        if "cancel_requested" in job:
            self.cancel_requested = bool(job.get("cancel_requested"))

    def apply_event(self, event: Mapping[str, Any]) -> None:
        """Retain a bounded in-memory event tail for the Live Monitor."""
        if not isinstance(event, Mapping):
            return
        self.events.append(dict(event))
        if len(self.events) > MAX_MONITOR_EVENTS:
            del self.events[: len(self.events) - MAX_MONITOR_EVENTS]
        kind = event.get("type")
        if kind == "job.cancel_requested":
            self.cancel_requested = True
        elif kind == "job.started":
            if self.status == "queued":
                self.status = "running"
        elif kind == "run.resolved":
            if event.get("run_id"):
                self.run_id = str(event.get("run_id"))
            planned = event.get("planned")
            if isinstance(planned, int) and not isinstance(planned, bool):
                self.planned = planned
                self.remaining = planned
        elif kind == "run.progress":
            index = event.get("index")
            total = event.get("total")
            if isinstance(index, int) and not isinstance(index, bool):
                self.completed = index
                if isinstance(total, int) and not isinstance(total, bool):
                    self.planned = total
                    self.remaining = max(0, total - index)
        elif kind == "job.finished":
            if event.get("status"):
                self.status = str(event.get("status"))
            if event.get("run_id"):
                self.run_id = str(event.get("run_id"))
        elif kind == "job.failed":
            if event.get("error") is not None:
                self.error = str(event.get("error"))
            self.status = "failed"
        elif kind == "job.interrupted":
            self.status = "interrupted"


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
    active_run: ActiveRunState | None = None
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

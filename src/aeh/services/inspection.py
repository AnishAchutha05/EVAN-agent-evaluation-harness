"""Read-only inspection services for run artifacts and state."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeh.config.metadata import metadata_from_manifest
from aeh.core.errors import RunError
from aeh.reporting.run_report import (
    load_manifest,
    load_run_state_for_report,
)
from aeh.runner.run_state import load_run_state
from aeh.runner.run_store import validate_run_id
from aeh.services.types import RunArtifactInventory, RunDetail, RunSummary, jsonable

_SKIP_DIRS = {".locks", "_sandboxes"}


def _safe_run_dir(results_root: str | Path, run_id: str) -> Path:
    validate_run_id(run_id)
    root = Path(results_root)
    root_resolved = root.resolve()
    run_dir = root / run_id
    resolved = run_dir.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise RunError(
            f"run path escapes results root: {run_id!r}",
            run_id=run_id,
        )
    return run_dir


def _iso_mtime(path: Path) -> str | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat()


def _count_json_files(path: Path) -> int:
    if not path.is_dir():
        return 0
    try:
        return sum(1 for item in path.rglob("*.json") if item.is_file())
    except OSError:
        return 0


def _artifact_inventory(run_dir: Path) -> RunArtifactInventory:
    traces_dir = run_dir / "traces"
    detections_dir = run_dir / "detections"
    attribution_dir = run_dir / "attribution"
    recovery_dir = run_dir / "recovery"
    return RunArtifactInventory(
        manifest=(run_dir / "manifest.json").is_file(),
        run_state=(run_dir / "run_state.json").is_file(),
        traces_dir=traces_dir.is_dir(),
        detections_dir=detections_dir.is_dir(),
        attribution_dir=attribution_dir.is_dir(),
        recovery_dir=recovery_dir.is_dir(),
        metrics_json=(run_dir / "metrics.json").is_file(),
        metrics_csv=(run_dir / "metrics.csv").is_file(),
        evidence_bundle=(run_dir / "evidence_bundle.json").is_file(),
        trace_count=_count_json_files(traces_dir),
        detection_count=_count_json_files(detections_dir),
        attribution_count=_count_json_files(attribution_dir),
        recovery_count=_count_json_files(recovery_dir),
    )


def _summary_from_dir(run_dir: Path) -> RunSummary | None:
    run_id = run_dir.name
    try:
        validate_run_id(run_id)
    except RunError:
        return None

    manifest = load_manifest(run_dir)
    has_manifest = bool(manifest)
    state = load_run_state(run_dir)
    has_run_state = isinstance(state, dict)
    if not has_manifest and not has_run_state and not (run_dir / "traces").is_dir():
        # Ignore empty/unknown directories gracefully.
        try:
            has_any = any(run_dir.iterdir())
        except OSError:
            has_any = False
        if not has_any:
            return None

    report_state = load_run_state_for_report(run_dir)
    metadata = metadata_from_manifest(manifest) if has_manifest else {
        "metadata_available": False,
        "evaluation_mode": "unclassified",
    }
    exec_settings = metadata.get("execution_settings")
    if not isinstance(exec_settings, dict):
        exec_settings = {}

    updated_candidates = [
        path
        for path in (
            run_dir / "run_state.json",
            run_dir / "manifest.json",
            run_dir / "metrics.json",
            run_dir / "evidence_bundle.json",
        )
        if path.exists()
    ]
    traces_dir = run_dir / "traces"
    if traces_dir.is_dir():
        updated_candidates.append(traces_dir)
    updated_at = None
    if updated_candidates:
        try:
            newest = max(updated_candidates, key=lambda p: p.stat().st_mtime_ns)
            updated_at = _iso_mtime(newest)
        except OSError:
            updated_at = None

    planned = report_state.get("planned")
    completed = report_state.get("completed")
    remaining = report_state.get("remaining")
    failed = report_state.get("failed")
    stop_reason = report_state.get("stop_reason")
    status = str(report_state.get("status") or "unknown")
    if not has_manifest and (run_dir / "traces").is_dir():
        # Untracked/orphan run directory: visible but explicitly marked.
        status = "orphan" if status == "unknown" else status
    return RunSummary(
        run_id=run_id,
        status=status,
        has_manifest=has_manifest,
        has_run_state=has_run_state,
        task_count=(
            metadata.get("selected_task_count")
            if isinstance(metadata.get("selected_task_count"), int)
            else None
        ),
        planned=planned if isinstance(planned, int) else None,
        completed=completed if isinstance(completed, int) else None,
        remaining=remaining if isinstance(remaining, int) else None,
        failed=failed if isinstance(failed, int) else None,
        stop_reason=str(stop_reason) if stop_reason is not None else None,
        provider=(
            str(exec_settings.get("provider"))
            if exec_settings.get("provider") is not None
            else (str(manifest.get("provider")) if manifest.get("provider") is not None else None)
        ),
        model=(
            str(exec_settings.get("model"))
            if exec_settings.get("model") is not None
            else (str(manifest.get("model")) if manifest.get("model") is not None else None)
        ),
        evaluation_mode=(
            str(metadata.get("evaluation_mode"))
            if metadata.get("evaluation_mode") is not None
            else None
        ),
        updated_at=updated_at,
    )


class RunInspectionService:
    """List and inspect run directories without mutating them."""

    def __init__(self, results_root: str | Path = "results") -> None:
        self.results_root = Path(results_root)

    def list_runs(self) -> list[dict[str, Any]]:
        root = self.results_root
        if not root.exists():
            return []
        if not root.is_dir():
            raise RunError(f"results root is not a directory: {root}")

        summaries: list[RunSummary] = []
        for child in sorted(root.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name in _SKIP_DIRS:
                continue
            summary = _summary_from_dir(child)
            if summary is not None:
                summaries.append(summary)
        summaries.sort(
            key=lambda item: (item.updated_at or "", item.run_id),
            reverse=True,
        )
        return [item.to_dict() for item in summaries]

    def get_run_detail(self, run_id: str) -> dict[str, Any]:
        run_dir = _safe_run_dir(self.results_root, run_id)
        if not run_dir.exists():
            raise RunError(f"run not found: {run_id}", run_id=run_id)
        if not run_dir.is_dir():
            raise RunError(f"run path is not a directory: {run_id}", run_id=run_id)

        manifest = load_manifest(run_dir)
        has_manifest = bool(manifest)
        state = load_run_state(run_dir)
        report_state = load_run_state_for_report(run_dir)
        metadata = metadata_from_manifest(manifest) if has_manifest else metadata_from_manifest(None)
        inventory = _artifact_inventory(run_dir)
        warnings: list[str] = []
        if not has_manifest and inventory.trace_count > 0:
            warnings.append(
                "Run has trace artifacts but no manifest.json; it is treated as untracked/orphan."
            )
        if (
            has_manifest
            and not isinstance(state, dict)
            and report_state.get("source") == "derived_from_manifest_and_traces"
        ):
            # Partial/older runs may not have run_state.json; derived status covers them.
            warnings.append(
                "run_state.json is missing; status was derived from manifest and traces."
            )

        detail = RunDetail(
            run_id=run_id,
            status=str(report_state.get("status") or "unknown"),
            manifest=jsonable(manifest) if has_manifest else None,
            run_state=jsonable(state) if isinstance(state, dict) else None,
            experiment_metadata=jsonable(metadata),
            artifacts=inventory,
            warnings=warnings,
        )
        return detail.to_dict()

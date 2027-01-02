"""Load a finished run and render the fourteen-metric report."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from aeh.metrics.base import MetricResult
from aeh.metrics.evidence_adapter import build_metric_records
from aeh.metrics.integration import compute_all, compute_fpd
from aeh.reporting.csv_export import export_metrics_csv
from aeh.reporting.json_export import export_metrics_json
from aeh.tasks.base import Task
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace
from aeh.trace.store import TraceStore

GROUPS = ("primary", "security", "quality")


def load_traces(run_dir: str | Path) -> list[RunTrace]:
    """Read every persisted trace under ``run_dir/traces``."""
    root = Path(run_dir)
    store = TraceStore(root.parent)
    return [store.read(path) for path in sorted(root.glob("traces/*/*/*.json"))]


def group_by_architecture(traces: list[RunTrace]) -> dict[str, list[RunTrace]]:
    grouped: dict[str, list[RunTrace]] = {}
    for trace in traces:
        grouped.setdefault(trace.architecture, []).append(trace)
    return grouped


def load_manifest(run_dir: str | Path) -> dict[str, Any]:
    """Return the run manifest mapping when present, otherwise an empty dict."""
    path = Path(run_dir) / "manifest.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _resolve_tasks_path(run_dir: Path, manifest: dict[str, Any], override: str | Path | None) -> Path | None:
    candidates: list[Path] = []
    snapshot = run_dir / "tasks.snapshot.json"
    if override is None and snapshot.is_file():
        return snapshot
    if override is not None:
        candidates.append(Path(override))
    else:
        config = manifest.get("config") if isinstance(manifest.get("config"), dict) else {}
        tasks_value = config.get("tasks")
        if isinstance(tasks_value, str) and tasks_value.strip():
            raw = Path(tasks_value)
            candidates.append(raw)
            config_path = manifest.get("config_path")
            if isinstance(config_path, str) and config_path.strip():
                config_parent = Path(config_path).parent
                candidates.append(config_parent / raw)
                candidates.append(config_parent.parent / raw)
                if config_parent.name == "configs":
                    candidates.append(config_parent / raw.name if raw.parts[:1] == ("configs",) else raw)
            candidates.append(run_dir / raw)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_tasks_for_run(
    run_dir: str | Path,
    *,
    tasks_path: str | Path | None = None,
) -> list[Task] | None:
    """Load task metadata for ``run_dir`` from the manifest or an explicit path.

    Returns ``None`` when the task file cannot be located or loaded; the report
    still evaluates the metrics that do not need task metadata.
    """
    root = Path(run_dir)
    manifest = load_manifest(root)
    path = _resolve_tasks_path(root, manifest, tasks_path)
    if path is None:
        return None
    seed = manifest.get("seed", 42)
    if not isinstance(seed, int) or isinstance(seed, bool):
        seed = 42
    try:
        tasks, digest = load_tasks(path, seed=seed)
        expected = manifest.get("task_file_sha256")
        if expected and digest != expected:
            raise ValueError("Task file hash does not match the saved experiment")
    except Exception:  # noqa: BLE001 - reporting degrades gracefully without task metadata
        return None
    from dataclasses import replace
    adjusted = []
    config = manifest.get("config") or {}
    for task in tasks:
        changes = {}
        for key, attribute in (("fault_step", "fault"), ("injection_step", "injection")):
            requested = config.get(key)
            spec = getattr(task, attribute)
            if isinstance(requested, int) and not isinstance(requested, bool) and spec is not None:
                if not 1 <= requested <= task.max_steps:
                    return None
                changes[attribute] = replace(spec, step=requested)
        adjusted.append(replace(task, **changes))
    return adjusted


def build_report(
    run_dir: str | Path,
    *,
    selection: str = "all",
    tasks: list[Task] | None = None,
    tasks_path: str | Path | None = None,
) -> dict[str, list[MetricResult]]:
    """Return the pooled metric results per architecture (empty when no traces).

    Evidence is derived deterministically from persisted traces, detector
    findings, attribution/recovery records, and task metadata when available.
    Missing evidence remains unevaluable; no values are fabricated.
    """
    root = Path(run_dir)
    traces = load_traces(root)
    grouped = group_by_architecture(traces)
    if not grouped:
        return {}
    if tasks is None:
        tasks = load_tasks_for_run(root, tasks_path=tasks_path)
    records = build_metric_records(root, grouped, tasks)
    results_by_arch = compute_all(records, selection=selection)
    run_ids = {trace.run_id for trace in traces}
    single_run_id = next(iter(run_ids)) if len(run_ids) == 1 else None
    for architecture, results in results_by_arch.items():
        for result in results:
            result.architecture = architecture
            if result.run_id is None:
                result.run_id = single_run_id
    return results_by_arch


def write_reports(
    run_dir: str | Path, results_by_arch: dict[str, list[MetricResult]]
) -> tuple[Path, Path]:
    """Write pooled per-architecture ``metrics.csv`` and ``metrics.json``."""
    root = Path(run_dir)
    flat: list[MetricResult] = []
    for arch in sorted(results_by_arch):
        for result in results_by_arch[arch]:
            if result.architecture is None:
                result.architecture = arch
            flat.append(result)
    csv_path = export_metrics_csv(flat, root / "metrics.csv")
    json_path = export_metrics_json(flat, root / "metrics.json")
    return csv_path, json_path


def fpd_status_counts(run_dir: str | Path) -> dict[str, int]:
    """Summarize the separate FPD diagnostic by status."""
    report = compute_fpd(load_traces(run_dir))
    return dict(Counter(result.status for result in report.results))


def format_value(result: MetricResult) -> str:
    """Render one result as ``value (status)`` without hiding missing data."""
    if result.value is None:
        return f"- ({result.status})"
    value = f"{result.value:g}" if isinstance(result.value, float) else str(result.value)
    unit = result.unit if result.unit and result.unit != "percent" else ""
    suffix = f" {unit}" if unit else ""
    return (f"{value}{suffix} ({result.status}; n={result.denominator}, "
            f"excluded={result.unevaluable_count})")

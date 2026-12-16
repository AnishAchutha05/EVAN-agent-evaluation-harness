"""Load a finished run and render the fourteen-metric report."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from aeh.metrics.base import MetricResult
from aeh.metrics.integration import compute_all, compute_fpd
from aeh.reporting.csv_export import export_metrics_csv
from aeh.reporting.json_export import export_metrics_json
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


def build_report(
    run_dir: str | Path, *, selection: str = "all"
) -> dict[str, list[MetricResult]]:
    """Return the pooled metric results per architecture (empty when no traces)."""
    grouped = group_by_architecture(load_traces(run_dir))
    if not grouped:
        return {}
    return compute_all(grouped, selection=selection)


def write_reports(
    run_dir: str | Path, results_by_arch: dict[str, list[MetricResult]]
) -> tuple[Path, Path]:
    """Write ``metrics.csv`` and ``metrics.json`` next to the traces."""
    root = Path(run_dir)
    flat = [result for arch in sorted(results_by_arch) for result in results_by_arch[arch]]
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
    return f"{value}{suffix} ({result.status})"

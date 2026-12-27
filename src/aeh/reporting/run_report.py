"""Load a finished run and render the fourteen-metric report."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from aeh.config.metadata import metadata_from_manifest
from aeh.metrics.base import MetricResult
from aeh.metrics.evidence_adapter import build_metric_records
from aeh.metrics.integration import compute_all, compute_fpd
from aeh.reporting.csv_export import export_metrics_csv
from aeh.reporting.json_export import export_metrics_json
from aeh.runner.run_state import load_run_state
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


def load_experiment_metadata(run_dir: str | Path) -> dict[str, Any]:
    """Return the resolved experiment metadata saved with ``run_dir``.

    Legacy runs without resolved metadata are represented honestly as
    unclassified rather than inferred from raw configuration.
    """
    return metadata_from_manifest(load_manifest(run_dir))


def load_experiment_fingerprint(run_dir: str | Path) -> str | None:
    """Return the stored experiment fingerprint when present."""
    manifest = load_manifest(run_dir)
    fingerprint = manifest.get("experiment_fingerprint")
    return fingerprint if isinstance(fingerprint, str) and fingerprint else None


def load_run_state_for_report(run_dir: str | Path) -> dict[str, Any]:
    """Return persisted run-state information, degrading honestly when absent."""
    root = Path(run_dir)
    state = load_run_state(root)
    if isinstance(state, dict):
        return state
    manifest = load_manifest(root)
    metadata = metadata_from_manifest(manifest)
    planned_raw = metadata.get("planned_executions")
    planned = planned_raw if isinstance(planned_raw, int) and not isinstance(planned_raw, bool) else None
    trace_count = (
        len(list(root.glob("traces/*/*/*.json")))
        if (root / "traces").is_dir()
        else 0
    )
    remaining = max(0, planned - trace_count) if planned is not None else None
    if planned is None:
        status = "unknown"
    elif remaining == 0:
        status = "complete"
    else:
        status = "partial"
    return {
        "status": status,
        "planned": planned,
        "completed": trace_count,
        "skipped": 0,
        "failed": 0,
        "remaining": remaining,
        "stop_reason": None,
        "invocation_count": 0,
        "max_executions": None,
        "source": "derived_from_manifest_and_traces",
    }


def run_state_rows(state: dict[str, Any]) -> list[tuple[str, str]]:
    """Render run-state fields as ordered human-readable rows."""

    def _value(key: str) -> str:
        value = state.get(key)
        return "none" if value is None else str(value)

    return [
        ("status", _value("status")),
        ("planned", _value("planned")),
        ("completed", _value("completed")),
        ("skipped", _value("skipped")),
        ("failed", _value("failed")),
        ("remaining", _value("remaining")),
        ("stop_reason", _value("stop_reason")),
        ("invocation_count", _value("invocation_count")),
        ("max_executions", _value("max_executions")),
    ]


def experiment_metadata_rows(
    metadata: dict[str, Any],
    *,
    fingerprint: str | None = None,
    manifest: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    """Render resolved experiment metadata as ordered human-readable rows."""
    available = bool(metadata.get("metadata_available", True))
    legacy = bool(metadata.get("is_legacy", not available))
    selected_tasks = metadata.get("selected_task_ids") or []
    selected_architectures = metadata.get("selected_architectures") or []
    selected_run_kinds = metadata.get("selected_run_kinds") or []
    selected_categories = metadata.get("selected_task_categories") or []
    missing_kinds = metadata.get("missing_run_kinds") or []
    warnings = metadata.get("planned_metric_warnings") or []
    reduction_reasons = metadata.get("reduction_reasons") or []
    explicit_overrides = metadata.get("explicit_overrides") or []
    applied_defaults = metadata.get("applied_defaults") or []
    complete = bool(metadata.get("complete_benchmark_coverage", False))
    scope = metadata.get("architecture_comparison_scope") or {}
    coverage_description = "complete" if complete else "reduced"

    def _selection_text(values: list[Any], *, unavailable: str = "unavailable (legacy manifest)") -> str:
        if not values:
            return unavailable if not available else "none"
        return ", ".join(str(value) for value in values)

    task_ids_text = _selection_text(list(selected_tasks))
    architectures_text = _selection_text(list(selected_architectures))
    scenarios_text = _selection_text(list(selected_run_kinds))
    categories_text = _selection_text(list(selected_categories))
    warnings_text = "none"
    if warnings:
        parts = []
        for warning in warnings:
            if isinstance(warning, dict):
                parts.append(
                    f"{warning.get('code', '')} [{warning.get('status', '')}] "
                    f"{warning.get('metric', '')}: {warning.get('message', '')}"
                )
            else:
                parts.append(str(warning))
        warnings_text = "; ".join(parts)

    rows: list[tuple[str, str]] = [
        ("evaluation_mode", str(metadata.get("evaluation_mode", "unclassified"))),
        ("evaluation_mode_label", str(metadata.get("evaluation_mode_label", ""))),
    ]
    advisory = metadata.get("evaluation_mode_advisory")
    if advisory:
        rows.append(("evaluation_mode_advisory", str(advisory)))
    rows.extend(
        [
            ("evaluation_mode_source", str(metadata.get("evaluation_mode_source", ""))),
            ("preset_version", str(metadata.get("preset_version", ""))),
            ("is_legacy", "yes" if legacy else "no"),
            ("benchmark_scope", str(metadata.get("benchmark_scope", ""))),
            ("benchmark_coverage", coverage_description),
            ("complete_benchmark_coverage", "yes" if complete else "no"),
            ("task_coverage", str(metadata.get("task_coverage") or "unclassified")),
            (
                "task_coverage_detail",
                f"{metadata.get('selected_task_count')}/{metadata.get('available_task_count')}"
                if available
                else "unavailable (legacy manifest)",
            ),
            ("selected_tasks", task_ids_text),
            ("selected_task_categories", categories_text),
            ("selected_architectures", architectures_text),
            (
                "architecture_selection_source",
                str(metadata.get("architecture_selection_source") or ""),
            ),
            (
                "architecture_comparison_scope",
                (
                    f"{scope.get('selected_count', len(selected_architectures))} selected; "
                    f"{scope.get('note', 'independent of task/scenario benchmark coverage')}"
                ),
            ),
            ("selected_scenarios", scenarios_text),
            (
                "scenario_coverage",
                str(metadata.get("scenario_coverage") or "unclassified"),
            ),
            ("missing_run_kinds", ", ".join(str(k) for k in missing_kinds) or "none"),
            ("repetitions", str(metadata.get("repetitions"))) if available else ("repetitions", "unavailable (legacy manifest)"),
            ("seed", str(metadata.get("seed"))),
            ("explicit_overrides", ", ".join(str(item) for item in explicit_overrides) or "none"),
            ("applied_defaults", ", ".join(str(item) for item in applied_defaults) or "none"),
            ("reduction_reasons", "; ".join(str(reason) for reason in reduction_reasons) or "none"),
            ("experiment_warnings", warnings_text),
        ]
    )
    if metadata.get("planned_executions") is not None:
        rows.append(("planned_executions", str(metadata["planned_executions"])))

    execution_settings = metadata.get("execution_settings")
    if isinstance(execution_settings, dict) and execution_settings:
        for key in ("provider", "model", "base_url", "max_tokens", "temperature"):
            if key in execution_settings:
                value = execution_settings.get(key)
                rows.append((f"execution.{key}", "none" if value is None else str(value)))

    provider_settings = metadata.get("provider_settings")
    if isinstance(provider_settings, dict) and provider_settings:
        for key in ("timeout_s", "retries", "retry_backoff_s"):
            if key in provider_settings:
                rows.append((f"provider_settings.{key}", str(provider_settings.get(key))))
        sources = metadata.get("provider_settings_sources")
        if isinstance(sources, dict):
            for key in ("timeout_s", "retries", "retry_backoff_s"):
                if key in sources:
                    rows.append(
                        (f"provider_settings.{key}_source", str(sources.get(key)))
                    )

    model_revision = metadata.get("model_revision")
    if isinstance(model_revision, dict):
        rows.append(("model_revision.status", str(model_revision.get("status", ""))))
        revision = model_revision.get("revision")
        rows.append(("model_revision.revision", "none" if revision is None else str(revision)))
        source = model_revision.get("source")
        if source:
            rows.append(("model_revision.source", str(source)))
        reason = model_revision.get("reason")
        if reason:
            rows.append(("model_revision.reason", str(reason)))
        backend_fp = model_revision.get("backend_fingerprint")
        if backend_fp:
            rows.append(("model_revision.backend_fingerprint", str(backend_fp)))

    manifest_data = manifest if isinstance(manifest, dict) else {}
    identity = manifest_data.get("experiment_identity")
    if isinstance(identity, dict):
        schema = identity.get("identity_schema_version")
        fp_version = identity.get("fingerprint_version")
        if schema is not None:
            rows.append(("execution_identity.schema_version", str(schema)))
        if fp_version is not None:
            rows.append(("execution_identity.fingerprint_version", str(fp_version)))
        group_digests = identity.get("group_digests")
        if isinstance(group_digests, dict):
            rows.append(("execution_identity.groups", ", ".join(sorted(group_digests.keys()))))
        custom = identity.get("custom_architectures")
        if isinstance(custom, dict) and custom:
            rows.append(("execution_identity.custom_architectures", ", ".join(sorted(custom.keys()))))
        local_port = identity.get("local_port")
        if isinstance(local_port, dict):
            target = local_port.get("target")
            if target:
                rows.append(("execution_identity.local_port", str(target)))
            digest = local_port.get("implementation_digest")
            if digest:
                rows.append(("execution_identity.local_port_digest", str(digest)))

    custom_provenance = manifest_data.get("custom_architecture_provenance")
    if isinstance(custom_provenance, dict) and custom_provenance:
        rows.append(
            (
                "custom_architecture_provenance",
                ", ".join(sorted(str(key) for key in custom_provenance)),
            )
        )
    local_port_provenance = manifest_data.get("local_port_provenance")
    if isinstance(local_port_provenance, dict) and local_port_provenance:
        target = local_port_provenance.get("target")
        if target:
            rows.append(("local_port_provenance.target", str(target)))
        source_path = local_port_provenance.get("source_path")
        if source_path:
            rows.append(("local_port_provenance.source_path", str(source_path)))

    if fingerprint:
        rows.append(("experiment_fingerprint", fingerprint))
    return rows


def _resolve_tasks_path(run_dir: Path, manifest: dict[str, Any], override: str | Path | None) -> Path | None:
    candidates: list[Path] = []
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
        tasks, _ = load_tasks(path, seed=seed)
    except Exception:  # noqa: BLE001 - reporting degrades gracefully without task metadata
        return None
    return tasks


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
    manifest = load_manifest(root)
    metadata = metadata_from_manifest(manifest)
    fingerprint = load_experiment_fingerprint(root)
    run_state = load_run_state_for_report(root)
    csv_path = export_metrics_csv(
        flat,
        root / "metrics.csv",
        experiment_metadata=metadata,
        experiment_fingerprint=fingerprint,
        run_state=run_state,
    )
    json_path = export_metrics_json(
        flat,
        root / "metrics.json",
        experiment_metadata=metadata,
        experiment_fingerprint=fingerprint,
        run_state=run_state,
        manifest=manifest,
    )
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

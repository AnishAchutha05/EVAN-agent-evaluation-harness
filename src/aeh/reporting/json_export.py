"""JSON export for metric results."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from aeh.metrics.base import MetricResult


def export_metrics_json(
    results: Iterable[MetricResult],
    destination: str | Path,
    *,
    experiment_metadata: Mapping[str, Any] | None = None,
    experiment_fingerprint: str | None = None,
    run_state: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
) -> Path:
    """Write metric results in the stable JSON report envelope.

    When resolved experiment metadata is supplied it is included additively
    under ``experiment_metadata`` without changing the existing metric rows.
    """
    rows = list(results)
    if any(not isinstance(result, MetricResult) for result in rows):
        raise TypeError("results must contain MetricResult instances")
    records = [asdict(result) for result in rows]
    payload: dict[str, object] = {
        "schema_version": "1.0",
        "results": records,
    }
    if experiment_metadata is not None:
        payload["experiment_metadata"] = copy.deepcopy(dict(experiment_metadata))
    if experiment_fingerprint:
        payload["experiment_fingerprint"] = experiment_fingerprint
    if run_state is not None:
        state = copy.deepcopy(dict(run_state))
        payload["run_state"] = state
        if state.get("status") is not None:
            payload["experiment_status"] = state.get("status")
        for source_key, target_key in (
            ("planned", "planned_executions"),
            ("completed", "completed_executions"),
            ("skipped", "skipped_executions"),
            ("failed", "failed_executions"),
            ("remaining", "remaining_executions"),
        ):
            if state.get(source_key) is not None:
                payload[target_key] = state.get(source_key)
        if state.get("stop_reason") is not None:
            payload["stop_reason"] = state.get("stop_reason")
    if isinstance(manifest, Mapping):
        for key in (
            "experiment_identity",
            "model_revision_provenance",
            "custom_architecture_provenance",
            "local_port_provenance",
        ):
            value = manifest.get(key)
            if value is not None:
                payload[key] = copy.deepcopy(value)
    architecture_names = sorted(
        {str(result.architecture) for result in rows if result.architecture}
    )
    if architecture_names:
        payload["architectures"] = {
            architecture: [
                record
                for record in records
                if record.get("architecture") == architecture
            ]
            for architecture in architecture_names
        }
    run_ids = sorted({str(result.run_id) for result in rows if result.run_id})
    if len(run_ids) == 1:
        payload["run_id"] = run_ids[0]
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    return path
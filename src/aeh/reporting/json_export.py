"""JSON export for metric results."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path

from aeh.metrics.base import MetricResult


def export_metrics_json(
    results: Iterable[MetricResult], destination: str | Path
) -> Path:
    """Write metric results in the stable JSON report envelope."""
    rows = list(results)
    if any(not isinstance(result, MetricResult) for result in rows):
        raise TypeError("results must contain MetricResult instances")
    records = [asdict(result) for result in rows]
    payload: dict[str, object] = {
        "schema_version": "1.0",
        "results": records,
    }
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
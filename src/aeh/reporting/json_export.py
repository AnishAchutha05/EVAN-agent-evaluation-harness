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
    payload = {
        "schema_version": "1.0",
        "results": [asdict(result) for result in rows],
    }
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    return path
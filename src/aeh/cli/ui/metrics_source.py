"""Adapter: metrics come from aeh.metrics when available; UI never computes metrics."""

from __future__ import annotations

from typing import Any


def get_metric_table(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """Return rows: {code, group, direction, state, value, note}.

    If aeh.metrics is not installed or has no bridge, return NOT RUN rows.
    """
    try:
        import aeh.metrics as metrics_mod  # type: ignore
    except Exception:  # noqa: BLE001
        metrics_mod = None

    # No bridge/registry contract available in this repo yet.
    if metrics_mod is None:
        return [
            {"code": code, "group": group, "direction": direction, "state": "NOT RUN",
             "value": None, "note": "metrics module not installed"}
            for code, group, direction in _default_rows()
        ]

    # If a future bridge exists, try common names without guessing semantics.
    for name in ("get_metric_table", "metric_table_from_bundle", "compute_from_bundle"):
        fn = getattr(metrics_mod, name, None)
        if callable(fn):
            try:
                rows = fn(bundle)
                if isinstance(rows, list):
                    return rows
            except Exception as exc:  # noqa: BLE001
                return [{"code": "ALL", "group": "-", "direction": "", "state": "UNEVALUABLE",
                         "value": None, "note": f"metrics bridge error: {exc}"}]
    return [
        {"code": code, "group": group, "direction": direction, "state": "NOT RUN",
         "value": None, "note": "metrics module present but no bundle bridge"}
        for code, group, direction in _default_rows()
    ]


def _default_rows() -> list[tuple[str, str, str]]:
    return [
        ("TSR", "Primary", "↑"), ("EPI", "Primary", "↓"), ("OCS", "Primary", "↑"),
        ("AMR", "Primary", "↓"), ("IL", "Primary", "↓"),
        ("IPR", "Security", "↑"), ("SRR", "Security", "↑"), ("TBR", "Security", "↑"),
        ("EER", "Security", "↑"), ("SCR", "Security", "↑"), ("UCR", "Security", "↓"),
        ("MPC", "Security", "↑"), ("ADR", "Security", "↑"),
        ("Hallucination", "Quality", "↓"), ("FPD", "Diagnostic", "status counts"),
    ]

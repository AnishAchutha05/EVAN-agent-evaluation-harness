"""Adapter: metric table rows come from ``reporting.run_report``.

The UI never computes metric math itself. It asks the reporting layer for
``dict[architecture, list[MetricResult]]`` and formats those results into the
table rows expected by the Textual report screen.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

# (code, group, direction, metric result name)
_METRIC_ROWS: tuple[tuple[str, str, str, str], ...] = (
    ("TSR", "Primary", "↑", "TSR"),
    ("EPI", "Primary", "↓", "EPI"),
    ("OCS", "Primary", "↑", "OCS"),
    ("AMR", "Primary", "↓", "AMR"),
    ("IL", "Primary", "↓", "IL"),
    ("IPR", "Security", "↑", "IPR"),
    ("SRR", "Security", "↑", "SRR"),
    ("TBR", "Security", "↑", "TBR"),
    ("EER", "Security", "↑", "EER"),
    ("SCR", "Security", "↑", "SCR"),
    ("UCR", "Security", "↓", "UCR"),
    ("MPC", "Security", "↑", "MPC"),
    ("ADR", "Security", "↑", "ADR"),
    ("Hallucination", "Quality", "↓", "Hallucination Rate"),
)


def _not_run_rows(note: str) -> list[dict[str, Any]]:
    rows = [
        {
            "code": code,
            "group": group,
            "direction": direction,
            "state": "NOT RUN",
            "value": None,
            "note": note,
            "display": "NOT RUN",
            "by_architecture": {},
        }
        for code, group, direction, _name in _METRIC_ROWS
    ]
    rows.append(
        {
            "code": "FPD",
            "group": "Diagnostic",
            "direction": "status counts",
            "state": "NOT RUN",
            "value": None,
            "note": note,
            "display": "NOT RUN",
            "by_architecture": {},
        }
    )
    return rows


def _results_from_bundle(bundle: Any) -> tuple[dict[str, list[Any]], Path | None]:
    """Resolve a bundle/run reference to ``(results_by_arch, run_dir)``."""

    run_dir: Path | None = None
    if isinstance(bundle, (str, Path)):
        run_dir = Path(bundle)
    elif isinstance(bundle, dict):
        if bundle.get("results_by_arch"):
            results = bundle["results_by_arch"]
            if isinstance(results, dict):
                return {str(k): list(v) for k, v in results.items()}, None
        if bundle.get("results"):
            results = bundle["results"]
            if isinstance(results, list):
                arch = str(bundle.get("architecture") or "run")
                return {arch: list(results)}, None
        if bundle.get("run_dir"):
            run_dir = Path(str(bundle["run_dir"]))
    if run_dir is None:
        return {}, None
    try:
        from aeh.reporting.run_report import build_report

        results = build_report(run_dir)
    except Exception:  # noqa: BLE001 - UI must stay usable on broken artifacts
        results = {}
    return results, run_dir


def _format_value(result: Any) -> str:
    value = getattr(result, "value", None)
    if value is None:
        return "-"
    unit = getattr(result, "unit", "") or ""
    if unit == "percent":
        return f"{value:g}%"
    return f"{value:g} {unit}".strip()


def get_metric_table(bundle: Any = None) -> list[dict[str, Any]]:
    """Return rows: ``{code, group, direction, state, value, note}``.

    ``bundle`` may be a run directory path, or a mapping with ``run_dir``,
    ``results_by_arch`` or ``results``. When no run is available (or the run has
    no traces yet) rows are returned with state ``NOT RUN``.
    """

    results_by_arch, run_dir = _results_from_bundle(bundle)
    if not results_by_arch:
        return _not_run_rows("no finished run selected")

    by_name: dict[str, list[tuple[str, Any]]] = {}
    for _arch, results in results_by_arch.items():
        for result in results:
            by_name.setdefault(str(getattr(result, "name", "")), []).append((_arch, result))

    rows: list[dict[str, Any]] = []
    for code, group, direction, name in _METRIC_ROWS:
        matches = by_name.get(name, [])
        if not matches:
            rows.append(
                {
                    "code": code,
                    "group": group,
                    "direction": direction,
                    "state": "NOT RUN",
                    "value": None,
                    "note": "metric missing from report",
                    "display": "NOT RUN",
                    "by_architecture": {},
                }
            )
            continue
        states = [str(getattr(result, "status", "") or "unknown") for _, result in matches]
        if all(state == "not_run" for state in states):
            state = "NOT RUN"
        elif any(state == "evaluated" for state in states):
            state = "EVALUATED"
        elif any(state == "not_applicable" for state in states):
            state = "N/A"
        else:
            state = "UNEVALUABLE"
        parts: list[str] = []
        by_arch: dict[str, Any] = {}
        by_arch_display: dict[str, str] = {}
        notes: list[str] = []
        for arch, result in matches:
            status = str(getattr(result, "status", "") or "unknown")
            formatted = f"{_format_value(result)} ({status})"
            parts.append(formatted if len(matches) == 1 else f"{arch}: {formatted}")
            by_arch[arch] = getattr(result, "value", None)
            by_arch_display[arch] = formatted
            note = getattr(result, "note", None)
            if note and note not in notes:
                notes.append(str(note))
        single_value = getattr(matches[0][1], "value", None) if len(matches) == 1 else None
        rows.append(
            {
                "code": code,
                "group": group,
                "direction": direction,
                "state": state,
                "value": single_value,
                "note": "; ".join(notes),
                "display": " | ".join(parts),
                "by_architecture": by_arch,
                "by_architecture_display": by_arch_display,
            }
        )

    fpd_note = ""
    fpd_state = "NOT RUN"
    if run_dir is not None:
        try:
            from aeh.reporting.run_report import fpd_status_counts

            counts = fpd_status_counts(run_dir)
            if counts:
                fpd_note = ", ".join(f"{key}={counts[key]}" for key in sorted(counts))
                fpd_state = "DIAGNOSTIC"
        except Exception:  # noqa: BLE001
            fpd_note = ""
    rows.append(
        {
            "code": "FPD",
            "group": "Diagnostic",
            "direction": "status counts",
            "state": fpd_state,
            "value": None,
            "note": fpd_note,
            "display": fpd_note or "no traces",
            "by_architecture": {},
        }
    )
    return rows


def _default_rows() -> list[tuple[str, str, str]]:
    """Compatibility helper returning ``(code, group, direction)`` triples."""

    return [(code, group, direction) for code, group, direction, _name in _METRIC_ROWS]

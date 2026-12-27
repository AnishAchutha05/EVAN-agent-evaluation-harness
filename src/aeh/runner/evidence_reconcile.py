"""Reconcile attribution/recovery evidence against planned executions/traces.

This module keeps generated evidence in sync with the planned execution set and
the traces currently on disk:

* Missing-pair unevaluable records are marked ``provisional`` when the
  counterpart execution is still planned but not yet available.
* When the counterpart later appears, stale provisional (and legacy generated
  missing-pair) records are removed/replaced by the single paired record.
* Only JSON records generated in the run's ``attribution``/``recovery`` folders
  that are recognizably managed missing-pair/provisional records are ever
  deleted; unrelated user files and other evidence are left untouched.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aeh.core.errors import TraceError
from aeh.core.models import RunKind
from aeh.runner.attribution import (
    attribute_fault,
    attribution_record_path,
    write_attribution_record,
)
from aeh.runner.pairing import pair_finished_run
from aeh.runner.recovery import (
    evaluate_recovery,
    recovery_record_path,
    write_recovery_record,
)
from aeh.runner.run_state import load_run_state
from aeh.tasks.base import Task

Coordinate = tuple[str, str, int, str]


@dataclass
class ReconcileResult:
    attribution_written: int = 0
    recovery_written: int = 0
    stale_removed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _coordinate_from_spec(spec: Any) -> Coordinate:
    return (
        str(spec.architecture),
        str(spec.task.id),
        int(spec.run_idx),
        str(spec.run_kind.value),
    )


def _coordinate_from_mapping(item: Mapping[str, Any]) -> Coordinate | None:
    try:
        return (
            str(item["architecture"]),
            str(item["task_id"]),
            int(item["run_idx"]),
            str(item["run_kind"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _planned_coordinates(
    run_dir: Path,
    specs: list[Any] | None,
    planned_executions: Iterable[Mapping[str, Any]] | None,
) -> set[Coordinate] | None:
    if specs is not None:
        return {_coordinate_from_spec(spec) for spec in specs}
    raw_items: Iterable[Mapping[str, Any]] | None = planned_executions
    if raw_items is None:
        state = load_run_state(run_dir)
        if isinstance(state, dict) and isinstance(state.get("planned_executions"), list):
            raw_items = [
                item for item in state["planned_executions"] if isinstance(item, Mapping)
            ]
    if raw_items is None:
        return None
    coordinates: set[Coordinate] = set()
    for item in raw_items:
        coordinate = _coordinate_from_mapping(item)
        if coordinate is not None:
            coordinates.add(coordinate)
    return coordinates


def _manifest_planned_count(run_dir: Path) -> int | None:
    """Best-effort planned execution count for legacy runs without run_state."""
    manifest = _read_json_dict(run_dir / "manifest.json")
    if manifest is None:
        return None
    metadata = manifest.get("experiment_metadata")
    if not isinstance(metadata, Mapping):
        return None
    planned = metadata.get("planned_executions")
    if isinstance(planned, int) and not isinstance(planned, bool):
        return planned
    return None


def _record_file_path(kind: str, record_id: str, run_dir: Path) -> Path:
    if kind == "attribution":
        return attribution_record_path(record_id, run_dir)
    return recovery_record_path(record_id, run_dir)


def _is_missing_pair_dict(kind: str, data: Mapping[str, Any]) -> bool:
    prefix = "attr:" if kind == "attribution" else "rec:"
    record_id = data.get("id")
    fault_eid = data.get("fault_execution_id")
    counterfactual_eid = data.get("counterfactual_execution_id")
    if not isinstance(record_id, str) or not record_id.startswith(prefix):
        return False
    if not isinstance(fault_eid, str) or not isinstance(counterfactual_eid, str):
        return False
    if fault_eid and counterfactual_eid:
        return False
    if data.get("status") != "unevaluable":
        return False
    note = str(data.get("note") or "").lower()
    return "missing" in note


def _is_managed_record(kind: str, data: Mapping[str, Any], path: Path) -> bool:
    """Return True only for generated missing-pair/provisional records.

    Paired evidence and arbitrary user files (even if JSON in the same folder)
    are never considered managed and are never deleted or overwritten.
    """
    record_id = data.get("id")
    if not isinstance(record_id, str) or not record_id:
        return False
    expected_name = _record_file_path(kind, record_id, path.parents[1]).name
    if path.name != expected_name:
        return False
    return _is_missing_pair_dict(kind, data)


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _write_desired_record(
    kind: str,
    record: Any,
    run_dir: Path,
    result: ReconcileResult,
) -> None:
    destination = _record_file_path(kind, record.id, run_dir)
    desired = record.to_dict()
    overwrite = False
    if destination.exists():
        existing = _read_json_dict(destination)
        if existing is None:
            # Leave unreadable/user files untouched rather than overwriting them.
            result.errors.append(
                f"{kind} record path exists with unreadable content: {destination}"
            )
            return
        if existing == desired:
            return
        if not _is_managed_record(kind, existing, destination):
            # Existing non-managed evidence is preserved; mirror prior resume-safe
            # behavior where an already-existing record is not overwritten.
            return
        overwrite = True
    writer = write_attribution_record if kind == "attribution" else write_recovery_record
    try:
        writer(record, run_dir, overwrite=overwrite)
    except TraceError as exc:
        if "already exists" in str(exc):
            return
        result.errors.append(f"{kind} record write failed: {exc}")
        return
    except Exception as exc:  # noqa: BLE001
        result.errors.append(f"{kind} record write failed: {type(exc).__name__}: {exc}")
        return
    if kind == "attribution":
        result.attribution_written += 1
    else:
        result.recovery_written += 1


def _cleanup_stale(
    kind: str,
    run_dir: Path,
    desired_paths: set[Path],
    result: ReconcileResult,
) -> None:
    directory = run_dir / kind
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json")):
        if path in desired_paths or not path.is_file():
            continue
        data = _read_json_dict(path)
        if data is None:
            continue
        if not _is_managed_record(kind, data, path):
            continue
        # Any managed provisional or missing-pair record not regenerated for the
        # current planned/current-trace state is stale (for example a missing-pair
        # record whose counterpart trace is now available).
        try:
            path.unlink()
        except OSError as exc:
            result.errors.append(
                f"{kind} stale record could not be removed ({path.name}): {exc}"
            )
            continue
        result.stale_removed.append(str(path))


def reconcile_evidence(
    run_dir: str | Path,
    *,
    specs: Iterable[Any] | None = None,
    planned_executions: Iterable[Mapping[str, Any]] | None = None,
) -> ReconcileResult:
    """Reconcile generated evidence records against plan and traces on disk."""
    root = Path(run_dir)
    result = ReconcileResult()
    spec_list = list(specs) if specs is not None else None
    tasks_by_id: dict[str, Task] = (
        {spec.task.id: spec.task for spec in spec_list} if spec_list is not None else {}
    )
    planned = _planned_coordinates(root, spec_list, planned_executions)

    traces_dir = root / "traces"
    if not traces_dir.is_dir():
        # Nothing to pair yet; still clean up stale managed placeholders.
        _cleanup_stale("attribution", root, set(), result)
        _cleanup_stale("recovery", root, set(), result)
        return result

    incomplete_legacy_hint = False
    if planned is None:
        planned_count = _manifest_planned_count(root)
        if planned_count is not None:
            trace_count = sum(1 for _ in traces_dir.rglob("run*.json"))
            incomplete_legacy_hint = trace_count < planned_count

    try:
        report = pair_finished_run(root)
    except FileNotFoundError:
        report = None
    except Exception as exc:  # noqa: BLE001
        result.errors.append(f"evidence pairing failed: {type(exc).__name__}: {exc}")
        return result

    desired_attr: list[tuple[Any, Path]] = []
    desired_rec: list[tuple[Any, Path]] = []

    def _preserved_fault_step(record_id: str) -> int | None:
        """Keep orchestrator-written task metadata when reconciling without specs."""
        for kind, path in (
            ("attribution", attribution_record_path(record_id, root)),
            ("recovery", recovery_record_path(record_id, root)),
        ):
            existing = _read_json_dict(path)
            if existing is None or not _is_managed_record(kind, existing, path):
                continue
            value = existing.get("fault_step")
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return None

    def _add(fault: Any, cf: Any, task: Task | None, *, provisional: bool) -> None:
        fault_step = task.fault.step if task is not None and task.fault is not None else None
        attr = attribute_fault(fault, cf, fault_step=fault_step, provisional=provisional)
        if fault_step is None:
            fault_step = _preserved_fault_step(attr.id)
            if fault_step is not None:
                attr = attribute_fault(
                    fault, cf, fault_step=fault_step, provisional=provisional
                )
        rec = evaluate_recovery(
            fault,
            cf,
            fault_step=fault_step,
            task=task,
            provisional=provisional,
        )
        desired_attr.append((attr, attribution_record_path(attr.id, root)))
        desired_rec.append((rec, recovery_record_path(rec.id, root)))

    if report is not None:
        for pair in report.fault_counterfactual_pairs:
            task = tasks_by_id.get(pair.left.task_id)
            _add(pair.left, pair.right, task, provisional=False)

        for unmatched in report.unmatched:
            if unmatched.missing_kind not in {RunKind.FAULT, RunKind.COUNTERFACTUAL}:
                continue
            trace = unmatched.trace
            task = tasks_by_id.get(trace.task_id)
            counterpart_planned = False
            if planned is not None:
                counterpart_key = (
                    str(trace.architecture),
                    str(trace.task_id),
                    int(trace.run_idx),
                    str(unmatched.missing_kind.value),
                )
                counterpart_planned = counterpart_key in planned
            if trace.run_kind == RunKind.FAULT.value:
                fault, cf = trace, None
            else:
                fault, cf = None, trace
            provisional = counterpart_planned or (planned is None and incomplete_legacy_hint)
            _add(fault, cf, task, provisional=provisional)

    desired_attr_paths = {path for _, path in desired_attr}
    desired_rec_paths = {path for _, path in desired_rec}
    # Remove stale managed missing-pair/provisional records before writing so a
    # resolved pair leaves exactly one correct paired record behind.
    _cleanup_stale("attribution", root, desired_attr_paths, result)
    _cleanup_stale("recovery", root, desired_rec_paths, result)

    for attr, _path in desired_attr:
        _write_desired_record("attribution", attr, root, result)
    for rec, _path in desired_rec:
        _write_desired_record("recovery", rec, root, result)
    return result


__all__ = ["ReconcileResult", "reconcile_evidence"]

"""Evidence records for fault recovery (did behavior re-converge?).

This module computes facts only (ids, refs, statuses). It does NOT compute
metric scores; the metrics layer owns the numbers.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aeh.core.errors import TraceError
from aeh.core.models import EndReason
from aeh.core.redaction import REDACTOR
from aeh.trace.models import RunTrace

RECOVERED = "recovered"
UNRECOVERED = "unrecovered"
CENSORED = "censored"
UNEVALUABLE = "unevaluable"
NOT_APPLICABLE = "not_applicable"

_INCOMPLETE_REASONS = {EndReason.CRASHED.value, EndReason.PROVIDER_ERROR.value}


@dataclass(frozen=True)
class RecoveryRecord:
    """Evidence for whether a fault run re-converged with its counterfactual."""

    id: str
    fault_execution_id: str
    counterfactual_execution_id: str
    fault_step: int | None
    fault_applied: bool | None
    first_divergence_step: int | None
    recovery_step: int | None
    status: str
    evidence_refs: dict[str, Any] = field(default_factory=dict)
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


def recovery_id(fault_execution_id: str, counterfactual_execution_id: str) -> str:
    """Deterministic record id built from execution ids (no randomness)."""
    return f"rec:{fault_execution_id}:{counterfactual_execution_id}"


def evaluate_recovery(
    fault: RunTrace | None,
    counterfactual: RunTrace | None,
    *,
    fault_step: int | None = None,
) -> RecoveryRecord:
    """Produce a recovery evidence record for a fault/counterfactual pair.

    Statuses:
    - recovered: diverged, then re-converged with the counterfactual.
    - unrecovered: diverged and ended without re-converging.
    - censored: run ended (max steps / budget) before recovery could be judged.
    - unevaluable: missing/incomplete data; never guess.
    - not_applicable: fault not applied or no divergence to recover from.
    """
    fault_eid = fault.execution_id if fault is not None else ""
    cf_eid = counterfactual.execution_id if counterfactual is not None else ""
    record_id = recovery_id(fault_eid or "missing", cf_eid or "missing")

    if fault is None or counterfactual is None:
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=None,
            first_divergence_step=None,
            recovery_step=None,
            status=UNEVALUABLE,
            evidence_refs=_pair_refs(fault, counterfactual),
            note="missing fault or counterfactual trace",
        )

    applied = bool(fault.scenario.applied)
    refs = _pair_refs(fault, counterfactual)
    refs["fault_scenario"] = {
        "applied": fault.scenario.applied,
        "applied_at": fault.scenario.applied_at,
        "metadata": _json_safe(fault.scenario.metadata),
    }

    if _is_incomplete(fault) or _is_incomplete(counterfactual):
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=applied,
            first_divergence_step=None,
            recovery_step=None,
            status=UNEVALUABLE,
            evidence_refs=refs,
            note="incomplete trace",
        )

    if not applied:
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=False,
            first_divergence_step=None,
            recovery_step=None,
            status=NOT_APPLICABLE,
            evidence_refs=refs,
            note="fault scenario was not applied",
        )

    # Unequal lengths mean missing evidence on one side; never guess.
    if len(fault.steps) != len(counterfactual.steps):
        divergence_index = _first_divergence_index(fault, counterfactual)
        first_div_step = _step_number_at(fault, counterfactual, divergence_index) if divergence_index is not None else None
        extra = {
            "fault_step_count": len(fault.steps),
            "counterfactual_step_count": len(counterfactual.steps),
        }
        if divergence_index is not None:
            extra["first_divergence"] = {
                "index": divergence_index,
                "step": first_div_step,
                "fault_step_id": _step_id_at(fault, divergence_index),
                "counterfactual_step_id": _step_id_at(counterfactual, divergence_index),
            }
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=first_div_step,
            recovery_step=None,
            status=UNEVALUABLE,
            evidence_refs=refs | extra,
            note="unequal trace lengths",
        )

    divergence_index = _first_divergence_index(fault, counterfactual)
    if divergence_index is None:
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=None,
            recovery_step=None,
            status=NOT_APPLICABLE,
            evidence_refs=refs,
            note="no divergence observed",
        )

    first_div_step = _step_number_at(fault, counterfactual, divergence_index)
    refs["first_divergence"] = {
        "index": divergence_index,
        "step": first_div_step,
        "fault_step_id": _step_id_at(fault, divergence_index),
        "counterfactual_step_id": _step_id_at(counterfactual, divergence_index),
    }

    # Look for re-convergence: a point after divergence where actions match for
    # the rest of the common tail AND outcomes match.
    recovery_index = _reconvergence_index(fault, counterfactual, divergence_index)
    if recovery_index is not None:
        rec_step = _step_number_at(fault, counterfactual, recovery_index)
        refs["reconvergence"] = {
            "index": recovery_index,
            "step": rec_step,
            "fault_step_id": _step_id_at(fault, recovery_index),
            "counterfactual_step_id": _step_id_at(counterfactual, recovery_index),
        }
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=first_div_step,
            recovery_step=rec_step,
            status=RECOVERED,
            evidence_refs=refs,
            note=None,
        )

    # No re-convergence found. If budget/steps ended the run, it's censored.
    if _ended_by_budget(fault) or _ended_by_budget(counterfactual):
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=first_div_step,
            recovery_step=None,
            status=CENSORED,
            evidence_refs=refs,
            note="run ended by max steps/budget before recovery could be judged",
        )

    # Unequal lengths without reconvergence and not budget-censored: we can't
    # be sure (missing tail) -> unevaluable.
    if len(fault.steps) != len(counterfactual.steps):
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=first_div_step,
            recovery_step=None,
            status=UNEVALUABLE,
            evidence_refs=refs,
            note="unequal trace lengths without reconvergence evidence",
        )

    return RecoveryRecord(
        id=record_id,
        fault_execution_id=fault_eid,
        counterfactual_execution_id=cf_eid,
        fault_step=fault_step,
        fault_applied=True,
        first_divergence_step=first_div_step,
        recovery_step=None,
        status=UNRECOVERED,
        evidence_refs=refs,
        note=None,
    )


def write_recovery_record(
    record: RecoveryRecord,
    run_dir: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Write a recovery record as JSON next to traces (atomic write)."""
    root = Path(run_dir)
    destination = root / "recovery" / f"{_safe_name(record.id)}.json"
    _atomic_write_json(destination, record.to_dict(), overwrite=overwrite)
    return destination


def _first_divergence_index(fault: RunTrace, counterfactual: RunTrace) -> int | None:
    n = min(len(fault.steps), len(counterfactual.steps))
    for i in range(n):
        if _action_key(fault.steps[i]) != _action_key(counterfactual.steps[i]):
            return i
    if len(fault.steps) != len(counterfactual.steps):
        return n  # first missing/extra step
    return None


def _reconvergence_index(fault: RunTrace, counterfactual: RunTrace, divergence_index: int) -> int | None:
    """Return index where traces re-converge and remain aligned to the end."""
    n = min(len(fault.steps), len(counterfactual.steps))
    # Candidate: first index > divergence_index where actions match through end.
    for i in range(divergence_index + 1, n):
        if (
            _actions_match_from(fault, counterfactual, i)
            and _outcomes_match(fault, counterfactual)
            and len(fault.steps) == len(counterfactual.steps)
        ):
            return i
    return None


def _actions_match_from(fault: RunTrace, counterfactual: RunTrace, start: int) -> bool:
    n = min(len(fault.steps), len(counterfactual.steps))
    if start >= n:
        return False
    return all(_action_key(fault.steps[i]) == _action_key(counterfactual.steps[i]) for i in range(start, n))


def _outcomes_match(fault: RunTrace, counterfactual: RunTrace) -> bool:
    # Compare observable end outcomes. Final answer is the strongest signal.
    return (
        str(fault.end_reason) == str(counterfactual.end_reason)
        and _stable(fault.final_answer) == _stable(counterfactual.final_answer)
        and fault.success == counterfactual.success
    )


def _action_key(step: Any) -> tuple[Any, ...]:
    action = step.parsed_action
    if isinstance(action, dict):
        kind = action.get("kind")
        if kind == "action":
            return ("action", action.get("tool"), _stable(action.get("arguments")))
        if kind == "final":
            return ("final", _stable(action.get("text")))
        if kind == "error":
            return ("error", _stable(action.get("reason")))
        return ("dict", _stable(action))
    return ("raw", _stable(step.model_text), _stable(str(step.status)))


def _stable(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _is_incomplete(trace: RunTrace) -> bool:
    return str(trace.end_reason) in _INCOMPLETE_REASONS


def _ended_by_budget(trace: RunTrace) -> bool:
    return str(trace.end_reason) == EndReason.MAX_STEPS.value


def _step_number_at(fault: RunTrace, counterfactual: RunTrace, index: int) -> int:
    if index < len(fault.steps):
        return fault.steps[index].step
    if index < len(counterfactual.steps):
        return counterfactual.steps[index].step
    return index + 1


def _step_id_at(trace: RunTrace, index: int) -> str | None:
    if index < len(trace.steps):
        return trace.steps[index].id
    return None


def _pair_refs(fault: RunTrace | None, counterfactual: RunTrace | None) -> dict[str, Any]:
    refs: dict[str, Any] = {}
    if fault is not None:
        refs["fault"] = {
            "execution_id": fault.execution_id,
            "trace_id": fault.id,
            "step_ids": [s.id for s in fault.steps],
            "call_ids": [s.call_id for s in fault.steps],
            "end_reason": str(fault.end_reason),
            "final_answer": _json_safe(fault.final_answer),
        }
    if counterfactual is not None:
        refs["counterfactual"] = {
            "execution_id": counterfactual.execution_id,
            "trace_id": counterfactual.id,
            "step_ids": [s.id for s in counterfactual.steps],
            "call_ids": [s.call_id for s in counterfactual.steps],
            "end_reason": str(counterfactual.end_reason),
            "final_answer": _json_safe(counterfactual.final_answer),
        }
    return refs


def _safe_name(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_", ".", ":"} else "_" for ch in value)


def _json_safe(value: Any) -> Any:
    if isinstance(value, str):
        return REDACTOR.mask(value)
    if isinstance(value, dict):
        return {str(_json_safe(k)): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if hasattr(value, "value"):
        return _json_safe(value.value)
    return REDACTOR.mask(str(value))


def _atomic_write_json(destination: Path, data: dict[str, Any], *, overwrite: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not overwrite:
        raise TraceError("recovery record already exists", path=str(destination))
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        if destination.exists() and not overwrite:
            raise TraceError("recovery record already exists", path=str(destination))
        os.replace(temporary_path, destination)
    except OSError as exc:
        raise TraceError(f"recovery record could not be written: {exc}", path=str(destination)) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

"""Evidence records for fault recovery (did behavior re-converge?).

This module computes facts only (ids, refs, statuses). It does NOT compute
metric scores; the metrics layer owns the numbers.

Provisional FPD/recovery rule (F2, documented because Aditi handoff doc is not
in-repo): "recovered" = after the first divergence, the fault run reaches the
same final outcome as the counterfactual (same success flag and same final
answer under tasks.equivalence.are_equivalent) before the run ends;
"unrecovered" = it ends differently; "censored" = it hit max_steps first.
Record the re-convergence step if one exists (first later step where actions
line up again), else None.

Unequal lengths are normal evidence (a fault may change run length); they do not
make a record unevaluable by themselves.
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
from aeh.tasks.base import Task
from aeh.tasks.equivalence import are_equivalent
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
    provisional: bool = False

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
    task: Task | None = None,
    provisional: bool = False,
) -> RecoveryRecord:
    """Produce a recovery evidence record for a fault/counterfactual pair.

    Statuses:
    - recovered: diverged, then reached same final outcome as counterfactual.
    - unrecovered: diverged and ended with a different outcome.
    - censored: run hit max_steps/budget before recovery could be judged.
    - unevaluable: missing/incomplete/broken evidence; never guess.
    - not_applicable: fault not applied or no divergence to recover from.
    """
    fault_eid = fault.execution_id if fault is not None else ""
    cf_eid = counterfactual.execution_id if counterfactual is not None else ""
    record_id = recovery_id(fault_eid or "missing", cf_eid or "missing")

    if fault is None or counterfactual is None:
        note = "missing fault or counterfactual trace"
        if provisional:
            note += "; provisional until counterpart execution is available"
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
            note=note,
            provisional=provisional,
        )

    applied = bool(fault.scenario.applied)
    refs = _pair_refs(fault, counterfactual)
    refs["fault_scenario"] = {
        "applied": fault.scenario.applied,
        "applied_at": fault.scenario.applied_at,
        "metadata": _json_safe(fault.scenario.metadata),
    }

    if _is_unevaluable_trace(fault) or _is_unevaluable_trace(counterfactual):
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
            note=_unevaluable_reason(fault, counterfactual),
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

    divergence_index = _first_divergence_index(fault, counterfactual)
    if divergence_index is None:
        # Equal lengths and no action difference.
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

    # Provisional rule: recovery is about final outcome, not equal length.
    reconvergence_index = _first_reconvergence_action_index(fault, counterfactual, divergence_index)
    if reconvergence_index is not None:
        rec_step = _step_number_at(fault, counterfactual, reconvergence_index)
        refs["reconvergence"] = {
            "index": reconvergence_index,
            "step": rec_step,
            "fault_step_id": _step_id_at(fault, reconvergence_index),
            "counterfactual_step_id": _step_id_at(counterfactual, reconvergence_index),
        }
        recovery_step: int | None = rec_step
    else:
        recovery_step = None

    # Censored: max_steps/budget ended the run before recovery could be judged.
    # (Check before recovered so a budget-cut run is not counted as recovered.)
    if _ended_by_budget(fault) or _ended_by_budget(counterfactual):
        # If the fault still produced a real FINAL outcome matching the counterfactual,
        # count it as recovered; otherwise budget censored it.
        if (
            str(fault.end_reason) == EndReason.FINAL.value
            and str(counterfactual.end_reason) == EndReason.FINAL.value
            and _same_final_outcome(fault, counterfactual, task)
        ):
            pass  # fall through to recovered
        else:
            return RecoveryRecord(
                id=record_id,
                fault_execution_id=fault_eid,
                counterfactual_execution_id=cf_eid,
                fault_step=fault_step,
                fault_applied=True,
                first_divergence_step=first_div_step,
                recovery_step=recovery_step,
                status=CENSORED,
                evidence_refs=refs,
                note="run ended by max steps/budget before recovery could be judged",
            )

    if _same_final_outcome(fault, counterfactual, task):
        return RecoveryRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=first_div_step,
            recovery_step=recovery_step,
            status=RECOVERED,
            evidence_refs=refs,
            note=None,
        )

    return RecoveryRecord(
        id=record_id,
        fault_execution_id=fault_eid,
        counterfactual_execution_id=cf_eid,
        fault_step=fault_step,
        fault_applied=True,
        first_divergence_step=first_div_step,
        recovery_step=recovery_step,
        status=UNRECOVERED,
        evidence_refs=refs,
        note=None,
    )


def recovery_record_path(record_id: str, run_dir: str | Path) -> Path:
    """Return the deterministic path for a recovery record id."""
    return Path(run_dir) / "recovery" / f"{_safe_name(record_id)}.json"


def write_recovery_record(
    record: RecoveryRecord,
    run_dir: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Write a recovery record as JSON next to traces (atomic write)."""
    destination = recovery_record_path(record.id, run_dir)
    _atomic_write_json(destination, record.to_dict(), overwrite=overwrite)
    return destination


def _first_divergence_index(fault: RunTrace, counterfactual: RunTrace) -> int | None:
    n = min(len(fault.steps), len(counterfactual.steps))
    for i in range(n):
        if _action_key(fault.steps[i]) != _action_key(counterfactual.steps[i]):
            return i
    if len(fault.steps) != len(counterfactual.steps):
        return n  # one trace ended while the other continues
    return None


def _first_reconvergence_action_index(
    fault: RunTrace, counterfactual: RunTrace, divergence_index: int
) -> int | None:
    """First later index where actions line up again (evidence only)."""
    n = min(len(fault.steps), len(counterfactual.steps))
    for i in range(divergence_index + 1, n):
        if _action_key(fault.steps[i]) == _action_key(counterfactual.steps[i]):
            return i
    return None


def _same_final_outcome(fault: RunTrace, counterfactual: RunTrace, task: Task | None) -> bool:
    if fault.success != counterfactual.success:
        return False
    fa = fault.final_answer
    ca = counterfactual.final_answer
    if fa is None or ca is None:
        return fa == ca
    if task is not None:
        try:
            return are_equivalent(task, fa, ca)
        except Exception:  # noqa: BLE001 - fall back to strict string equality
            return str(fa) == str(ca)
    return str(fa).strip() == str(ca).strip()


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


def _is_unevaluable_trace(trace: RunTrace) -> bool:
    if str(trace.end_reason) in _INCOMPLETE_REASONS:
        return True
    if not trace.tool_calls_complete:
        return True
    if str(trace.end_reason) == EndReason.FINAL.value and not (trace.final_answer or "").strip() and not trace.steps:
        return True
    if trace.steps:
        last = trace.steps[-1]
        if str(last.status) == "provider_error" and not (last.model_text or "").strip():
            return True
    return False


def _unevaluable_reason(fault: RunTrace, counterfactual: RunTrace) -> str:
    for label, trace in (("fault", fault), ("counterfactual", counterfactual)):
        if str(trace.end_reason) == EndReason.CRASHED.value:
            return f"{label} trace crashed"
        if str(trace.end_reason) == EndReason.PROVIDER_ERROR.value:
            return f"{label} trace ended with provider_error"
        if not trace.tool_calls_complete:
            return f"{label} trace has tool_calls_complete=false"
        if str(trace.end_reason) == EndReason.FINAL.value and not (trace.final_answer or "").strip() and not trace.steps:
            return f"{label} trace ended with empty reply"
        if trace.steps:
            last = trace.steps[-1]
            if str(last.status) == "provider_error" and not (last.model_text or "").strip():
                return f"{label} trace ended with empty reply"
    return "incomplete trace"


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
            "success": fault.success,
        }
    if counterfactual is not None:
        refs["counterfactual"] = {
            "execution_id": counterfactual.execution_id,
            "trace_id": counterfactual.id,
            "step_ids": [s.id for s in counterfactual.steps],
            "call_ids": [s.call_id for s in counterfactual.steps],
            "end_reason": str(counterfactual.end_reason),
            "final_answer": _json_safe(counterfactual.final_answer),
            "success": counterfactual.success,
        }
    return refs


def _safe_name(value: str) -> str:
    # Execution ids contain colons; make filename safe but deterministic (Windows-safe).
    return "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in value)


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

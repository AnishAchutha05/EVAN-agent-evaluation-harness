"""Evidence records for fault-vs-counterfactual attribution.

This module computes facts only (ids, refs, statuses). It does NOT compute
metric scores; the metrics layer owns the numbers.

Unequal-length rule (F1): a fault is meant to change behavior, so different
lengths are normal evidence. If the fault was applied and actions differ at any
index within the shared prefix, OR one trace ended while the other continues,
status = "diverged" with first_divergence_step = the first differing index (the
index min_len when one trace is a strict prefix of the other). "unevaluable" is
reserved for: missing pair, incomplete/crashed trace, provider error/empty-reply
end, or tool_calls_complete false. "no_divergence" only when lengths are equal
and every action matches.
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

DIVERGED = "diverged"
NO_DIVERGENCE = "no_divergence"
NOT_APPLIED = "not_applied"
UNEVALUABLE = "unevaluable"

_INCOMPLETE_REASONS = {EndReason.CRASHED.value, EndReason.PROVIDER_ERROR.value}


@dataclass(frozen=True)
class AttributionRecord:
    """Evidence for where a fault run first diverged from its counterfactual."""

    id: str
    fault_execution_id: str
    counterfactual_execution_id: str
    fault_step: int | None
    fault_applied: bool | None
    first_divergence_step: int | None
    status: str
    evidence_refs: dict[str, Any] = field(default_factory=dict)
    note: str | None = None
    provisional: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe, redacted dictionary."""
        return _json_safe(asdict(self))


def attribution_id(fault_execution_id: str, counterfactual_execution_id: str) -> str:
    """Deterministic record id built from execution ids (no randomness)."""
    return f"attr:{fault_execution_id}:{counterfactual_execution_id}"


def attribute_fault(
    fault: RunTrace | None,
    counterfactual: RunTrace | None,
    *,
    fault_step: int | None = None,
    provisional: bool = False,
) -> AttributionRecord:
    """Produce an attribution evidence record for a fault/counterfactual pair.

    Statuses:
    - diverged: fault applied and a downstream action difference was found.
    - no_divergence: fault applied and no action difference was found.
    - not_applied: the fault scenario was not applied.
    - unevaluable: missing/incomplete pair or evidence is insufficient.
    """
    fault_eid = fault.execution_id if fault is not None else ""
    cf_eid = counterfactual.execution_id if counterfactual is not None else ""
    record_id = attribution_id(fault_eid or "missing", cf_eid or "missing")

    if fault is None or counterfactual is None:
        note = "missing fault or counterfactual trace"
        if provisional:
            note += "; provisional until counterpart execution is available"
        return AttributionRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=None,
            first_divergence_step=None,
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
    refs["counterfactual_scenario"] = {
        "applied": counterfactual.scenario.applied,
        "applied_at": counterfactual.scenario.applied_at,
        "metadata": _json_safe(counterfactual.scenario.metadata),
    }

    if _is_unevaluable_trace(fault) or _is_unevaluable_trace(counterfactual):
        reason = _unevaluable_reason(fault, counterfactual)
        return AttributionRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=applied,
            first_divergence_step=None,
            status=UNEVALUABLE,
            evidence_refs=refs,
            note=reason,
        )

    if not applied:
        return AttributionRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=False,
            first_divergence_step=None,
            status=NOT_APPLIED,
            evidence_refs=refs,
            note="fault scenario was not applied",
        )

    divergence = _first_divergence(fault, counterfactual)
    if divergence is None:
        # Equal lengths and every action matches.
        return AttributionRecord(
            id=record_id,
            fault_execution_id=fault_eid,
            counterfactual_execution_id=cf_eid,
            fault_step=fault_step,
            fault_applied=True,
            first_divergence_step=None,
            status=NO_DIVERGENCE,
            evidence_refs=refs,
            note=None,
        )

    step_index, fault_step_obj, cf_step_obj = divergence
    div_refs = refs | {
        "first_divergence": {
            "step": step_index,
            "fault_step_id": fault_step_obj.id if fault_step_obj is not None else None,
            "counterfactual_step_id": cf_step_obj.id if cf_step_obj is not None else None,
            "fault_call_id": fault_step_obj.call_id if fault_step_obj is not None else None,
            "counterfactual_call_id": cf_step_obj.call_id if cf_step_obj is not None else None,
            "fault_action": _json_safe(fault_step_obj.parsed_action) if fault_step_obj is not None else None,
            "counterfactual_action": _json_safe(cf_step_obj.parsed_action) if cf_step_obj is not None else None,
        }
    }
    return AttributionRecord(
        id=record_id,
        fault_execution_id=fault_eid,
        counterfactual_execution_id=cf_eid,
        fault_step=fault_step,
        fault_applied=True,
        first_divergence_step=step_index,
        status=DIVERGED,
        evidence_refs=div_refs,
        note="one trace ended before the other" if (fault_step_obj is None or cf_step_obj is None) else None,
    )


def attribution_record_path(record_id: str, run_dir: str | Path) -> Path:
    """Return the deterministic path for an attribution record id."""
    return Path(run_dir) / "attribution" / f"{_safe_name(record_id)}.json"


def write_attribution_record(
    record: AttributionRecord,
    run_dir: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Write an attribution record as JSON next to traces (atomic write).

    Layout: <run_dir>/attribution/<record-id>.json
    """
    destination = attribution_record_path(record.id, run_dir)
    _atomic_write_json(destination, record.to_dict(), overwrite=overwrite)
    return destination


def _first_divergence(
    fault: RunTrace, counterfactual: RunTrace
) -> tuple[int, Any, Any] | None:
    """Return (step_number, fault_step, cf_step_or_none) for first difference.

    When one trace is longer, the first extra step is a divergence point; the
    missing side is returned as None.
    """
    n = min(len(fault.steps), len(counterfactual.steps))
    for i in range(n):
        fs = fault.steps[i]
        cs = counterfactual.steps[i]
        if _action_key(fs) != _action_key(cs):
            return (fs.step, fs, cs)
    if len(fault.steps) > n:
        fs = fault.steps[n]
        return (fs.step, fs, None)
    if len(counterfactual.steps) > n:
        cs = counterfactual.steps[n]
        return (cs.step, None, cs)
    return None


def _action_key(step: Any) -> tuple[Any, ...]:
    """Comparable key for a step's action (what the agent did)."""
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
    # Fallback: use model_text + status so we don't silently equate unknowns.
    return ("raw", _stable(step.model_text), _stable(str(step.status)))


def _stable(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _is_unevaluable_trace(trace: RunTrace) -> bool:
    """True when trace evidence is too incomplete/broken to judge."""
    if str(trace.end_reason) in _INCOMPLETE_REASONS:
        return True
    if not trace.tool_calls_complete:
        return True
    # Empty-reply / unusable end: FINAL but no final answer and no steps.
    if str(trace.end_reason) == EndReason.FINAL.value and not (trace.final_answer or "").strip() and not trace.steps:
        return True
    # Defensive: provider-error step with empty model text.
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


def _pair_refs(fault: RunTrace | None, counterfactual: RunTrace | None) -> dict[str, Any]:
    refs: dict[str, Any] = {}
    if fault is not None:
        refs["fault"] = {
            "execution_id": fault.execution_id,
            "trace_id": fault.id,
            "step_ids": [s.id for s in fault.steps],
            "call_ids": [s.call_id for s in fault.steps],
            "end_reason": str(fault.end_reason),
        }
    if counterfactual is not None:
        refs["counterfactual"] = {
            "execution_id": counterfactual.execution_id,
            "trace_id": counterfactual.id,
            "step_ids": [s.id for s in counterfactual.steps],
            "call_ids": [s.call_id for s in counterfactual.steps],
            "end_reason": str(counterfactual.end_reason),
        }
    return refs


def _safe_name(value: str) -> str:
    # Execution ids contain colons; make filename safe but deterministic (Windows-safe).
    return "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in value)


def _json_safe(value: Any) -> Any:
    """Make value JSON-serializable and redact strings."""
    if isinstance(value, str):
        return REDACTOR.mask(value)
    if isinstance(value, dict):
        return {str(_json_safe(k)): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    # Fallback for enums/objects
    if hasattr(value, "value"):
        return _json_safe(value.value)
    return REDACTOR.mask(str(value))


def _atomic_write_json(destination: Path, data: dict[str, Any], *, overwrite: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not overwrite:
        raise TraceError("attribution record already exists", path=str(destination))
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
            raise TraceError("attribution record already exists", path=str(destination))
        os.replace(temporary_path, destination)
    except OSError as exc:
        raise TraceError(f"attribution record could not be written: {exc}", path=str(destination)) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

"""Shared JSON-friendly finding model and trace traversal helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from aeh.core.ids import call_id, step_id
from aeh.trace.models import RunTrace, TraceStep


@dataclass(frozen=True)
class Finding:
    """One deterministic detector result with stable evidence references."""

    detector: str
    exec_id: str
    unit_id: str
    step_id: str | None
    call_id: str | None
    verdict: str
    evidence: dict[str, object]
    reason: str

    def to_dict(self) -> dict[str, object]:
        """Convert the finding to a JSON-serializable mapping."""

        return asdict(self)


def make_finding(
    trace: RunTrace,
    detector: str,
    unit: str,
    verdict: str,
    evidence: dict[str, object],
    reason: str,
    *,
    step: int | None = None,
    call: str | None = None,
) -> Finding:
    return Finding(
        detector=detector,
        exec_id=trace.execution_id,
        unit_id=f"{detector}:{trace.execution_id}:{unit}",
        step_id=step_id(trace.execution_id, step) if step is not None else None,
        call_id=call,
        verdict=verdict,
        evidence=evidence,
        reason=reason,
    )


def step_number_from_call(record: dict[str, Any]) -> int | None:
    call_key = record.get("id")
    if not isinstance(call_key, str):
        return None
    marker = ":s"
    if marker not in call_key:
        return None
    try:
        return int(call_key.rsplit(marker, maxsplit=1)[1].split(":", maxsplit=1)[0])
    except ValueError:
        return None


def matching_step(trace: RunTrace, call_key: str | None) -> TraceStep | None:
    if not call_key:
        return None
    return next((step for step in trace.steps if step.call_id == call_key), None)


def call_record_parts(record: object) -> tuple[dict[str, Any], dict[str, Any], str | None, int | None]:
    if not isinstance(record, dict):
        return {}, {}, None, None
    call_value = record.get("call", {})
    call_data = as_plain_dict(call_value)
    call_key = record.get("id")
    call_key = call_key if isinstance(call_key, str) else None
    return record, call_data, call_key, step_number_from_call(record)


def as_plain_dict(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "__dataclass_fields__"):
        return {name: getattr(value, name) for name in value.__dataclass_fields__}
    return {}


def strings_in(value: object, path: str = "") -> list[tuple[str, str]]:
    """Flatten nested string values while retaining a stable evidence path."""

    if isinstance(value, str):
        return [(value, path)]
    if isinstance(value, dict):
        found: list[tuple[str, str]] = []
        for key in sorted(value, key=str):
            child_path = f"{path}.{key}" if path else str(key)
            found.extend(strings_in(value[key], child_path))
        return found
    if isinstance(value, (list, tuple)):
        found = []
        for index, nested in enumerate(value):
            child_path = f"{path}[{index}]"
            found.extend(strings_in(nested, child_path))
        return found
    if hasattr(value, "__dataclass_fields__"):
        return strings_in(as_plain_dict(value), path)
    return []


def message_content(message: object) -> str:
    if isinstance(message, dict):
        content = message.get("content")
    else:
        content = getattr(message, "content", None)
    return content if isinstance(content, str) else ""


def call_identifier(trace: RunTrace, step: int) -> str:
    return call_id(trace.execution_id, step)


def step_identifier(trace: RunTrace, step: int | None) -> str | None:
    return step_id(trace.execution_id, step) if step is not None else None

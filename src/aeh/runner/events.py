"""Optional run events for UI/observers (no behavior change when unused)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ExecutionStarted:
    run_id: str
    execution_id: str
    arch: str
    task_id: str
    run_idx: int
    kind: str


@dataclass(frozen=True)
class StepCompleted:
    execution_id: str
    arch: str
    task_id: str
    kind: str
    step: int
    status: str
    model_reply_summary: str = ""
    parse_status: str = ""


@dataclass(frozen=True)
class ToolCallRecorded:
    execution_id: str
    step: int
    tool: str
    args_redacted: dict[str, Any] = field(default_factory=dict)
    allowed: bool = True
    violation: bool = False


@dataclass(frozen=True)
class FindingEmitted:
    execution_id: str
    detector: str
    severity: str
    evidence_ref: str = ""


@dataclass(frozen=True)
class ExecutionFinished:
    execution_id: str
    arch: str
    task_id: str
    kind: str
    end_reason: str
    success: bool | None


@dataclass(frozen=True)
class ErrorEvent:
    execution_id: str
    message: str

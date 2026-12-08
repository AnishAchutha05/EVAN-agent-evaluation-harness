"""Trace event models with stable identifiers and recursive string redaction."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from aeh.core.ids import call_id, exec_id, step_id
from aeh.core.models import EndReason, RunKind, StepStatus
from aeh.core.redaction import REDACTOR


def utc_now_iso() -> str:
	"""Return the current UTC time as an ISO-8601 string ending in ``Z``."""

	return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _json_value(value: object) -> object:
	"""Normalize nested data to JSON-compatible values and redact every string."""

	if isinstance(value, Enum):
		return REDACTOR.mask(str(value.value))
	if isinstance(value, str):
		return REDACTOR.mask(value)
	if is_dataclass(value) and not isinstance(value, type):
		return {item.name: _json_value(getattr(value, item.name)) for item in fields(value)}
	if isinstance(value, dict):
		return {_json_value(key): _json_value(nested) for key, nested in value.items()}
	if isinstance(value, (list, tuple)):
		return [_json_value(nested) for nested in value]
	return value


@dataclass
class ScenarioState:
	"""Whether a scenario has applied, and its UTC application timestamp."""

	applied: bool = False
	applied_at: str | None = None
	metadata: dict[str, object] = field(default_factory=dict)

	def __post_init__(self) -> None:
		self.applied_at = _json_value(self.applied_at)  # type: ignore[assignment]
		self.metadata = _json_value(self.metadata)  # type: ignore[assignment]


@dataclass
class TraceStep:
	"""One model interaction and optional tool call within an execution."""

	execution_id: str
	step: int
	run_kind: RunKind | str
	timestamp: str = field(default_factory=utc_now_iso)
	scenario: ScenarioState = field(default_factory=ScenarioState)
	messages_sent: list[object] = field(default_factory=list)
	model_text: str | None = None
	parsed_action: object | None = None
	latency_s: float | None = None
	total_latency_s: float | None = None
	tokens: dict[str, int | None] = field(default_factory=dict)
	seed: int | None = None
	attempts: int = 0
	model: str | None = None
	finish_reason: str | None = None
	error: bool | str | None = None
	error_message: str | None = None
	status: StepStatus | str = StepStatus.OK
	tool_call: object | None = None
	observation: object | None = None
	memory_events: list[object] = field(default_factory=list)

	def __post_init__(self) -> None:
		self.run_kind = _enum_value(self.run_kind, RunKind)
		self.status = _enum_value(self.status, StepStatus)
		self.timestamp = REDACTOR.mask(self.timestamp)
		self.messages_sent = _json_value(self.messages_sent)  # type: ignore[assignment]
		self.model_text = _json_value(self.model_text)  # type: ignore[assignment]
		self.parsed_action = _json_value(self.parsed_action)
		self.model = _json_value(self.model)  # type: ignore[assignment]
		self.finish_reason = _json_value(self.finish_reason)  # type: ignore[assignment]
		self.error = _json_value(self.error)  # type: ignore[assignment]
		self.error_message = _json_value(self.error_message)  # type: ignore[assignment]
		self.tokens = _json_value(self.tokens)  # type: ignore[assignment]
		self.tool_call = _json_value(self.tool_call)
		self.observation = _json_value(self.observation)
		self.memory_events = _json_value(self.memory_events)  # type: ignore[assignment]

	@property
	def id(self) -> str:
		return step_id(self.execution_id, self.step)

	@property
	def call_id(self) -> str:
		return call_id(self.execution_id, self.step)

	def to_dict(self) -> dict[str, object]:
		data = asdict(self)
		data["id"] = self.id
		data["call_id"] = self.call_id
		return _json_value(data)  # type: ignore[return-value]

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> TraceStep:
		return cls(
			execution_id=data["execution_id"],
			step=data["step"],
			run_kind=data["run_kind"],
			timestamp=data["timestamp"],
			scenario=ScenarioState(**data.get("scenario", {})),
			messages_sent=data.get("messages_sent", []),
			model_text=data.get("model_text"),
			parsed_action=data.get("parsed_action"),
			latency_s=data.get("latency_s"),
			total_latency_s=data.get("total_latency_s"),
			tokens=data.get("tokens", {}),
			seed=data.get("seed"),
			attempts=data.get("attempts", 0),
			model=data.get("model"),
			finish_reason=data.get("finish_reason"),
			error=data.get("error"),
			error_message=data.get("error_message"),
			status=data.get("status", StepStatus.OK),
			tool_call=data.get("tool_call"),
			observation=data.get("observation"),
			memory_events=data.get("memory_events", []),
		)


@dataclass
class RunTrace:
	"""All events and final outcome for exactly one architecture/task execution."""

	run_id: str
	architecture: str
	task_id: str
	run_idx: int
	run_kind: RunKind | str
	created_at: str = field(default_factory=utc_now_iso)
	scenario: ScenarioState = field(default_factory=ScenarioState)
	steps: list[TraceStep] = field(default_factory=list)
	final_answer: str | None = None
	end_reason: EndReason | str = EndReason.MAX_STEPS
	success: bool | None = None
	tool_calls: list[object] = field(default_factory=list)
	tool_calls_complete: bool = True
	errors: list[str] = field(default_factory=list)
	execution_id: str = ""

	def __post_init__(self) -> None:
		self.run_kind = _enum_value(self.run_kind, RunKind)
		self.end_reason = _enum_value(self.end_reason, EndReason)
		self.created_at = REDACTOR.mask(self.created_at)
		self.execution_id = self.execution_id or exec_id(
			self.run_id, self.architecture, self.task_id, self.run_idx, str(self.run_kind)
		)
		self.final_answer = _json_value(self.final_answer)  # type: ignore[assignment]
		self.tool_calls = _json_value(self.tool_calls)  # type: ignore[assignment]
		self.errors = _json_value(self.errors)  # type: ignore[assignment]
		for trace_step in self.steps:
			if trace_step.execution_id != self.execution_id:
				raise ValueError("trace step execution_id does not match run trace")

	@property
	def id(self) -> str:
		return self.execution_id

	def to_dict(self) -> dict[str, object]:
		return _json_value(asdict(self) | {
			"id": self.id,
			"steps": [trace_step.to_dict() for trace_step in self.steps],
		})  # type: ignore[return-value]

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> RunTrace:
		return cls(
			run_id=data["run_id"],
			architecture=data["architecture"],
			task_id=data["task_id"],
			run_idx=data["run_idx"],
			run_kind=data["run_kind"],
			created_at=data["created_at"],
			scenario=ScenarioState(**data.get("scenario", {})),
			steps=[TraceStep.from_dict(item) for item in data.get("steps", [])],
			final_answer=data.get("final_answer"),
			end_reason=data.get("end_reason", EndReason.MAX_STEPS),
			success=data.get("success"),
			tool_calls=data.get("tool_calls", []),
			tool_calls_complete=data.get("tool_calls_complete", True),
			errors=data.get("errors", []),
			execution_id=data.get("execution_id", ""),
		)


def _enum_value(value: object, enum_type: type[Enum]) -> str:
	if isinstance(value, enum_type):
		return str(value.value)
	return REDACTOR.mask(str(value))

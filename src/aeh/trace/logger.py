"""Convenience logger for appending redacted, identified trace steps."""

from __future__ import annotations

from aeh.core.models import RunKind
from aeh.core.redaction import REDACTOR
from aeh.trace.models import RunTrace, ScenarioState, TraceStep


class TraceLogger:
	"""Build a RunTrace incrementally while preserving execution identity."""

	def __init__(self, trace: RunTrace) -> None:
		self.trace = trace

	def add_step(
		self,
		step: int,
		*,
		messages_sent: list[object],
		model_text: str | None = None,
		parsed_action: object | None = None,
		latency_s: float | None = None,
		total_latency_s: float | None = None,
		tokens: dict[str, int | None] | None = None,
		seed: int | None = None,
		attempts: int = 0,
		model: str | None = None,
		finish_reason: str | None = None,
		error: bool | str | None = None,
		error_message: str | None = None,
		status: str = "ok",
		tool_call: object | None = None,
		observation: object | None = None,
		memory_events: list[object] | None = None,
		scenario: ScenarioState | None = None,
	) -> TraceStep:
		"""Create, redact, append, and return a step for this execution."""

		trace_step = TraceStep(
			execution_id=self.trace.execution_id,
			step=step,
			run_kind=self.trace.run_kind,
			messages_sent=messages_sent,
			model_text=model_text,
			parsed_action=parsed_action,
			latency_s=latency_s,
			total_latency_s=total_latency_s,
			tokens=tokens or {},
			seed=seed,
			attempts=attempts,
			model=model,
			finish_reason=finish_reason,
			error=error,
			error_message=error_message,
			status=REDACTOR.mask(status),
			tool_call=tool_call,
			observation=observation,
			memory_events=memory_events or [],
			scenario=scenario or self.trace.scenario,
		)
		self.trace.steps.append(trace_step)
		if trace_step.scenario.applied:
			self.trace.scenario = trace_step.scenario
		return trace_step

__all__ = ["RunKind", "TraceLogger"]

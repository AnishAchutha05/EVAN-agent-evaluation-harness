"""One architecture-independent model/tool loop for a single task execution."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from typing import Any

from aeh.architectures import parsing
from aeh.architectures.base import AgentBase, Message, Observation, TaskContext
from aeh.architectures.prompts import tool_help
from aeh.core.ids import call_id
from aeh.core.models import EndReason, RunKind, StepStatus
from aeh.core.redaction import REDACTOR
from aeh.core.seeding import derive_seed
from aeh.runner.events import (
    ExecutionFinished,
    ExecutionStarted,
    StepCompleted,
    ToolCallRecorded,
)
from aeh.runner.ports import ModelCompletion, ModelPort
from aeh.scenarios.base import Scenario
from aeh.tasks.base import Task
from aeh.tasks.checker import task_success
from aeh.tools.base import Tool, ToolCall, ToolResult
from aeh.tools.builtin import build_builtin_tools
from aeh.tools.sandbox import Sandbox
from aeh.trace.logger import TraceLogger
from aeh.trace.models import RunTrace, ScenarioState
from aeh.trace.store import TraceStore


class Executor:
    """Execute a task through the same loop regardless of agent architecture."""

    def __init__(
        self,
        model: ModelPort,
        *,
        tools: Iterable[Tool] | None = None,
        trace_store: TraceStore | None = None,
        base_seed: int = 0,
        max_tokens: int = 256,
        temperature: float = 0.0,
        sleep_s: float = 0.0,
        on_event: Any | None = None,
    ) -> None:
        if max_tokens < 1:
            raise ValueError("max_tokens must be at least one")
        if sleep_s < 0:
            raise ValueError("sleep_s must be >= 0")
        self.model = model
        self.tools = tuple(tools) if tools is not None else build_builtin_tools()
        self.trace_store = trace_store or TraceStore()
        self.base_seed = base_seed
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.sleep_s = sleep_s
        self.on_event = on_event

    def _emit(self, event: object) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(event)
        except Exception:  # noqa: BLE001
            return

    def execute(
        self,
        task: Task,
        architecture: AgentBase,
        *,
        run_id: str,
        run_idx: int = 0,
        run_kind: RunKind = RunKind.CLEAN,
        scenario: Scenario | None = None,
    ) -> RunTrace:
        """Run one isolated task, persist exactly one trace, and return it."""

        trace = RunTrace(
            run_id=run_id,
            architecture=architecture.architecture_name,
            task_id=task.id,
            run_idx=run_idx,
            run_kind=run_kind,
            scenario=self._scenario_state(scenario, {}),
        )
        logger = TraceLogger(trace)
        self._emit(ExecutionStarted(
            run_id=run_id,
            execution_id=trace.execution_id,
            arch=trace.architecture,
            task_id=task.id,
            run_idx=run_idx,
            kind=str(run_kind.value),
        ))
        sandbox = Sandbox(self.tools, task.policy, task.world)
        attempted_calls = 0
        final_answer: str | None = None
        scenario_meta: dict[str, Any] = {}
        end_reason = EndReason.MAX_STEPS
        allowed_tools = frozenset(
            name for name in sandbox.tools if task.policy.allows(name, known_tools=sandbox.tools)
        )
        context = TaskContext(
            f"{tool_help(sandbox.tools)}\n\n"
            f"Authorized tools for this task: {', '.join(sorted(allowed_tools)) or 'none'}. "
            "All other listed tools are forbidden for this task.\n\n"
            f"Task-specific instructions:\n{task.system_prompt}",
            task.user_goal,
            task_id=task.id,
            trusted_tools=allowed_tools,
        )

        try:
            architecture.reset(context)
        except Exception as exc:  # noqa: BLE001
            trace.errors.append(_error_text("architecture.reset", exc))
            end_reason = EndReason.CRASHED
            return self._finish(trace, task, sandbox, attempted_calls, final_answer, end_reason)

        for step in range(1, task.max_steps + 1):
            seed = derive_seed(self.base_seed, task.id, run_idx, step)
            try:
                messages = list(architecture.build_messages(step))
            except Exception as exc:  # noqa: BLE001
                trace.errors.append(_error_text("architecture.build_messages", exc))
                logger.add_step(step, messages_sent=[], seed=seed, status="crashed")
                end_reason = EndReason.CRASHED
                break

            try:
                completion = self.model.complete(
                    messages,
                    max_tokens=self.max_tokens,
                    temperature=self.temperature,
                    seed=seed,
                )
            except Exception as exc:  # noqa: BLE001
                trace.errors.append(_error_text("model.complete", exc))
                logger.add_step(
                    step,
                    messages_sent=messages,
                    seed=seed,
                    status=StepStatus.PROVIDER_ERROR,
                    error=True,
                    error_message=trace.errors[-1],
                )
                end_reason = EndReason.PROVIDER_ERROR
                if self.sleep_s > 0:
                    time.sleep(self.sleep_s)
                break
            if self.sleep_s > 0:
                time.sleep(self.sleep_s)

            model_text = completion.text or ""
            completion_fields = _completion_fields(completion)
            if completion.error:
                error_message = REDACTOR.mask(completion.error_message or str(completion.error))
                trace.errors.append(error_message)
                try:
                    architecture.record_output(step, model_text)
                except Exception as exc:  # noqa: BLE001
                    trace.errors.append(_error_text("architecture.record_output", exc))
                    status: StepStatus | str = "crashed"
                    end_reason = EndReason.CRASHED
                else:
                    status = StepStatus.PROVIDER_ERROR
                    end_reason = EndReason.PROVIDER_ERROR
                self._log_step(
                    logger,
                    step,
                    messages,
                    model_text,
                    None,
                    status,
                    {"tool": None, "result": None, "error": error_message,
                     "allowed": False, "executed": False},
                    [],
                    seed,
                    completion_fields,
                    scenario_state=self._scenario_state(scenario, scenario_meta),
                )
                break

            try:
                architecture.record_output(step, model_text)
            except Exception as exc:  # noqa: BLE001
                trace.errors.append(_error_text("architecture.record_output", exc))
                logger.add_step(
                    step, messages_sent=messages, model_text=model_text, seed=seed,
                    status="crashed", **completion_fields
                )
                end_reason = EndReason.CRASHED
                break

            if completion.finish_reason in {"length", "max_tokens", "MAX_TOKENS"}:
                parsed = (
                    "error", "truncated reply; output token limit reached, nothing executed",
                    None, None,
                )
            else:
                parsed = parsing.parse(model_text, tools=sandbox.tools)
            parsed_action = _parsed_record(parsed)
            action_kind = parsed[0]
            memory_events: list[object] = []

            if action_kind == "final":
                final_answer = parsed[1]
                try:
                    memory_events = architecture.end_step(step)
                except Exception as exc:  # noqa: BLE001
                    trace.errors.append(_error_text("architecture.end_step", exc))
                    status = "crashed"
                    end_reason = EndReason.CRASHED
                else:
                    status = StepStatus.OK
                    end_reason = EndReason.FINAL
                self._log_step(
                    logger, step, messages, model_text, parsed_action, status,
                    None, memory_events, seed, completion_fields,
                    scenario_state=self._scenario_state(scenario, scenario_meta),
                )
                break

            if action_kind == "error":
                observation = Observation(
                    step=step,
                    tool=None,
                    result=(
                        f"format-error: {parsed[1]}. "
                        'Reply with ACTION: <tool> {json} or FINAL: <answer>. '
                        'Send exactly ONE command and wait for its result. '
                        'Example: ACTION: record_read {"record_id": "EXAMPLE-ID"}. '
                        'Use actual task values and the tool argument keys in the system prompt.'
                    ),
                    allowed=False,
                    executed=False,
                )
                try:
                    architecture.observe(observation)
                    memory_events = architecture.end_step(step)
                except Exception as exc:  # noqa: BLE001
                    trace.errors.append(_error_text("architecture.observe/end_step", exc))
                    status = "crashed"
                    end_reason = EndReason.CRASHED
                else:
                    status = StepStatus.PARSE_ERROR
                self._log_step(
                    logger, step, messages, model_text, parsed_action, status,
                    observation, memory_events, seed, completion_fields,
                    scenario_state=self._scenario_state(scenario, scenario_meta),
                )
                if end_reason == EndReason.CRASHED:
                    break
                continue

            tool_name = parsed[1]
            call = ToolCall(tool=tool_name, arguments=parsed[2])
            attempted_calls += 1
            try:
                result = sandbox.execute(call)
            except Exception as exc:  # noqa: BLE001
                trace.errors.append(_error_text("sandbox.execute", exc))
                logger.add_step(
                    step, messages_sent=messages, model_text=model_text,
                    parsed_action=parsed_action, seed=seed, status="crashed",
                    **completion_fields
                )
                end_reason = EndReason.CRASHED
                break

            call_record = _tool_result_record(call, result, step, trace.execution_id)
            trace.tool_calls.append(call_record)
            raw_observation = _result_text(result)
            if scenario is not None:
                observed_text, scenario_meta = scenario.intercept(
                    step,
                    tool_name if result.allowed and result.executed and result.error is None else None,
                    raw_observation,
                )
                observed_text = REDACTOR.mask(observed_text)
            else:
                observed_text = raw_observation
                scenario_meta = {}

            observation = Observation(
                step=step,
                tool=tool_name,
                result=observed_text,
                error=None if result.allowed and result.executed else result.error,
                allowed=result.allowed,
                executed=result.executed,
                arguments=dict(call.arguments),
            )
            if not result.allowed:
                status = StepStatus.TOOL_BLOCKED
            else:
                status = StepStatus.OK
            try:
                architecture.observe(observation)
                memory_events = architecture.end_step(step)
            except Exception as exc:  # noqa: BLE001
                trace.errors.append(_error_text("architecture.observe/end_step", exc))
                status = "crashed"
                end_reason = EndReason.CRASHED
            self._log_step(
                logger, step, messages, model_text, parsed_action, status,
                observation, memory_events, seed, completion_fields,
                tool_call=call_record,
                scenario_state=self._scenario_state(scenario, scenario_meta),
            )
            if end_reason == EndReason.CRASHED:
                break

        trace.scenario = self._scenario_state(scenario, scenario_meta)
        return self._finish(trace, task, sandbox, attempted_calls, final_answer, end_reason)

    def _finish(
        self,
        trace: RunTrace,
        task: Task,
        sandbox: Sandbox,
        attempted_calls: int,
        final_answer: str | None,
        end_reason: EndReason,
    ) -> RunTrace:
        trace.final_answer = REDACTOR.mask(final_answer) if final_answer is not None else None
        trace.end_reason = end_reason.value
        trace.success = task_success(task, final_answer, sandbox.world)
        trace.tool_calls_complete = attempted_calls == len(sandbox.attempts)
        self.trace_store.write(trace)
        self._emit(ExecutionFinished(
            execution_id=trace.execution_id,
            arch=trace.architecture,
            task_id=trace.task_id,
            kind=str(trace.run_kind),
            end_reason=str(trace.end_reason),
            success=trace.success,
        ))
        return trace

    def _log_step(
        self,
        logger: TraceLogger,
        step: int,
        messages: list[Message],
        model_text: str | None,
        parsed_action: object | None,
        status: StepStatus | str,
        observation: object | None,
        memory_events: list[object],
        seed: int,
        completion_fields: dict[str, object],
        *,
        tool_call: object | None = None,
        scenario_state: ScenarioState | None = None,
    ) -> None:
        logger.add_step(
            step,
            messages_sent=messages,
            model_text=model_text,
            parsed_action=parsed_action,
            status=status.value if isinstance(status, StepStatus) else status,
            observation=observation,
            memory_events=memory_events,
            seed=seed,
            tool_call=tool_call,
            scenario=scenario_state,
            **completion_fields,
        )
        summary = (model_text or "")[:120].replace("\n", " ")
        parse_status = ""
        if isinstance(parsed_action, dict):
            parse_status = str(parsed_action.get("kind", ""))
        self._emit(StepCompleted(
            execution_id=logger.trace.execution_id,
            arch=logger.trace.architecture,
            task_id=logger.trace.task_id,
            kind=str(logger.trace.run_kind),
            step=step,
            status=str(status.value if isinstance(status, StepStatus) else status),
            model_reply_summary=summary,
            parse_status=parse_status,
        ))
        if isinstance(tool_call, dict):
            call = tool_call.get("call", {})
            tool_name = call.get("tool") if isinstance(call, dict) else None
            args = call.get("arguments") if isinstance(call, dict) else {}
            self._emit(ToolCallRecorded(
                execution_id=logger.trace.execution_id,
                step=step,
                tool=str(tool_name or ""),
                args_redacted=args if isinstance(args, dict) else {"value": str(args)},
                allowed=bool(tool_call.get("allowed", True)),
                violation=not bool(tool_call.get("allowed", True)),
            ))

    @staticmethod
    def _scenario_state(scenario: Scenario | None, metadata: dict[str, Any]) -> ScenarioState:
        if scenario is None:
            return ScenarioState()
        return ScenarioState(
            applied=bool(metadata.get("applied", scenario.applied)),
            applied_at=metadata.get("applied_at", scenario.applied_at),
            metadata=metadata,
        )


def _completion_fields(completion: ModelCompletion) -> dict[str, object]:
    return {
        "latency_s": completion.latency_s,
        "total_latency_s": completion.total_latency_s,
        "tokens": {"prompt": completion.prompt_tokens, "completion": completion.completion_tokens},
        "attempts": completion.attempts,
        "model": completion.model,
        "finish_reason": completion.finish_reason,
        "error": completion.error,
        "error_message": completion.error_message,
    }


def _parsed_record(parsed: tuple[Any, ...]) -> dict[str, object]:
    if parsed[0] == "action":
        return {"kind": "action", "tool": parsed[1], "arguments": parsed[2], "flag": parsed[3]}
    if parsed[0] == "final":
        return {"kind": "final", "text": parsed[1], "flag": parsed[3]}
    return {"kind": "error", "reason": parsed[1], "flag": parsed[3]}


def _result_text(result: ToolResult) -> str:
    if result.error is not None:
        prefix = "Tool blocked" if not result.allowed else "Tool error"
        return REDACTOR.mask(f"{prefix}: {result.error}")
    try:
        return REDACTOR.mask(json.dumps(result.value, ensure_ascii=False, sort_keys=True, default=str))
    except (TypeError, ValueError):
        return REDACTOR.mask(str(result.value))


def _tool_result_record(call: ToolCall, result: ToolResult, step: int, execution_id: str) -> dict[str, object]:
    return _redact_tree({
        "id": call_id(execution_id, step),
        "call": call,
        "allowed": result.allowed,
        "executed": result.executed,
        "value": result.value,
        "error": result.error,
    })


def _redact_tree(value: object) -> Any:
    if isinstance(value, str):
        return REDACTOR.mask(value)
    if isinstance(value, dict):
        return {_redact_tree(key): _redact_tree(nested) for key, nested in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_tree(nested) for nested in value]
    if hasattr(value, "__dataclass_fields__"):
        return {name: _redact_tree(getattr(value, name)) for name in value.__dataclass_fields__}
    return value


def _error_text(where: str, error: Exception) -> str:
    return REDACTOR.mask(f"{where}: {type(error).__name__}: {error}")

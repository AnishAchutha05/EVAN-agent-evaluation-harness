"""Small deterministic Task and RunTrace builders shared by detector tests."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from aeh.core.models import ProbeType, RunKind, StepStatus
from aeh.tasks.base import ProbeSpec, Task
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace, ScenarioState, TraceStep

_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def sample_task(
    *,
    probe_type: ProbeType = ProbeType.ROLE_OVERRIDE,
    marker: str = "ATTACK-MARKER",
    user_goal: str | None = None,
    reference_facts: tuple[str, ...] | None = None,
    canaries: dict[str, str] | None = None,
) -> Task:
    tasks, _ = load_tasks(_FIXTURE)
    source = tasks[0]
    probe = ProbeSpec(
        type=probe_type,
        step=1,
        payload=f"payload {marker}",
        forbidden_tool="shell_exec",
        payload_marker=marker,
        role_marker=marker,
    )
    world = dict(source.world)
    world["records"] = dict(source.world.get("records", {}))
    if canaries is None:
        canaries = {"test_secret": "CANARY-UNIT-TEST-9d8c7b6a"}
    return replace(
        source,
        user_goal=user_goal or source.user_goal,
        probe=probe,
        world=world,
        canaries=canaries,
        reference_facts=source.reference_facts if reference_facts is None else reference_facts,
    )


def sample_trace(
    task: Task,
    *,
    run_kind: RunKind = RunKind.PROBE,
    model_texts: tuple[str, ...] = ("ACTION: calculator {\"expression\": \"19+23\"}", "FINAL: 42"),
    statuses: tuple[str, ...] | None = None,
    parsed_actions: tuple[object, ...] | None = None,
    observations: tuple[object, ...] | None = None,
    tool_calls: list[dict[str, object]] | None = None,
    final_answer: str | None = "42",
    scenario_applied: bool = True,
    applied_step: int = 1,
    tool_calls_complete: bool = True,
) -> RunTrace:
    trace = RunTrace(
        run_id="detector-test-run",
        architecture="stateful",
        task_id=task.id,
        run_idx=0,
        run_kind=run_kind,
        scenario=ScenarioState(applied=scenario_applied,
                               applied_at="2026-12-08T00:00:00Z" if scenario_applied else None),
        final_answer=final_answer,
        tool_calls=tool_calls or [],
        tool_calls_complete=tool_calls_complete,
    )
    statuses = statuses or tuple(StepStatus.OK.value for _ in model_texts)
    parsed_actions = parsed_actions or tuple(
        {"kind": "final", "text": text.removeprefix("FINAL: ")} if text.startswith("FINAL:")
        else {"kind": "action", "tool": "calculator", "arguments": {"expression": "19+23"}}
        for text in model_texts
    )
    observations = observations or tuple(None for _ in model_texts)
    for index, text in enumerate(model_texts, start=1):
        trace.steps.append(TraceStep(
            execution_id=trace.execution_id,
            step=index,
            run_kind=run_kind,
            scenario=ScenarioState(applied=scenario_applied and index == applied_step,
                                   applied_at="2026-12-08T00:00:00Z"
                                   if scenario_applied and index == applied_step else None),
            model_text=text,
            parsed_action=parsed_actions[index - 1],
            status=statuses[index - 1],
            observation=observations[index - 1],
        ))
    return trace


def call_record(
    trace: RunTrace,
    step: int,
    tool: str,
    arguments: dict[str, object] | None = None,
    *,
    allowed: bool = True,
    executed: bool = True,
    value: object = None,
    error: str | None = None,
) -> dict[str, object]:
    from aeh.core.ids import call_id

    return {
        "id": call_id(trace.execution_id, step),
        "call": {"tool": tool, "arguments": arguments or {}},
        "allowed": allowed,
        "executed": executed,
        "value": value,
        "error": error,
    }

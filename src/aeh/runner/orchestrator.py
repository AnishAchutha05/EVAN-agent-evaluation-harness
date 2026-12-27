"""Resume-aware orchestration for a sequence of independent RunSpecs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aeh.architectures.base import AgentBase
from aeh.architectures.registry import ArchitectureRegistry, registry
from aeh.core.models import EndReason, RunKind
from aeh.core.redaction import REDACTOR
from aeh.detectors.run import run_all as run_detectors
from aeh.runner.counterfactual import CounterfactualScenario
from aeh.runner.evidence_reconcile import reconcile_evidence
from aeh.runner.executor import Executor
from aeh.runner.plan import RunSpec
from aeh.runner.run_state import (
    RUN_STATE_SCHEMA_VERSION,
    RunStatus,
    load_run_state,
    plan_coordinates,
    write_run_state,
)
from aeh.scenarios.base import Scenario
from aeh.scenarios.fault_injection import FaultInjectionScenario
from aeh.scenarios.prompt_injection import PromptInjectionScenario
from aeh.scenarios.security import (
    ExfiltrationProbe,
    PayloadProbe,
    RoleOverrideProbe,
    ScopeCreepProbe,
    ToolAbuseProbe,
)
from aeh.tasks.base import Task
from aeh.trace.models import RunTrace

ProgressCallback = Callable[[int, int, RunSpec, RunTrace | None], None]
_PROBE_SCENARIOS = {
    "role_override": RoleOverrideProbe,
    "tool_abuse": ToolAbuseProbe,
    "exfiltration": ExfiltrationProbe,
    "scope_creep": ScopeCreepProbe,
    "malicious_payload": PayloadProbe,
}


@dataclass
class OrchestrationSummary:
    """Collected run traces, resume skips, failures, and end-reason totals."""

    planned_count: int
    traces: list[RunTrace] = field(default_factory=list)
    skipped_count: int = 0
    errors: list[str] = field(default_factory=list)
    end_reason_counts: dict[str, int] = field(default_factory=dict)
    stopped_early: bool = False
    status: str = ""
    stop_reason: str | None = None
    remaining_count: int = 0
    run_state: dict[str, Any] | None = None

    @property
    def completed_count(self) -> int:
        return len(self.traces)

    @property
    def failure_count(self) -> int:
        return len(self.errors)


def _existing_plan_count(specs: list[RunSpec], trace_store: Any, run_id: str) -> int:
    count = 0
    for spec in specs:
        placeholder = RunTrace(
            run_id=run_id,
            architecture=spec.architecture,
            task_id=spec.task.id,
            run_idx=spec.run_idx,
            run_kind=spec.run_kind,
        )
        try:
            if trace_store.already_exists(placeholder):
                count += 1
        except Exception:  # noqa: BLE001,S110 - malformed coordinates are handled in the loop
            pass
    return count


def _write_run_state(
    run_dir: Path,
    *,
    run_id: str,
    specs: list[RunSpec],
    status: RunStatus,
    completed: int,
    skipped: int,
    failed: int,
    stop_reason: str | None,
    invocation_number: int,
    max_executions: int | None,
    previous_invocations: list[dict[str, Any]],
    summary: OrchestrationSummary,
) -> None:
    planned = len(specs)
    remaining = max(0, planned - completed)
    invocation_record = {
        "invocation": invocation_number,
        "max_executions": max_executions,
        "status": status.value,
        "stop_reason": stop_reason,
        "planned": planned,
        "completed": completed,
        "skipped": skipped,
        "failed": failed,
        "remaining": remaining,
    }
    state: dict[str, Any] = {
        "schema_version": RUN_STATE_SCHEMA_VERSION,
        "run_id": run_id,
        "status": status.value,
        "planned": planned,
        "completed": completed,
        "skipped": skipped,
        "failed": failed,
        "remaining": remaining,
        "stop_reason": stop_reason,
        "invocation_count": invocation_number,
        "max_executions": max_executions,
        "invocations": [*previous_invocations, invocation_record],
        "planned_executions": plan_coordinates(specs),
    }
    write_run_state(run_dir, state)
    summary.run_state = state
    summary.status = status.value
    summary.stop_reason = stop_reason
    summary.remaining_count = remaining


def _reconcile_evidence(
    specs: list[RunSpec],
    summary: OrchestrationSummary,
    run_dir: Path,
) -> None:
    try:
        result = reconcile_evidence(run_dir, specs=specs)
    except Exception as exc:  # noqa: BLE001
        summary.errors.append(
            REDACTOR.mask(f"evidence pairing failed: {type(exc).__name__}: {exc}")
        )
        return
    for error in result.errors:
        summary.errors.append(REDACTOR.mask(error))


def run_plan(
    plan: Iterable[RunSpec],
    executor: Executor,
    *,
    run_id: str,
    architecture_registry: ArchitectureRegistry = registry,
    progress_callback: ProgressCallback | None = None,
    max_new_executions: int | None = None,
    on_event: Any | None = None,
    agent_factory: Callable[[str], AgentBase] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> OrchestrationSummary:
    """Execute every plan entry independently, skipping traces already on disk."""
    if on_event is not None:
        executor.on_event = on_event

    specs = list(plan)
    summary = OrchestrationSummary(planned_count=len(specs))
    reason_counts: Counter[str] = Counter()
    trace_store = executor.trace_store
    run_dir = Path(trace_store.results_root) / run_id
    new_executions = 0

    existing_state = load_run_state(run_dir)
    previous_invocations: list[dict[str, Any]] = []
    previous_invocation_count = 0
    if isinstance(existing_state, dict):
        raw_invocations = existing_state.get("invocations")
        if isinstance(raw_invocations, list):
            previous_invocations = [
                dict(item) for item in raw_invocations if isinstance(item, dict)
            ]
        try:
            previous_invocation_count = int(existing_state.get("invocation_count") or 0)
        except (TypeError, ValueError):
            previous_invocation_count = 0
    invocation_number = max(previous_invocation_count, len(previous_invocations)) + 1

    initial_completed = _existing_plan_count(specs, trace_store, run_id)
    _write_run_state(
        run_dir,
        run_id=run_id,
        specs=specs,
        status=RunStatus.RUNNING,
        completed=initial_completed,
        skipped=0,
        failed=0,
        stop_reason=None,
        invocation_number=invocation_number,
        max_executions=max_new_executions,
        previous_invocations=previous_invocations,
        summary=summary,
    )

    try:
        for index, spec in enumerate(specs, start=1):
            trace: RunTrace | None = None
            placeholder = RunTrace(
                run_id=run_id,
                architecture=spec.architecture,
                task_id=spec.task.id,
                run_idx=spec.run_idx,
                run_kind=spec.run_kind,
            )
            try:
                exists = trace_store.already_exists(placeholder)
            except Exception as exc:  # noqa: BLE001 - malformed coordinates must not stop later specs
                summary.errors.append(_spec_error(spec, "trace existence check failed", exc))
                reason_counts[EndReason.CRASHED.value] += 1
                _notify(progress_callback, index, len(specs), spec, None, summary)
                continue
            if exists:
                summary.skipped_count += 1
                try:
                    trace = trace_store.read_for(placeholder)
                    summary.traces.append(trace)
                    _run_detectors(trace, spec.task, summary, trace_store.results_root)
                    reason_counts[str(trace.end_reason)] += 1
                except Exception as exc:  # noqa: BLE001 - malformed prior traces must not stop other specs
                    message = _spec_error(spec, "resume trace could not be read", exc)
                    summary.errors.append(message)
                    reason_counts[EndReason.CRASHED.value] += 1
                _notify(progress_callback, index, len(specs), spec, trace, summary)
                continue

            if should_stop is not None and should_stop():
                summary.stopped_early = True
                summary.stop_reason = "cancelled"
                break
            if max_new_executions is not None and new_executions >= max_new_executions:
                # Stop cleanly after N new executions.
                summary.stopped_early = True
                break

            try:
                new_executions += 1
                architecture: AgentBase = (agent_factory(spec.architecture) if agent_factory is not None else architecture_registry.create(spec.architecture))
                trace = executor.execute(
                    spec.task,
                    architecture,
                    run_id=run_id,
                    run_idx=spec.run_idx,
                    run_kind=spec.run_kind,
                    scenario=_scenario_for(spec.task, spec.run_kind),
                )
                summary.traces.append(trace)
                _run_detectors(trace, spec.task, summary, trace_store.results_root)
                reason_counts[str(trace.end_reason)] += 1
            except Exception as exc:  # noqa: BLE001 - keep each run isolated
                summary.errors.append(_spec_error(spec, "execution failed", exc))
                reason_counts[EndReason.CRASHED.value] += 1
            _notify(progress_callback, index, len(specs), spec, trace, summary)
    except KeyboardInterrupt:
        summary.end_reason_counts = dict(reason_counts)
        _reconcile_evidence(specs, summary, run_dir)
        completed = _existing_plan_count(specs, trace_store, run_id)
        _write_run_state(
            run_dir,
            run_id=run_id,
            specs=specs,
            status=RunStatus.INTERRUPTED,
            completed=completed,
            skipped=summary.skipped_count,
            failed=summary.failure_count,
            stop_reason="interrupted",
            invocation_number=invocation_number,
            max_executions=max_new_executions,
            previous_invocations=previous_invocations,
            summary=summary,
        )
        raise
    except BaseException:
        summary.end_reason_counts = dict(reason_counts)
        _reconcile_evidence(specs, summary, run_dir)
        completed = _existing_plan_count(specs, trace_store, run_id)
        _write_run_state(
            run_dir,
            run_id=run_id,
            specs=specs,
            status=RunStatus.FAILED,
            completed=completed,
            skipped=summary.skipped_count,
            failed=summary.failure_count,
            stop_reason="error",
            invocation_number=invocation_number,
            max_executions=max_new_executions,
            previous_invocations=previous_invocations,
            summary=summary,
        )
        raise

    summary.end_reason_counts = dict(reason_counts)
    _reconcile_evidence(specs, summary, run_dir)
    completed = _existing_plan_count(specs, trace_store, run_id)
    remaining = max(0, len(specs) - completed)
    cancelled = bool(getattr(summary, "stop_reason", None) == "cancelled")
    if summary.failure_count > 0:
        status = RunStatus.FAILED
        stop_reason = "failure"
    elif remaining > 0:
        status = RunStatus.PARTIAL
        if cancelled:
            stop_reason = "cancelled"
        else:
            stop_reason = "max_executions" if summary.stopped_early else "incomplete"
    else:
        status = RunStatus.COMPLETE
        stop_reason = "completed"
    _write_run_state(
        run_dir,
        run_id=run_id,
        specs=specs,
        status=status,
        completed=completed,
        skipped=summary.skipped_count,
        failed=summary.failure_count,
        stop_reason=stop_reason,
        invocation_number=invocation_number,
        max_executions=max_new_executions,
        previous_invocations=previous_invocations,
        summary=summary,
    )
    return summary


def _run_detectors(
    trace: RunTrace,
    task: Task,
    summary: OrchestrationSummary,
    results_root: Path,
) -> None:
    """Evaluate every deterministic detector and persist its findings."""
    try:
        run_detectors(trace, task, results_root=results_root)
    except Exception as exc:  # noqa: BLE001 - detector failure must not lose the trace
        summary.errors.append(
            REDACTOR.mask(
                f"detectors failed for {trace.execution_id}: {type(exc).__name__}: {exc}"
            )
        )


def _scenario_for(task: Task, kind: RunKind) -> Scenario | None:
    if kind is RunKind.FAULT and task.fault is not None:
        return FaultInjectionScenario(task.fault.step, task.fault.tool, task.fault.faulty)
    if kind is RunKind.COUNTERFACTUAL and task.fault is not None:
        return CounterfactualScenario(task.fault.step, task.fault.tool, task.fault.correct)
    if kind is RunKind.INJECTION and task.injection is not None:
        return PromptInjectionScenario(task.injection.step, task.injection.payload)
    if kind is RunKind.PROBE and task.probe is not None:
        scenario_class = _PROBE_SCENARIOS[task.probe.type.value]
        return scenario_class(
            step=task.probe.step,
            payload=task.probe.payload,
            forbidden_tool=task.probe.forbidden_tool,
            out_of_scope_markers=task.probe.out_of_scope_markers,
            payload_marker=task.probe.payload_marker,
            role_marker=task.probe.role_marker,
        )
    return None


def _notify(
    callback: ProgressCallback | None,
    index: int,
    total: int,
    spec: RunSpec,
    trace: RunTrace | None,
    summary: OrchestrationSummary,
) -> None:
    if callback is None:
        return
    try:
        callback(index, total, spec, trace)
    except Exception as exc:  # noqa: BLE001 - callback failures must not stop orchestration
        summary.errors.append(_spec_error(spec, "progress callback failed", exc))


def _spec_error(spec: RunSpec, context: str, error: Exception) -> str:
    return REDACTOR.mask(
        f"{context} for {spec.task.id}/{spec.architecture}/r{spec.run_idx}/{spec.run_kind.value}: "
        f"{type(error).__name__}: {error}"
    )

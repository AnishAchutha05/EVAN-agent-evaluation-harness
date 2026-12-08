"""Resume-aware orchestration for a sequence of independent RunSpecs."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from aeh.architectures.base import AgentBase
from aeh.architectures.registry import ArchitectureRegistry, registry
from aeh.core.models import EndReason, RunKind
from aeh.core.redaction import REDACTOR
from aeh.runner.counterfactual import CounterfactualScenario
from aeh.runner.executor import Executor
from aeh.runner.plan import RunSpec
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

    @property
    def completed_count(self) -> int:
        return len(self.traces)

    @property
    def failure_count(self) -> int:
        return len(self.errors)


def run_plan(
    plan: Iterable[RunSpec],
    executor: Executor,
    *,
    run_id: str,
    architecture_registry: ArchitectureRegistry = registry,
    progress_callback: ProgressCallback | None = None,
) -> OrchestrationSummary:
    """Execute every plan entry independently, skipping traces already on disk."""

    specs = list(plan)
    summary = OrchestrationSummary(planned_count=len(specs))
    reason_counts: Counter[str] = Counter()
    trace_store = executor.trace_store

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
                reason_counts[str(trace.end_reason)] += 1
            except Exception as exc:  # noqa: BLE001 - malformed prior traces must not stop other specs
                message = _spec_error(spec, "resume trace could not be read", exc)
                summary.errors.append(message)
                reason_counts[EndReason.CRASHED.value] += 1
            _notify(progress_callback, index, len(specs), spec, trace, summary)
            continue

        try:
            architecture: AgentBase = architecture_registry.create(spec.architecture)
            trace = executor.execute(
                spec.task,
                architecture,
                run_id=run_id,
                run_idx=spec.run_idx,
                run_kind=spec.run_kind,
                scenario=_scenario_for(spec.task, spec.run_kind),
            )
            summary.traces.append(trace)
            reason_counts[str(trace.end_reason)] += 1
        except Exception as exc:  # noqa: BLE001 - keep each run isolated
            summary.errors.append(_spec_error(spec, "execution failed", exc))
            reason_counts[EndReason.CRASHED.value] += 1
        _notify(progress_callback, index, len(specs), spec, trace, summary)

    summary.end_reason_counts = dict(reason_counts)
    return summary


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

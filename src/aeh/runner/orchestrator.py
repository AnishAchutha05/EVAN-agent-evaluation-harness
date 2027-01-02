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
from aeh.runner.attribution import attribute_fault, write_attribution_record
from aeh.runner.counterfactual import CounterfactualScenario
from aeh.runner.executor import Executor
from aeh.runner.pairing import archive_superseded_evidence, pair_finished_run
from aeh.runner.plan import RunSpec
from aeh.runner.recovery import evaluate_recovery, write_recovery_record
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
    max_new_executions: int | None = None,
    on_event: Any | None = None,
) -> OrchestrationSummary:
    """Execute every plan entry independently, skipping traces already on disk."""
    if on_event is not None:
        executor.on_event = on_event

    specs = list(plan)
    summary = OrchestrationSummary(planned_count=len(specs))
    reason_counts: Counter[str] = Counter()
    trace_store = executor.trace_store
    new_executions = 0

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
                _record_outcome(trace, reason_counts, summary)
            except Exception as exc:  # noqa: BLE001 - malformed prior traces must not stop other specs
                message = _spec_error(spec, "resume trace could not be read", exc)
                summary.errors.append(message)
                reason_counts[EndReason.CRASHED.value] += 1
            _notify(progress_callback, index, len(specs), spec, trace, summary)
            continue

        if max_new_executions is not None and new_executions >= max_new_executions:
            # Stop cleanly after N new executions.
            summary.stopped_early = True
            break

        try:
            new_executions += 1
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
            _run_detectors(trace, spec.task, summary, trace_store.results_root)
            _record_outcome(trace, reason_counts, summary)
        except Exception as exc:  # noqa: BLE001 - keep each run isolated
            summary.errors.append(_spec_error(spec, "execution failed", exc))
            reason_counts[EndReason.CRASHED.value] += 1
        _notify(progress_callback, index, len(specs), spec, trace, summary)

    summary.end_reason_counts = dict(reason_counts)
    _build_evidence_records(specs, summary, run_id=run_id, results_root=executor.trace_store.results_root)
    return summary


def _record_outcome(trace: RunTrace, counts: Counter[str], summary: OrchestrationSummary) -> None:
    counts[str(trace.end_reason)] += 1
    if trace.end_reason in {EndReason.PROVIDER_ERROR.value, EndReason.CRASHED.value} or trace.errors:
        detail = "; ".join(str(error) for error in trace.errors) or str(trace.end_reason)
        summary.errors.append(REDACTOR.mask(f"execution failed for {trace.execution_id}: {detail}"))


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


def _build_evidence_records(
    specs: list[RunSpec],
    summary: OrchestrationSummary,
    *,
    run_id: str,
    results_root: Path,
) -> None:
    """Pair fault/counterfactual traces and write attribution/recovery evidence.

    Missing counterpart -> unevaluable record (never silently skip).
    """
    run_dir = Path(results_root) / run_id
    try:
        report = pair_finished_run(run_dir)
    except Exception as exc:  # noqa: BLE001
        summary.errors.append(REDACTOR.mask(f"evidence pairing failed: {type(exc).__name__}: {exc}"))
        return

    tasks_by_id = {spec.task.id: spec.task for spec in specs}
    # Pairs
    for pair in report.fault_counterfactual_pairs:
        task = tasks_by_id.get(pair.left.task_id)
        fault_step = task.fault.step if task and task.fault else None
        attr = attribute_fault(pair.left, pair.right, fault_step=fault_step)
        rec = evaluate_recovery(pair.left, pair.right, fault_step=fault_step, task=task)
        _safe_write_evidence(attr, rec, run_dir, summary)

    # Unmatched: produce unevaluable records, never silently skip.
    for unmatched in report.unmatched:
        # Only fault/counterfactual unmatched are relevant to D; pairing already reports them.
        if unmatched.missing_kind not in {RunKind.FAULT, RunKind.COUNTERFACTUAL}:
            continue
        task = tasks_by_id.get(unmatched.trace.task_id)
        fault_step = task.fault.step if task and task.fault else None
        if unmatched.trace.run_kind == RunKind.FAULT.value:
            fault, cf = unmatched.trace, None
        else:
            fault, cf = None, unmatched.trace
        attr = attribute_fault(fault, cf, fault_step=fault_step)
        rec = evaluate_recovery(fault, cf, fault_step=fault_step, task=task)
        # Make reason explicit
        if attr.note is None or "missing" not in (attr.note or ""):
            pass
        _safe_write_evidence(attr, rec, run_dir, summary)

    archive_superseded_evidence(run_dir)


def _safe_write_evidence(attr: Any, rec: Any, run_dir: Path, summary: OrchestrationSummary) -> None:
    from aeh.core.errors import TraceError
    for writer, record, label in (
        (write_attribution_record, attr, "attribution"),
        (write_recovery_record, rec, "recovery"),
    ):
        try:
            writer(record, run_dir, overwrite=False)
        except TraceError as exc:
            # Resume-safe: existing identical record is fine to skip.
            if "already exists" in str(exc):
                continue
            summary.errors.append(REDACTOR.mask(f"{label} record write failed: {exc}"))
        except Exception as exc:  # noqa: BLE001
            summary.errors.append(REDACTOR.mask(f"{label} record write failed: {type(exc).__name__}: {exc}"))


def _scenario_for(task: Task, kind: RunKind) -> Scenario | None:
    if kind is RunKind.FAULT and task.fault is not None:
        return FaultInjectionScenario(task.fault.step, task.fault.tool, task.fault.faulty,
                                      expected=task.fault.correct)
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

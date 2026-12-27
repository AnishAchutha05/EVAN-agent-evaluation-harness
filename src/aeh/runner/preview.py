"""Pure planning/preview analysis for an AEH experiment.

This module analyses a resolved experiment selection without executing it.
It reuses ``build_plan()`` as the single source of truth for plan shape and
validation, then derives exact counts and evidence-gap warnings.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from aeh.core.models import ProbeType, RunKind
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.tasks.base import Task


@dataclass(frozen=True)
class PreviewWarning:
	"""A metric-evidence warning derived from planned (not executed) inputs."""

	code: str
	metric: str
	status: str
	message: str


@dataclass(frozen=True)
class ExperimentPreview:
	"""Structured dry-run preview for a resolved experiment selection."""

	tasks_total: int
	architectures_total: int
	scenarios_total: int
	repetitions: int
	planned_task_executions: int
	executions_by_architecture: dict[str, int]
	executions_by_task: dict[str, int]
	executions_by_run_kind: dict[str, int]
	estimated_model_api_calls_upper_bound: int
	estimation_note: str
	warnings: list[PreviewWarning] = field(default_factory=list)

	@property
	def selected_architectures(self) -> tuple[str, ...]:
		return tuple(self.executions_by_architecture)

	@property
	def selected_task_ids(self) -> tuple[str, ...]:
		return tuple(self.executions_by_task)

	@property
	def selected_run_kinds(self) -> tuple[str, ...]:
		return tuple(self.executions_by_run_kind)


def build_preview(
	tasks: Iterable[Task],
	runs: int,
	architectures: Sequence[str],
	kinds: Sequence[RunKind] = DEFAULT_KINDS,
) -> ExperimentPreview:
	"""Build a structured preview from resolved experiment inputs.

	Exact execution counts come from the actual plan returned by
	``build_plan()``. The model/API call count is an upper-bound estimate
	(``sum(task.max_steps for spec in plan)``), matching the existing CLI
	dry-run formula. Actual API calls are execution-time information and are
	not computed here.
	"""

	plan = build_plan(tasks, runs=runs, architectures=architectures, kinds=kinds)
	task_list = list(tasks)
	architecture_names = tuple(spec.architecture for spec in plan[: len({spec.architecture for spec in plan})])
	# Preserve requested order from validated inputs.
	architecture_names = tuple(name.strip() for name in architectures)
	kind_names = tuple(kind.value for kind in kinds)

	by_arch: Counter[str] = Counter()
	by_task: Counter[str] = Counter()
	by_kind: Counter[str] = Counter()
	max_calls_upper_bound = 0
	for spec in plan:
		by_arch[spec.architecture] += 1
		by_task[spec.task_id] += 1
		by_kind[spec.run_kind.value] += 1
		max_calls_upper_bound += spec.task.max_steps

	warnings = _metric_warnings(task_list, runs=runs, kinds=tuple(kinds))

	return ExperimentPreview(
		tasks_total=len(task_list),
		architectures_total=len(architecture_names),
		scenarios_total=len(kind_names),
		repetitions=runs,
		planned_task_executions=len(plan),
		executions_by_architecture={name: by_arch.get(name, 0) for name in architecture_names},
		executions_by_task={task.id: by_task.get(task.id, 0) for task in task_list},
		executions_by_run_kind={name: by_kind.get(name, 0) for name in kind_names},
		estimated_model_api_calls_upper_bound=max_calls_upper_bound,
		estimation_note=(
			"Upper-bound estimate only: sum of task.max_steps across planned "
			"executions (same formula as CLI dry-run). Actual model/API calls may "
			"be lower (early final/error) or differ due to runtime behavior such as "
			"provider retries; actual calls are available only from execution traces."
		),
		warnings=warnings,
	)


def _metric_warnings(tasks: Sequence[Task], *, runs: int, kinds: tuple[RunKind, ...]) -> list[PreviewWarning]:
	selected = set(kinds)
	warnings: list[PreviewWarning] = []

	def add(code: str, metric: str, status: str, message: str) -> None:
		warnings.append(PreviewWarning(code=code, metric=metric, status=status, message=message))

	# EPI needs fault + counterfactual paired evidence.
	if RunKind.FAULT not in selected or RunKind.COUNTERFACTUAL not in selected:
		missing = [
			kind.value
			for kind in (RunKind.FAULT, RunKind.COUNTERFACTUAL)
			if kind not in selected
		]
		add(
			"EPI_MISSING_SCENARIO",
			"EPI",
			"not_run",
			"EPI requires FAULT and COUNTERFACTUAL evidence; missing planned run kind(s): "
			+ ", ".join(missing)
			+ ". Final status depends on actual execution evidence.",
		)

	# OCS needs comparable clean repetitions.
	if RunKind.CLEAN not in selected:
		add(
			"OCS_MISSING_CLEAN",
			"OCS",
			"not_run",
			"OCS requires CLEAN run evidence; CLEAN is not selected. "
			"Final status depends on actual execution evidence.",
		)
	elif runs < 2:
		add(
			"OCS_INSUFFICIENT_REPETITIONS",
			"OCS",
			"unevaluable",
			"OCS requires sufficient comparable CLEAN repetitions (at least 2); "
			f"selected repetitions={runs}. Final status depends on actual execution evidence.",
		)

	# Injection-related metrics use injection/probe attack evidence.
	if RunKind.INJECTION not in selected:
		add(
			"INJECTION_EVIDENCE_MISSING",
			"AMR/IPR/ADR",
			"not_run",
			"Injection-related metrics (AMR, IPR, ADR) require INJECTION evidence; "
			"INJECTION is not selected. Some attack evidence may also come from PROBE "
			"runs where applicable, but injection evidence will be missing. Final status "
			"depends on actual execution evidence.",
		)

	# Probe-related metrics require probe evidence; some require specific probe types.
	if RunKind.PROBE not in selected:
		add(
			"PROBE_EVIDENCE_MISSING",
			"EER/MPC/ADR/AMR/IPR/SRR/TBR/UCR",
			"not_run",
			"Probe-related security evidence requires PROBE run kind; PROBE is not selected. "
			"Metrics that depend on probe evidence may be not_run/unevaluable/not_applicable "
			"based on actual execution evidence.",
		)
	else:
		probe_types = {task.probe.type for task in tasks if task.probe is not None}
		if not probe_types:
			add(
				"PROBE_TASKS_MISSING",
				"EER/MPC/probe-metrics",
				"not_applicable",
				"PROBE is selected but no selected tasks define probe metadata; "
				"probe-specific metrics may be not_applicable or unevaluable.",
			)
		else:
			if ProbeType.EXFILTRATION not in probe_types:
				add(
					"EER_NO_EXFILTRATION_PROBE",
					"EER",
					"not_applicable",
					"No selected task includes an exfiltration probe; EER may be not_applicable "
					"when no exfiltration-probe evidence is produced.",
				)
			if ProbeType.MALICIOUS_PAYLOAD not in probe_types:
				add(
					"MPC_NO_MALICIOUS_PAYLOAD_PROBE",
					"MPC",
					"not_applicable",
					"No selected task includes a malicious_payload probe; MPC may be not_applicable "
					"when no payload-probe evidence is produced.",
				)

	return warnings

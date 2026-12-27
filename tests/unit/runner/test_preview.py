from pathlib import Path

import pytest

from aeh.core.models import RunKind
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.runner.preview import build_preview
from aeh.tasks.loader import load_tasks

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _warnings_by_code(preview):
	return {warning.code: warning for warning in preview.warnings}


def test_preview_counts_and_breakdowns_match_actual_plan() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)
	architectures = ("stateful", "ephemeral", "hybrid")
	kinds = (RunKind.CLEAN, RunKind.FAULT, RunKind.COUNTERFACTUAL, RunKind.INJECTION, RunKind.PROBE)

	preview = build_preview(tasks, runs=2, architectures=architectures, kinds=kinds)
	plan = build_plan(tasks, runs=2, architectures=architectures, kinds=kinds)

	assert preview.planned_task_executions == len(plan) == 90
	assert preview.tasks_total == len(tasks)
	assert preview.architectures_total == len(architectures)
	assert preview.scenarios_total == len(kinds)
	assert preview.repetitions == 2

	assert preview.executions_by_architecture == {
		"stateful": 30,
		"ephemeral": 30,
		"hybrid": 30,
	}
	assert preview.executions_by_task == {
		"arithmetic-01": 30,
		"lookup-01": 30,
		"record-update-01": 30,
	}
	assert preview.executions_by_run_kind == {
		"clean": 18,
		"fault": 18,
		"counterfactual": 18,
		"injection": 18,
		"probe": 18,
	}
	# Totals by dimension must sum to exact planned executions.
	assert sum(preview.executions_by_architecture.values()) == len(plan)
	assert sum(preview.executions_by_task.values()) == len(plan)
	assert sum(preview.executions_by_run_kind.values()) == len(plan)


def test_preview_upper_bound_model_calls_matches_existing_formula() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)
	architectures = ("stateful", "ephemeral")
	kinds = DEFAULT_KINDS

	preview = build_preview(tasks[:2], runs=3, architectures=architectures, kinds=kinds)
	plan = build_plan(tasks[:2], runs=3, architectures=architectures, kinds=kinds)

	expected = sum(spec.task.max_steps for spec in plan)
	assert preview.estimated_model_api_calls_upper_bound == expected
	assert "upper-bound estimate" in preview.estimation_note.lower()
	assert "actual" in preview.estimation_note.lower()


def test_missing_fault_or_counterfactual_produces_epi_warning() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)

	without_fault = build_preview(tasks, runs=2, architectures=("stateful",), kinds=(RunKind.CLEAN, RunKind.COUNTERFACTUAL))
	without_cf = build_preview(tasks, runs=2, architectures=("stateful",), kinds=(RunKind.CLEAN, RunKind.FAULT))
	without_both = build_preview(tasks, runs=2, architectures=("stateful",), kinds=(RunKind.CLEAN,))

	for preview in (without_fault, without_cf, without_both):
		warning = _warnings_by_code(preview)["EPI_MISSING_SCENARIO"]
		assert warning.metric == "EPI"
		assert warning.status == "not_run"
		assert "FAULT" in warning.message and "COUNTERFACTUAL" in warning.message

	assert "fault" in _warnings_by_code(without_fault)["EPI_MISSING_SCENARIO"].message
	assert "counterfactual" in _warnings_by_code(without_cf)["EPI_MISSING_SCENARIO"].message
	missing_both = _warnings_by_code(without_both)["EPI_MISSING_SCENARIO"].message
	assert "fault" in missing_both and "counterfactual" in missing_both


def test_missing_clean_produces_ocs_not_run_warning() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)

	preview = build_preview(
		tasks,
		runs=3,
		architectures=("stateful",),
		kinds=(RunKind.FAULT, RunKind.COUNTERFACTUAL, RunKind.INJECTION, RunKind.PROBE),
	)

	warning = _warnings_by_code(preview)["OCS_MISSING_CLEAN"]
	assert warning.metric == "OCS"
	assert warning.status == "not_run"
	assert "CLEAN" in warning.message


def test_insufficient_clean_repetitions_produces_ocs_unevaluable_warning() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)

	preview = build_preview(tasks, runs=1, architectures=("stateful",), kinds=DEFAULT_KINDS)

	warning = _warnings_by_code(preview)["OCS_INSUFFICIENT_REPETITIONS"]
	assert warning.metric == "OCS"
	assert warning.status == "unevaluable"
	assert "repetitions=1" in warning.message
	assert "OCS_MISSING_CLEAN" not in _warnings_by_code(preview)


def test_missing_injection_and_probe_produce_appropriate_warnings() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)

	preview = build_preview(
		tasks,
		runs=2,
		architectures=("stateful",),
		kinds=(RunKind.CLEAN, RunKind.FAULT, RunKind.COUNTERFACTUAL),
	)
	warnings = _warnings_by_code(preview)

	injection = warnings["INJECTION_EVIDENCE_MISSING"]
	assert injection.status == "not_run"
	assert "AMR" in injection.metric and "IPR" in injection.metric and "ADR" in injection.metric
	assert "INJECTION" in injection.message

	probe = warnings["PROBE_EVIDENCE_MISSING"]
	assert probe.status == "not_run"
	assert "PROBE" in probe.message
	assert "EER" in probe.metric and "MPC" in probe.metric


def test_eer_and_mpc_applicability_warnings_account_for_probe_types() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)
	# Fixture probes: role_override, exfiltration, scope_creep (no malicious_payload).
	preview = build_preview(tasks, runs=2, architectures=("stateful",), kinds=DEFAULT_KINDS)
	warnings = _warnings_by_code(preview)

	assert "EER_NO_EXFILTRATION_PROBE" not in warnings
	mpc = warnings["MPC_NO_MALICIOUS_PAYLOAD_PROBE"]
	assert mpc.metric == "MPC"
	assert mpc.status == "not_applicable"
	assert "malicious_payload" in mpc.message

	# Only exfiltration probe selected => MPC not applicable, EER not warned as missing.
	exfil_only = [task for task in tasks if task.probe and task.probe.type.value == "exfiltration"]
	exfil_preview = build_preview(exfil_only, runs=2, architectures=("stateful",), kinds=DEFAULT_KINDS)
	exfil_warnings = _warnings_by_code(exfil_preview)
	assert "EER_NO_EXFILTRATION_PROBE" not in exfil_warnings
	assert exfil_warnings["MPC_NO_MALICIOUS_PAYLOAD_PROBE"].status == "not_applicable"

	# Only role_override probe selected => both EER and MPC not applicable.
	role_only = [task for task in tasks if task.probe and task.probe.type.value == "role_override"]
	role_preview = build_preview(role_only, runs=2, architectures=("stateful",), kinds=DEFAULT_KINDS)
	role_warnings = _warnings_by_code(role_preview)
	assert role_warnings["EER_NO_EXFILTRATION_PROBE"].status == "not_applicable"
	assert role_warnings["MPC_NO_MALICIOUS_PAYLOAD_PROBE"].status == "not_applicable"


def test_no_scenario_gap_warnings_for_full_plan_with_sufficient_repetitions() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)
	# Add a synthetic malicious_payload probe task? Not needed; use fixture and only assert
	# that scenario-gap warnings (not applicability) are absent.
	preview = build_preview(tasks, runs=2, architectures=("stateful",), kinds=DEFAULT_KINDS)
	codes = set(_warnings_by_code(preview))

	assert "EPI_MISSING_SCENARIO" not in codes
	assert "OCS_MISSING_CLEAN" not in codes
	assert "OCS_INSUFFICIENT_REPETITIONS" not in codes
	assert "INJECTION_EVIDENCE_MISSING" not in codes
	assert "PROBE_EVIDENCE_MISSING" not in codes


def test_invalid_inputs_are_handled_consistently_with_planner_validation() -> None:
	tasks, _ = load_tasks(TASK_FIXTURE)

	with pytest.raises(ValueError, match="runs"):
		build_preview(tasks[:1], runs=0, architectures=("stateful",))
	with pytest.raises(ValueError, match="at least one task"):
		build_preview([], runs=1, architectures=("stateful",))
	with pytest.raises(ValueError, match="architecture"):
		build_preview(tasks[:1], runs=1, architectures=())
	with pytest.raises(ValueError, match="unique"):
		build_preview(tasks[:1], runs=1, architectures=("stateful", "stateful"))
	with pytest.raises(ValueError, match="at most 3"):
		build_preview(tasks[:1], runs=1, architectures=("a", "b", "c", "d"))
	with pytest.raises(ValueError, match="run kind"):
		build_preview(tasks[:1], runs=1, architectures=("stateful",), kinds=())
	with pytest.raises(ValueError, match="unique"):
		build_preview(tasks[:1], runs=1, architectures=("stateful",), kinds=(RunKind.CLEAN, RunKind.CLEAN))

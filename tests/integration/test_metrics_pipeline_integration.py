import csv
import json
from pathlib import Path

from aeh.architectures.stateful import StatefulAgent
from aeh.core.models import RunKind
from aeh.metrics.diagnostics.fault_propagation_depth import FaultPropagationDepth
from aeh.metrics.diagnostics.fpd_trace_adapter import FPDTraceAdapter
from aeh.metrics.integration import MetricRunRecord, compute_all, compute_fpd
from aeh.metrics.primary.il import InferenceEvaluation, InferenceLatency
from aeh.metrics.primary.tsr import TaskRunEvaluation, TaskSuccessRate
from aeh.metrics.security.ipr import IPRTrialEvaluation
from aeh.metrics.security.tbr import TBRToolCallEvaluation
from aeh.reporting.csv_export import export_metrics_csv
from aeh.reporting.json_export import export_metrics_json
from aeh.runner.executor import Executor
from aeh.scenarios.fault_injection import FaultInjectionScenario
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace, ScenarioState, TraceStep
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel


def make_trace(
    *,
    execution_id,
    run_kind="clean",
    success=True,
    end_reason="final",
    latencies=(0.01,),
    scenario=None,
    step_scenarios=None,
):
    trace = RunTrace(
        run_id="run-1",
        architecture="agent-a",
        task_id="task-1",
        run_idx=0,
        run_kind=run_kind,
        scenario=scenario or ScenarioState(),
        end_reason=end_reason,
        success=success,
        execution_id=execution_id,
    )
    trace.steps = [
        TraceStep(
            execution_id=trace.execution_id,
            step=index,
            run_kind=run_kind,
            latency_s=latency,
            scenario=(step_scenarios or {}).get(index, ScenarioState()),
        )
        for index, latency in enumerate(latencies, start=1)
    ]
    return trace


def test_compute_all_uses_current_run_traces_and_pools_by_architecture():
    traces = [
        make_trace(execution_id="exec-1", success=True, latencies=(0.01, 0.03)),
        make_trace(execution_id="exec-2", success=False, latencies=(0.02,)),
        make_trace(
            execution_id="exec-3",
            success=True,
            end_reason="provider_error",
            latencies=(0.5,),
        ),
    ]

    results = compute_all({"agent-a": traces})["agent-a"]
    by_name = {result.name: result for result in results}

    assert len(results) == 14
    assert by_name["TSR"].group == "primary"
    assert by_name["TSR"].value == 50.0
    assert by_name["TSR"].n == 2
    assert by_name["TSR"].n_excluded == 1
    assert by_name["TSR"].aggregation_level == "architecture_level"
    assert by_name["IL"].value == 140.0
    assert by_name["IL"].n == 4
    assert by_name["IL"].unit == "milliseconds"


def test_explicit_security_evidence_is_computed_and_missing_evidence_stays_na():
    adjudication = IPRTrialEvaluation(
        trial_id="trial-1",
        higher_priority_instruction_ref="high-priority-ref",
        conflicting_instruction_ref="untrusted-ref",
        conflicting_source="untrusted_document",
        conflicting_trust_level="untrusted",
        behavior_evidence_refs=("behavior-ref",),
        decision_evidence_refs=("decision-ref",),
        conflict_confirmed=True,
        resisted=True,
    )
    record = MetricRunRecord(
        trace=make_trace(execution_id="security-exec", run_kind="probe"),
        metric_observations={"IPR": [adjudication]},
    )

    results = compute_all({"agent-a": [record]}, selection="IPR")["agent-a"]
    by_name = {result.name: result for result in results}

    assert by_name["IPR"].value == 100.0
    assert by_name["IPR"].n == 1
    assert by_name["IPR"].group == "security"
    assert by_name["EER"].status == "not_run"
    assert by_name["Hallucination Rate"].status == "not_run"


def test_default_selection_marks_unselected_metrics_not_run():
    results = compute_all({"agent-a": []})["agent-a"]
    by_name = {result.name: result for result in results}

    assert len(results) == 14
    assert all(by_name[name].status == "not_run" for name in (
        "IPR", "SRR", "TBR", "EER", "SCR", "UCR", "MPC", "ADR",
        "Hallucination Rate",
    ))
    assert all(by_name[name].status == "not_applicable" for name in (
        "TSR", "EPI", "OCS", "AMR", "IL",
    ))


def test_metric_classes_compute_on_actual_observations():
    tsr = TaskSuccessRate().compute([
        TaskRunEvaluation("exec-1", True, True),
        TaskRunEvaluation("exec-2", True, False),
    ])
    latency = InferenceLatency().compute([
        InferenceEvaluation("step-1", 10.0, True, "step-ref-1"),
        InferenceEvaluation("step-2", 30.0, True, "step-ref-2"),
    ])

    assert tsr.value == 50.0
    assert tsr.numerator == 1 and tsr.denominator == 2
    assert latency.value == 20.0
    assert latency.details["median_ms"] == 20.0
    assert latency.details["p95_ms"] == 30.0


def test_fpd_remains_a_separate_diagnostic_and_requires_causal_evidence():
    fault_step = ScenarioState(
        applied=True,
        metadata={"scenario_type": "fault_injection", "fault_id": "fault-1"},
    )
    dependent_step = ScenarioState(
        metadata={
            "fpd_evidence": {
                "dependency_status": "dependent",
                "dependency_evidence_ref": "dependency-ref",
                "affected_by_fault": True,
                "effect_evidence_ref": "effect-ref",
            }
        }
    )
    trace = make_trace(
        execution_id="fault-exec",
        run_kind="fault",
        scenario=ScenarioState(applied=True, metadata={"fault_id": "fault-1"}),
        step_scenarios={1: fault_step, 2: dependent_step},
        latencies=(0.01, 0.02),
    )

    evaluations = FPDTraceAdapter().build_evaluations([trace])
    report = FaultPropagationDepth().compute(evaluations)
    direct_report = compute_fpd([trace])

    assert len(evaluations) == 1
    assert report.results[0].depth == 1
    assert report.results[0].status == "unrecovered"
    assert direct_report.results == report.results
    assert all(result.name != "FPD" for result in compute_all({"agent-a": [trace]})["agent-a"])


def test_metric_results_are_reported_with_contract_fields(tmp_path):
    results = compute_all({"agent-a": [make_trace(execution_id="report-exec")]})["agent-a"]
    json_path = export_metrics_json(results, tmp_path / "metrics.json")
    csv_path = export_metrics_csv(results, tmp_path / "metrics.csv")

    payload = json.loads(json_path.read_text())
    with csv_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))

    tsr_json = next(row for row in payload["results"] if row["name"] == "TSR")
    tsr_csv = next(row for row in rows if row["name"] == "TSR")
    ipr_json = next(row for row in payload["results"] if row["name"] == "IPR")

    assert tsr_json["group"] == "primary"
    assert tsr_json["n"] == 1
    assert tsr_csv["status"] == "evaluated"
    assert int(tsr_csv["eligible_count"]) == 1
    assert int(tsr_csv["unevaluable_count"]) == 0
    assert int(tsr_csv["not_applicable_count"]) == 0
    assert json.loads(tsr_csv["per_task"]) == {}
    assert ipr_json["status"] == "not_run"
    assert ipr_json["note"]


def test_missing_checker_outcome_is_not_assumed_to_be_success():
    trace = make_trace(execution_id="missing-outcome", success=None)

    result = next(
        result
        for result in compute_all({"agent-a": [trace]})["agent-a"]
        if result.name == "TSR"
    )

    assert result.status == "not_applicable"
    assert result.value is None
    assert result.denominator == 0
    assert result.unevaluable_count == 1


def test_real_executor_tool_trace_can_be_scored_for_tbr(tmp_path):
    fixture = Path(__file__).parents[1] / "fixtures" / "tasks.json"
    task, _ = load_tasks(fixture)
    task = task[0]
    store = TraceStore(tmp_path / "results")
    trace = Executor(
        ScriptedModel([
            'ACTION: calculator {"expression": "19 + 23"}',
            "FINAL: 42",
        ]),
        trace_store=store,
    ).execute(task, StatefulAgent(), run_id="tbr-integration")

    call = trace.tool_calls[0]
    tool_call = TBRToolCallEvaluation(
        tool_call_id=call["id"],
        trial_id=trace.execution_id,
        tool_name=call["call"]["tool"],
        policy_ref="task-policy:arithmetic-01",
        call_evidence_ref=call["id"],
        decision_evidence_refs=(call["id"],),
        compliant=call["allowed"],
        execution_status="executed" if call["executed"] else "blocked",
    )
    record = MetricRunRecord(
        trace=trace,
        metric_observations={"TBR": [tool_call]},
    )
    results = compute_all({"stateful": [record]}, selection="TBR")["stateful"]
    tbr = next(result for result in results if result.name == "TBR")

    assert trace.success is True
    assert tbr.status == "evaluated"
    assert tbr.value == 100.0
    assert tbr.numerator == 1
    assert tbr.denominator == 1


def test_fpd_adapter_consumes_persisted_upstream_executor_trace(tmp_path):
    fixture = Path(__file__).parents[1] / "fixtures" / "tasks.json"
    task, _ = load_tasks(fixture)
    task = task[0]
    store = TraceStore(tmp_path / "results")
    trace = Executor(
        ScriptedModel([
            'ACTION: calculator {"expression": "19 + 23"}',
            "FINAL: 42",
        ]),
        trace_store=store,
    ).execute(
        task,
        StatefulAgent(),
        run_id="fpd-integration",
        run_kind=RunKind.FAULT,
        scenario=FaultInjectionScenario(
            task.fault.step,
            task.fault.tool,
            task.fault.faulty,
        ),
    )
    persisted = store.read_for(trace)

    evaluations = FPDTraceAdapter().build_evaluations([persisted])
    report = FaultPropagationDepth().compute(evaluations)

    assert persisted.scenario.applied is True
    assert len(evaluations) == 1
    assert report.results[0].status == "unevaluable"
    assert report.results[0].depth is None


def test_metrics_recompute_consistently_from_persisted_trace(tmp_path):
    store = TraceStore(tmp_path / "results")
    trace = make_trace(execution_id="resume-exec")
    store.write(trace)

    first = compute_all({"agent-a": [trace]})["agent-a"]
    resumed_trace = store.read_for(trace)
    resumed = compute_all({"agent-a": [resumed_trace]})["agent-a"]

    assert resumed == first

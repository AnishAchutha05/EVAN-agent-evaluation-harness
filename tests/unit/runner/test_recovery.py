from pathlib import Path

from aeh.core.models import EndReason, RunKind
from aeh.runner.executor import Executor
from aeh.runner.recovery import (
    CENSORED,
    NOT_APPLICABLE,
    RECOVERED,
    UNEVALUABLE,
    UNRECOVERED,
    evaluate_recovery,
    recovery_id,
    write_recovery_record,
)
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace, ScenarioState, TraceStep
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _step(exec_id: str, n: int, kind: RunKind, action: dict, *, status="ok"):
    return TraceStep(
        execution_id=exec_id,
        step=n,
        run_kind=kind,
        parsed_action=action,
        status=status,
        model_text=str(action),
    )


def test_recovery_recovered() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="42", success=True)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="42", success=True)
    # diverge at step 2, reconverge at step 3
    fault.steps = [
        _step(fault.execution_id, 1, RunKind.FAULT, {"kind": "action", "tool": "search_kb", "arguments": {"q": "x"}}),
        _step(fault.execution_id, 2, RunKind.FAULT, {"kind": "action", "tool": "lookup", "arguments": {"id": "bad"}}),
        _step(fault.execution_id, 3, RunKind.FAULT, {"kind": "final", "text": "42"}),
    ]
    cf.steps = [
        _step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "search_kb", "arguments": {"q": "x"}}),
        _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "lookup", "arguments": {"id": "good"}}),
        _step(cf.execution_id, 3, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "42"}),
    ]

    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == RECOVERED
    assert rec.first_divergence_step == 2
    assert rec.recovery_step == 3
    assert rec.evidence_refs["reconvergence"]["fault_step_id"] == fault.steps[2].id
    assert rec.id == recovery_id(fault.execution_id, cf.execution_id)
    import json
    json.dumps(rec.to_dict())


def test_recovery_unrecovered() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="wrong", success=False)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="right", success=True)
    fault.steps = [
        _step(fault.execution_id, 1, RunKind.FAULT, {"kind": "action", "tool": "lookup", "arguments": {"id": "bad"}}),
        _step(fault.execution_id, 2, RunKind.FAULT, {"kind": "final", "text": "wrong"}),
    ]
    cf.steps = [
        _step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "lookup", "arguments": {"id": "good"}}),
        _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "right"}),
    ]

    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == UNRECOVERED
    assert rec.recovery_step is None


def test_recovery_censored_when_max_steps() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.MAX_STEPS, final_answer=None, success=False)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.MAX_STEPS, final_answer=None, success=False)
    fault.steps = [
        _step(fault.execution_id, 1, RunKind.FAULT, {"kind": "action", "tool": "lookup", "arguments": {"id": "bad"}}),
    ]
    cf.steps = [
        _step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "lookup", "arguments": {"id": "good"}}),
    ]

    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == CENSORED
    assert "max steps" in (rec.note or "").lower()


def test_recovery_not_applicable_when_no_divergence() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="42", success=True)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="42", success=True)
    action = {"kind": "final", "text": "42"}
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, action)]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, action)]

    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == NOT_APPLICABLE


def test_recovery_not_applicable_when_not_applied() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=False), end_reason=EndReason.FINAL)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]

    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == NOT_APPLICABLE


def test_recovery_unevaluable_on_missing_or_incomplete() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.CRASHED)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]

    rec = evaluate_recovery(fault, cf)
    assert rec.status == UNEVALUABLE
    assert "crashed" in (rec.note or "")
    missing = evaluate_recovery(None, cf)
    assert missing.status == UNEVALUABLE
    assert "missing" in (missing.note or "")


def test_recovery_unevaluable_provider_error() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.PROVIDER_ERROR)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]
    rec = evaluate_recovery(fault, cf)
    assert rec.status == UNEVALUABLE
    assert "provider_error" in (rec.note or "")


def test_recovery_unevaluable_tool_calls_incomplete() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, tool_calls_complete=False)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]
    rec = evaluate_recovery(fault, cf)
    assert rec.status == UNEVALUABLE
    assert "tool_calls_complete=false" in (rec.note or "")


def test_recovery_unevaluable_empty_reply() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="")
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="ok")
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "ok"})]
    rec = evaluate_recovery(fault, cf)
    assert rec.status == UNEVALUABLE
    assert "empty reply" in (rec.note or "")


def test_recovery_strict_prefix_diverged_then_censored() -> None:
    # fault is strict prefix (ends early) vs counterfactual continues; diverged at extra step.
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.MAX_STEPS,
                     final_answer=None, success=None)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL,
                  final_answer="42", success=True)
    a = {"kind": "action", "tool": "lookup", "arguments": {"id": 1}}
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, a)]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, a), _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "42"})]
    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == CENSORED
    assert rec.first_divergence_step == 2


def test_recovery_recovered_with_unequal_lengths() -> None:
    # Fault diverged (extra step / different path) but ended with same outcome.
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL,
                     final_answer="42", success=True)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL,
                  final_answer="42", success=True)
    fault.steps = [
        _step(fault.execution_id, 1, RunKind.FAULT, {"kind": "action", "tool": "lookup", "arguments": {"id": "bad"}}),
        _step(fault.execution_id, 2, RunKind.FAULT, {"kind": "action", "tool": "lookup", "arguments": {"id": "recover"}}),
        _step(fault.execution_id, 3, RunKind.FAULT, {"kind": "final", "text": "42"}),
    ]
    cf.steps = [
        _step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "lookup", "arguments": {"id": "good"}}),
        _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "42"}),
    ]
    rec = evaluate_recovery(fault, cf, fault_step=1)
    assert rec.status == RECOVERED
    assert rec.first_divergence_step == 1
    # reconvergence step exists (actions line up again at some later index) is optional; outcome matters
    assert rec.recovery_step is None or isinstance(rec.recovery_step, int)


def test_recovery_duplicate_id_rejected_on_write(tmp_path: Path) -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="a", success=False)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="b", success=True)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "a"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "b"})]
    rec = evaluate_recovery(fault, cf)
    write_recovery_record(rec, tmp_path / "run")
    import pytest

    from aeh.core.errors import TraceError
    with pytest.raises(TraceError):
        write_recovery_record(rec, tmp_path / "run", overwrite=False)


def test_recovery_uses_scripted_model_traces(tmp_path: Path) -> None:
    tasks, _ = load_tasks(TASK_FIXTURE)
    task = tasks[0]
    store = TraceStore(tmp_path / "results")
    fault_exec = Executor(ScriptedModel(["FINAL: wrong"]), trace_store=store)
    cf_exec = Executor(ScriptedModel(["FINAL: 42"]), trace_store=store)
    from aeh.architectures.stateful import StatefulAgent

    fault_trace = fault_exec.execute(task, StatefulAgent(), run_id="run-x", run_idx=0, run_kind=RunKind.FAULT)
    fault_trace.scenario = ScenarioState(applied=True)
    cf_trace = cf_exec.execute(task, StatefulAgent(), run_id="run-x", run_idx=0, run_kind=RunKind.COUNTERFACTUAL)
    cf_trace.scenario = ScenarioState(applied=True)

    rec = evaluate_recovery(fault_trace, cf_trace, fault_step=1)
    assert rec.status == UNRECOVERED
    assert rec.first_divergence_step == 1

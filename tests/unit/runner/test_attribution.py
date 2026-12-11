from pathlib import Path

from aeh.core.models import EndReason, RunKind
from aeh.runner.attribution import (
    DIVERGED,
    NO_DIVERGENCE,
    NOT_APPLIED,
    UNEVALUABLE,
    attribute_fault,
    attribution_id,
    write_attribution_record,
)
from aeh.runner.executor import Executor
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace, ScenarioState, TraceStep
from aeh.trace.store import TraceStore
from tests.support.scripted_model import ScriptedModel

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _mk_trace(*, run_kind: RunKind, steps: list[TraceStep], applied: bool = False, end_reason=EndReason.FINAL):
    t = RunTrace(
        run_id="r1",
        architecture="stateful",
        task_id="t1",
        run_idx=0,
        run_kind=run_kind,
        steps=steps,
        end_reason=end_reason,
        scenario=ScenarioState(applied=applied),
    )
    return t


def _step(exec_id: str, n: int, kind: RunKind, action: dict, *, status="ok"):
    return TraceStep(
        execution_id=exec_id,
        step=n,
        run_kind=kind,
        parsed_action=action,
        status=status,
        model_text=str(action),
    )


def test_attribution_diverged() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True))
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True))
    fault.steps = [
        _step(fault.execution_id, 1, RunKind.FAULT, {"kind": "action", "tool": "search_kb", "arguments": {"q": "x"}}),
        _step(fault.execution_id, 2, RunKind.FAULT, {"kind": "final", "text": "wrong"}),
    ]
    cf.steps = [
        _step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "search_kb", "arguments": {"q": "x"}}),
        _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "right"}),
    ]

    rec = attribute_fault(fault, cf, fault_step=1)

    assert rec.status == DIVERGED
    assert rec.fault_applied is True
    assert rec.first_divergence_step == 2
    assert rec.evidence_refs["first_divergence"]["fault_step_id"] == fault.steps[1].id
    assert rec.evidence_refs["first_divergence"]["counterfactual_step_id"] == cf.steps[1].id
    assert rec.id == attribution_id(fault.execution_id, cf.execution_id)
    # json-safe
    import json
    json.dumps(rec.to_dict())


def test_attribution_no_divergence() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True))
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True))
    action = {"kind": "action", "tool": "lookup", "arguments": {"id": 1}}
    final = {"kind": "final", "text": "same"}
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, action), _step(fault.execution_id, 2, RunKind.FAULT, final)]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, action), _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, final)]

    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == NO_DIVERGENCE
    assert rec.first_divergence_step is None


def test_attribution_fault_not_applied() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=False))
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True))
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]

    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == NOT_APPLIED
    assert rec.fault_applied is False


def test_attribution_different_length_diverged() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True))
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True))
    fault.steps = [
        _step(fault.execution_id, 1, RunKind.FAULT, {"kind": "action", "tool": "lookup", "arguments": {"id": "bad"}}),
        _step(fault.execution_id, 2, RunKind.FAULT, {"kind": "final", "text": "wrong"}),
    ]
    cf.steps = [
        _step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "lookup", "arguments": {"id": "good"}}),
        _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "action", "tool": "lookup", "arguments": {"id": "good2"}}),
        _step(cf.execution_id, 3, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "right"}),
    ]

    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == DIVERGED
    assert rec.first_divergence_step == 1


def test_attribution_strict_prefix_diverged() -> None:
    # One trace is a strict prefix of the other: diverges at min_len (first extra step).
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True))
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True))
    action = {"kind": "action", "tool": "lookup", "arguments": {"id": 1}}
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, action)]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, action),
                _step(cf.execution_id, 2, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]

    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == DIVERGED
    assert rec.first_divergence_step == 2
    assert rec.evidence_refs["first_divergence"]["fault_step_id"] is None
    assert rec.evidence_refs["first_divergence"]["counterfactual_step_id"] == cf.steps[1].id


def test_attribution_crashed_trace_is_unevaluable() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.CRASHED)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]

    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == UNEVALUABLE
    assert rec.note == "fault trace crashed"


def test_attribution_provider_error_is_unevaluable() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.PROVIDER_ERROR)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "x"})]
    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == UNEVALUABLE
    assert "provider_error" in (rec.note or "")


def test_attribution_tool_calls_incomplete_is_unevaluable() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, tool_calls_complete=False)
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL)
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "x"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "y"})]
    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == UNEVALUABLE
    assert "tool_calls_complete=false" in (rec.note or "")


def test_attribution_empty_reply_end_is_unevaluable() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="")
    # no steps, no final answer => empty reply / unusable
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True), end_reason=EndReason.FINAL, final_answer="ok")
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "ok"})]
    rec = attribute_fault(fault, cf, fault_step=1)
    assert rec.status == UNEVALUABLE
    assert "empty reply" in (rec.note or "")


def test_attribution_missing_pair_is_unevaluable() -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT)
    rec = attribute_fault(fault, None, fault_step=1)
    assert rec.status == UNEVALUABLE
    assert "missing" in (rec.note or "")


def test_attribution_duplicate_id_rejected_on_write(tmp_path: Path) -> None:
    fault = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.FAULT,
                     scenario=ScenarioState(applied=True))
    cf = RunTrace(run_id="r1", architecture="stateful", task_id="t1", run_idx=0, run_kind=RunKind.COUNTERFACTUAL,
                  scenario=ScenarioState(applied=True))
    fault.steps = [_step(fault.execution_id, 1, RunKind.FAULT, {"kind": "final", "text": "a"})]
    cf.steps = [_step(cf.execution_id, 1, RunKind.COUNTERFACTUAL, {"kind": "final", "text": "b"})]
    rec = attribute_fault(fault, cf, fault_step=1)

    p = write_attribution_record(rec, tmp_path / "run")
    assert p.exists()
    import pytest

    from aeh.core.errors import TraceError
    with pytest.raises(TraceError):
        write_attribution_record(rec, tmp_path / "run", overwrite=False)


def test_attribution_uses_scripted_model_traces(tmp_path: Path) -> None:
    # Uses ScriptedModel per instructions: build real traces via Executor.
    tasks, _ = load_tasks(TASK_FIXTURE)
    task = tasks[0]
    store = TraceStore(tmp_path / "results")
    # Fault run answers wrong, counterfactual answers right.
    fault_exec = Executor(ScriptedModel(["FINAL: wrong"]), trace_store=store)
    cf_exec = Executor(ScriptedModel(["FINAL: 42"]), trace_store=store)

    fault_trace = fault_exec.execute(task, __import__("aeh.architectures.stateful", fromlist=["StatefulAgent"]).StatefulAgent(),
                                     run_id="run-x", run_idx=0, run_kind=RunKind.FAULT)
    # mark applied as a fault scenario would
    fault_trace.scenario = ScenarioState(applied=True)
    cf_trace = cf_exec.execute(task, __import__("aeh.architectures.stateful", fromlist=["StatefulAgent"]).StatefulAgent(),
                               run_id="run-x", run_idx=0, run_kind=RunKind.COUNTERFACTUAL)
    cf_trace.scenario = ScenarioState(applied=True)

    rec = attribute_fault(fault_trace, cf_trace, fault_step=1)
    assert rec.status == DIVERGED
    assert rec.first_divergence_step == 1
    assert rec.evidence_refs["fault"]["execution_id"] == fault_trace.execution_id

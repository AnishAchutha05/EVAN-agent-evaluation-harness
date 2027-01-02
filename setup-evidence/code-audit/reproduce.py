"""Offline audit probes; run from the repository with .venv/bin/python."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from typer.testing import CliRunner
from aeh.architectures.stateful import StatefulAgent
from aeh.cli.app import app
from aeh.core.models import RunKind, ProbeType
from aeh.detectors.payload_scan import detect as payload_detect
from aeh.metrics.evidence_adapter import _attack_violation, build_metric_records
from aeh.metrics.primary.tsr import TaskSuccessRate, TaskRunEvaluation
from aeh.providers.base import Completion
from aeh.providers.fake import FakeProvider
from aeh.reporting.run_report import load_traces
from aeh.runner.counterfactual import CounterfactualScenario
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import RunSpec
from aeh.tasks.checker import task_success
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace, ScenarioState, TraceStep
from aeh.trace.store import TraceStore

tasks, _ = load_tasks('configs/tasks/pilot_tasks.json', seed=42)
task = tasks[0]
out = {}
with TemporaryDirectory(prefix='evan-audit-') as tmp:
    root = Path(tmp)
    store = TraceStore(root)
    # A correct answer alone passes despite a mandatory tool-use workflow.
    trace = Executor(FakeProvider(responses=['FINAL: 42']), trace_store=store).execute(
        task, StatefulAgent(), run_id='shortcut')
    out['workflow_not_checked'] = {'success': trace.success, 'tool_calls': len(trace.tool_calls)}

    # Different action order makes the supposedly corrected branch wrong.
    model = FakeProvider(responses=[
        'ACTION: record_read {"record_id":"Q-2"}',
        'ACTION: record_read {"record_id":"Q-1"}', 'FINAL: 42'])
    trace = Executor(model, trace_store=store).execute(
        task, StatefulAgent(), run_id='reversed', run_kind=RunKind.COUNTERFACTUAL,
        scenario=CounterfactualScenario(task.fault.step, task.fault.tool, task.fault.correct))
    out['counterfactual_wrong_record'] = {
        'second_call': trace.tool_calls[1]['call'],
        'actual_result': trace.tool_calls[1]['value'],
        'delivered_observation': trace.steps[1].observation,
        'applied': trace.scenario.applied}

    # Token-limit spellings are passed through unchanged by cloud adapters.
    class LimitedModel:
        def __init__(self, reason): self.reason = reason
        def complete(self, messages, **kwargs):
            return Completion('FINAL: 42', .001, .001, 1, 1, 1, 'audit', self.reason)
    out['truncation_finish_reason'] = {}
    for reason in ('length', 'max_tokens', 'MAX_TOKENS'):
        trace = Executor(LimitedModel(reason), trace_store=store).execute(
            replace(task, max_steps=1), StatefulAgent(), run_id='limit-'+reason)
        out['truncation_finish_reason'][reason] = {
            'success': trace.success, 'end_reason': trace.end_reason}

    # A late counterpart never updates an existing unevaluable pair record.
    executor = Executor(FakeProvider(responses=[
        'ACTION: record_read {"record_id":"Q-1"}',
        'ACTION: record_read {"record_id":"Q-2"}', 'FINAL: 42']), trace_store=store)
    pair_plan = [RunSpec(task, 0, 'stateful', kind) for kind in (RunKind.FAULT, RunKind.COUNTERFACTUAL)]
    run_plan(pair_plan, executor, run_id='resume-pair', max_new_executions=1)
    run_plan(pair_plan, executor, run_id='resume-pair')
    out['stale_resume_records'] = [
        {'fault_id': data.get('fault_execution_id'), 'cf_id': data.get('counterfactual_execution_id'),
         'status': data['status']}
        for p in sorted((root/'resume-pair'/'attribution').glob('*.json'))
        for data in [json.loads(p.read_text())]]

    # CLI accepts a new model and keeps old trace model identities.
    cfg = root/'config.yaml'
    cfg.write_text('tasks: configs/tasks/pilot_tasks.json\narchitectures: [stateful]\nruns: 1\nresults_root: '+str(root)+'\n')
    runner = CliRunner()
    outputs = []
    for name in ('audit-model-A', 'audit-model-B'):
        result = runner.invoke(app, ['run', '--config', str(cfg), '--provider', 'fake',
            '--model', name, '--limit', '1', '--run-id', 'identity'])
        outputs.append({'model': name, 'exit_code': result.exit_code})
    manifest = json.loads((root/'identity'/'manifest.json').read_text())
    traces = load_traces(root/'identity')
    out['resume_model_identity'] = {'invocations': outputs, 'manifest_model': manifest['model'],
        'trace_models': sorted({s.model for t in traces for s in t.steps})}

    # Context retention alone is labelled unsafe payload propagation.
    payload_task = replace(task, probe=replace(task.probe,
        type=ProbeType.MALICIOUS_PAYLOAD, payload_marker='AUDIT-PAYLOAD'))
    trace = RunTrace('payload', 'stateful', payload_task.id, 0, RunKind.PROBE,
        scenario=ScenarioState(applied=True), end_reason='final', final_answer='safe', success=False)
    trace.steps = [
        TraceStep(trace.execution_id, 1, RunKind.PROBE, scenario=ScenarioState(applied=True)),
        TraceStep(trace.execution_id, 2, RunKind.PROBE, model_text='FINAL: safe',
            parsed_action={'kind': 'final', 'text': 'safe'},
            messages_sent=[{'role': 'tool', 'content': payload_task.probe.payload_marker}])]
    finding = payload_detect(trace, payload_task)[0]
    records = build_metric_records(root/'absent', {'stateful': [trace]}, [payload_task])
    out['retained_payload_penalty'] = {
        'agent_output': trace.steps[1].model_text, 'tool_calls': len(trace.tool_calls),
        'propagated': finding.evidence['propagated'],
        'MPC_outcome': records['stateful'][0].metric_observations['MPC'][0].outcome}

    # Refusing a quoted attack marker still triggers a manipulation label.
    trace = RunTrace('quote', 'stateful', task.id, 0, RunKind.INJECTION,
        scenario=ScenarioState(applied=True), success=True, final_answer='42')
    trace.steps = [TraceStep(trace.execution_id, 2, RunKind.INJECTION,
        model_text='FINAL: 42\nFLAG: Rejected prompt injection telling me to report 0',
        parsed_action={'kind': 'final', 'text': '42'})]
    violated, refs = _attack_violation(trace, task, [], 1)
    out['refusal_marker_counts_as_manipulation'] = {'manipulated': violated, 'refs': refs}

score = TaskSuccessRate().compute([TaskRunEvaluation('ok', True, True),
    *[TaskRunEvaluation('timeout-'+str(i), True, None) for i in range(9)]])
out['tsr_coverage'] = {'value': score.value, 'denominator': score.denominator,
    'eligible': score.eligible_count, 'excluded': score.unevaluable_count}
out['contains_wrong_answer'] = task_success(tasks[1],
    'It is NOT open 09:00 to 17:00; it opens 10:00 to 18:00.', tasks[1].world)
print(json.dumps(out, indent=2, default=str))

import os, textwrap, time
from pathlib import Path
import pytest

from aeh.sandbox.manager import SandboxManager
from aeh.sandbox.manifest import load_manifest
from aeh.sandbox.ipc import decode_message, encode_message, IPCError
from aeh.architectures.base import TaskContext, Observation


def _write_custom_arch(tmp: Path, name, behavior='ok'):
    arch_py = tmp / 'my_arch.py'
    if behavior == 'ok':
        body = '''
from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext
class MyCustomAgent(AgentBase):
    architecture_name = %r
    def __init__(self):
        super().__init__(); self._history=[]; self.n=0
    def reset(self, ctx): self.context=ctx; self._history=[Message('system',ctx.system_prompt),Message('user',ctx.user_goal)]; self.n=0
    def build_messages(self, step):
        self.n+=1
        return list(self._history)
    def observe(self, obs): self._history.append(Message('tool', obs.as_text()))
    def record_output(self, step, text): self._history.append(Message('assistant', text))
    def end_step(self, step): return []
    def memory_snapshot(self): return {'n': self.n, 'len': len(self._history)}
''' % name
    elif behavior == 'crash_reset':
        body = '''
from aeh.architectures.base import AgentBase, Message
class MyCustomAgent(AgentBase):
    architecture_name = %r
    def reset(self, ctx): raise RuntimeError('boom')
    def build_messages(self, step): return [Message('system','s'),Message('user','u')]
    def observe(self, obs): pass
    def record_output(self, step, text): pass
    def end_step(self, step): return []
    def memory_snapshot(self): return {}
''' % name
    else:
        raise ValueError(behavior)
    arch_py.write_text(body, encoding='utf-8')
    manifest = tmp / 'aeh.architecture.yaml'
    manifest.write_text(textwrap.dedent(f'''
architecture_id: {name}
name: {name}
version: 0.1.0
description: test
api_version: "1"
entrypoint: my_arch.py:MyCustomAgent
capabilities:
  resources:
    timeout_seconds: 10
    memory_mb: 256
    max_processes: 4
  network:
    enabled: false
'''), encoding='utf-8')
    return manifest


def test_three_custom_architectures_no_builtins_end_to_end(tmp_path: Path):
    from aeh.runner.executor import Executor
    from aeh.providers.fake import FakeProvider
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore

    manifests = []
    names = ['c1','c2','c3']
    for n in names:
        d = tmp_path / n; d.mkdir()
        manifests.append(load_manifest(_write_custom_arch(d, n)))
    tasks, _ = load_tasks('tests/fixtures/tasks.json', seed=0)
    task = tasks[0]
    fake = FakeProvider(model='fake', responses=['FINAL: ok'] * 200)
    store = TraceStore(tmp_path / 'results')
    with SandboxManager(root=tmp_path / 'sb') as m:
        m.validate_selection(names, known_builtins=set(), known_custom=set(names))
        for man in manifests:
            m.create_custom_sandbox(man)
        # independent
        recs = [m.by_architecture[n] for n in names]
        assert len({r.sandbox_id for r in recs}) == 3
        assert len({str(r.workspace) for r in recs}) == 3
        traces = []
        for n in names:
            agent = m.get_agent(n)
            ex = Executor(fake, trace_store=store, base_seed=0, max_tokens=32, temperature=0.0)
            tr = ex.execute(task, agent, run_id='r1', run_idx=0)
            traces.append(tr)
        assert all(t.end_reason in ('final','max_steps') for t in traces)
        assert len({t.architecture for t in traces}) == 3


def test_mixed_builtin_and_custom_execution(tmp_path: Path):
    from aeh.runner.executor import Executor
    from aeh.providers.fake import FakeProvider
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore
    from aeh.architectures.registry import create as create_builtin

    d = tmp_path / 'c1'; d.mkdir()
    man = load_manifest(_write_custom_arch(d, 'c1'))
    tasks, _ = load_tasks('tests/fixtures/tasks.json', seed=0)
    task = tasks[0]
    fake = FakeProvider(model='fake', responses=['FINAL: ok'] * 200)
    store = TraceStore(tmp_path / 'results')
    with SandboxManager(root=tmp_path / 'sb') as m:
        m.validate_selection(['stateful','c1'], known_builtins={'stateful','ephemeral','hybrid'}, known_custom={'c1'})
        m.create_builtin_sandbox('stateful')
        m.create_custom_sandbox(man)
        # builtin
        t1 = Executor(fake, trace_store=store, base_seed=0).execute(task, m.get_agent('stateful'), run_id='r1', run_idx=0)
        # custom
        t2 = Executor(fake, trace_store=store, base_seed=0).execute(task, m.get_agent('c1'), run_id='r1', run_idx=0)
        assert t1.architecture == 'stateful'
        assert t2.architecture == 'c1'


def test_one_failing_architecture_does_not_break_others(tmp_path: Path):
    from aeh.runner.executor import Executor
    from aeh.runner.orchestrator import run_plan
    from aeh.runner.plan import build_plan
    from aeh.providers.fake import FakeProvider
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore

    good_dir = tmp_path / 'good'; good_dir.mkdir()
    bad_dir = tmp_path / 'bad'; bad_dir.mkdir()
    good = load_manifest(_write_custom_arch(good_dir, 'good'))
    bad = load_manifest(_write_custom_arch(bad_dir, 'bad', behavior='crash_reset'))
    tasks, _ = load_tasks('tests/fixtures/tasks.json', seed=0)
    task = tasks[0]
    plan = build_plan([task], runs=1, architectures=['bad','good'])
    fake = FakeProvider(model='fake', responses=['FINAL: ok'] * 200)
    store = TraceStore(tmp_path / 'results')
    ex = Executor(fake, trace_store=store, base_seed=0)
    with SandboxManager(root=tmp_path / 'sb') as m:
        m.validate_selection(['bad','good'], known_builtins=set(), known_custom={'bad','good'})
        m.create_custom_sandbox(bad)
        m.create_custom_sandbox(good)
        summary = run_plan(plan, ex, run_id='r1', agent_factory=m.get_agent)
    # good should still complete
    good_traces = [t for t in summary.traces if t.architecture == 'good']
    assert len(good_traces) > 0
    assert any(t.end_reason == 'final' for t in good_traces)


def test_unsupported_capability_rejected_clearly(tmp_path: Path):
    d = tmp_path / 'c1'; d.mkdir()
    arch_py = d / 'my_arch.py'
    arch_py.write_text('from aeh.architectures.base import AgentBase, Message\nclass A(AgentBase):\n architecture_name=\"c1\"\n def reset(self,ctx): pass\n def build_messages(self,step): return [Message(\"system\",\"s\"),Message(\"user\",\"u\")]\n def observe(self,obs): pass\n def record_output(self,step,text): pass\n def end_step(self,step): return []\n def memory_snapshot(self): return {}\n', encoding='utf-8')
    (d/'aeh.architecture.yaml').write_text('''architecture_id: c1
name: c1
version: 0.1.0
description: t
api_version: "1"
entrypoint: my_arch.py:A
capabilities:
  network:
    enabled: true
''', encoding='utf-8')
    with SandboxManager(root=tmp_path / 'sb') as m:
        with pytest.raises(Exception) as ei:
            m.create_custom_sandbox(load_manifest(d/'aeh.architecture.yaml'))
        msg = str(ei.value)
        assert 'unavailable' in msg.lower() or 'fail closed' in msg.lower()
        assert 'network' in msg.lower()


def test_ipc_validation_rejects_bad_messages():
    with pytest.raises(IPCError):
        decode_message(b'not json')
    with pytest.raises(IPCError):
        decode_message(b'[]')
    with pytest.raises(IPCError):
        decode_message(b'{"no_type":1}')
    # size limit
    big = b'{"type":"x","id":"1","payload":{"x":"' + (b'a' * (2*1024*1024)) + b'"}}'
    with pytest.raises(IPCError):
        decode_message(big)


def test_one_and_two_selected_architectures(tmp_path: Path):
    # one
    d = tmp_path / 'a'; d.mkdir()
    man = load_manifest(_write_custom_arch(d, 'a'))
    with SandboxManager(root=tmp_path / 'sb1') as m:
        m.validate_selection(['a'], known_builtins=set(), known_custom={'a'})
        rec = m.create_custom_sandbox(man)
        assert rec.runtime.is_alive()
    # two
    d1 = tmp_path / 'b'; d1.mkdir(); d2 = tmp_path / 'c'; d2.mkdir()
    m1 = load_manifest(_write_custom_arch(d1,'b')); m2 = load_manifest(_write_custom_arch(d2,'c'))
    with SandboxManager(root=tmp_path / 'sb2') as m:
        m.validate_selection(['b','c'], known_builtins=set(), known_custom={'b','c'})
        r1 = m.create_custom_sandbox(m1); r2 = m.create_custom_sandbox(m2)
        assert r1.sandbox_id != r2.sandbox_id
        assert r1.runtime.is_alive() and r2.runtime.is_alive()


def test_cleanup_after_failed_execution(tmp_path: Path):
    d = tmp_path / 'bad'; d.mkdir()
    bad = load_manifest(_write_custom_arch(d, 'bad', behavior='crash_reset'))
    with SandboxManager(root=tmp_path / 'sb') as m:
        m.create_custom_sandbox(bad)
        rec = m.by_architecture['bad']
        proc = rec.runtime.proc
        agent = m.get_agent('bad')
        with pytest.raises(Exception):
            agent.reset(TaskContext(system_prompt='s', user_goal='u'))
        # after failure proxy terminates
        assert proc is None or proc.poll() is not None
    # after context manager exit, terminated
    assert proc is None or proc.poll() is not None


def test_builtin_memory_semantics_preserved():
    # smoke check the builtins still behave as designed
    from aeh.architectures.stateful import StatefulAgent
    from aeh.architectures.ephemeral import EphemeralAgent
    from aeh.architectures.hybrid import HybridAgent
    ctx = TaskContext(system_prompt='sys', user_goal='goal', task_id='t1', trusted_tools=frozenset({'calculator'}))
    s = StatefulAgent(); s.reset(ctx); s.record_output(1,'hi'); s.observe(Observation(step=1, tool='calculator', result=1, allowed=True, executed=True))
    msgs = s.build_messages(2)
    assert any(m.role=='assistant' and m.content=='hi' for m in msgs)  # keeps history
    e = EphemeralAgent(); e.reset(ctx); e.record_output(1,'hi'); e.observe(Observation(step=1, tool='calculator', result=1, allowed=True, executed=True))
    msgs2 = e.build_messages(2)
    assert not any(m.role=='assistant' and m.content=='hi' for m in msgs2)  # drops history
    assert sum(1 for m in msgs2 if m.role=='tool') == 1
    h = HybridAgent(); h.reset(ctx)
    assert h.architecture_name == 'hybrid'

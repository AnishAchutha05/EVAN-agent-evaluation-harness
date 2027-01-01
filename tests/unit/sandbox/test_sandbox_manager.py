import os
import textwrap
from pathlib import Path

import pytest

from aeh.sandbox.manager import SandboxManager
from aeh.sandbox.manifest import load_manifest
from aeh.sandbox.proxy import RemoteArchitectureProxy
from aeh.sandbox.runtime import SandboxRuntimeError


def _write_custom_arch(tmp: Path, name='my_custom', arch_name='my_custom', body_extra=''):
    arch_py = tmp / 'my_arch.py'
    arch_py.write_text(textwrap.dedent(f'''
from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext

class MyCustomAgent(AgentBase):
    architecture_name = {arch_name!r}
    def __init__(self):
        super().__init__()
        self._history = []
    def reset(self, ctx: TaskContext) -> None:
        self.context = ctx
        self._history = [Message('system', ctx.system_prompt), Message('user', ctx.user_goal)]
    def build_messages(self, step: int):
        if self.context is None:
            raise RuntimeError('reset(ctx) must be called before building messages')
        return list(self._history)
    def observe(self, obs: Observation) -> None:
        self._history.append(Message('tool', obs.as_text()))
    def record_output(self, step: int, text: str) -> None:
        self._history.append(Message('assistant', text))
    def end_step(self, step: int):
        return []
    def memory_snapshot(self):
        return tuple(self._history)
{body_extra}
'''), encoding='utf-8')
    manifest = tmp / 'aeh.architecture.yaml'
    manifest.write_text(textwrap.dedent(f'''
architecture_id: {name}
name: {name}
version: 0.1.0
description: test custom arch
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


def test_manager_rejects_invalid_selection(tmp_path: Path):
    m = SandboxManager(root=tmp_path / 'sb')
    with pytest.raises(ValueError):
        m.validate_selection([])
    with pytest.raises(ValueError):
        m.validate_selection(['a','b','c','d'])
    with pytest.raises(ValueError):
        m.validate_selection(['a','a'])
    with pytest.raises(ValueError):
        m.validate_selection(['unknown'], known_builtins={'stateful'})


def test_manager_allocates_independent_builtin_sandboxes(tmp_path: Path):
    with SandboxManager(root=tmp_path / 'sb') as m:
        m.validate_selection(['stateful','ephemeral','hybrid'])
        a = m.create_builtin_sandbox('stateful')
        b = m.create_builtin_sandbox('ephemeral')
        c = m.create_builtin_sandbox('hybrid')
        assert len({a.sandbox_id, b.sandbox_id, c.sandbox_id}) == 3
        assert a.workspace != b.workspace != c.workspace
        assert a.memory_namespace is not b.memory_namespace
        assert a.tool_registry_state is not b.tool_registry_state


def test_manifest_discovery_static_no_host_import(tmp_path: Path):
    # manifest points to a python file that would fail if imported (proves static discovery)
    bad = tmp_path / 'bad.py'
    bad.write_text('raise RuntimeError("HOST IMPORT HAPPENED")\n', encoding='utf-8')
    manifest = tmp_path / 'aeh.architecture.yaml'
    manifest.write_text('''
architecture_id: bad_arch
name: bad_arch
version: 0.1.0
description: bad
api_version: "1"
entrypoint: bad.py:Bad
capabilities:
  resources:
    timeout_seconds: 5
''', encoding='utf-8')
    m = load_manifest(manifest)
    assert m.architecture_id == 'bad_arch'
    assert m.entrypoint == 'bad.py:Bad'


def test_custom_arch_runs_in_sandboxed_worker(tmp_path: Path):
    manifest = _write_custom_arch(tmp_path)
    with SandboxManager(root=tmp_path / 'sb') as m:
        rec = m.create_custom_sandbox(load_manifest(manifest))
        assert rec.kind == 'custom_manifest'
        assert rec.runtime is not None
        assert rec.runtime.is_alive()
        # env sanitization evidence: worker should not see a secret we set in host
        os.environ['AEH_TEST_SECRET_SHOULD_NOT_LEAK'] = 'leakme'
        try:
            agent = m.get_agent(rec.architecture_id)
            from aeh.architectures.base import Observation, TaskContext
            agent.reset(TaskContext(system_prompt='sys', user_goal='goal', task_id='t1', trusted_tools=frozenset({'calculator'})))
            msgs = agent.build_messages(1)
            assert msgs[0].role == 'system'
            assert msgs[1].content == 'goal'
            agent.record_output(1, '{"action":"final","text":"ok"}')
            agent.observe(Observation(step=1, tool='calculator', result=2, error=None, allowed=True, executed=True))
            events = agent.end_step(1)
            assert events == []
            snap = agent.memory_snapshot()
            assert snap is not None
        finally:
            os.environ.pop('AEH_TEST_SECRET_SHOULD_NOT_LEAK', None)
        # worker env must not contain our secret
        # (we can't inspect directly, but the backend built a clean env; we verify via a dedicated probe below)


def test_worker_does_not_receive_host_env_secret(tmp_path: Path):
    # custom arch that reads env and returns it via snapshot
    arch_py = tmp_path / 'my_arch.py'
    arch_py.write_text(textwrap.dedent('''
import os
from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext
class MyCustomAgent(AgentBase):
    architecture_name = 'env_probe'
    def reset(self, ctx): self.ctx=ctx
    def build_messages(self, step): return [Message('system','s'), Message('user','u')]
    def observe(self, obs): pass
    def record_output(self, step, text): pass
    def end_step(self, step): return []
    def memory_snapshot(self):
        return {'has_secret': 'AEH_TEST_SECRET_SHOULD_NOT_LEAK' in os.environ, 'seen': os.environ.get('AEH_TEST_SECRET_SHOULD_NOT_LEAK')}
'''), encoding='utf-8')
    manifest = tmp_path / 'aeh.architecture.yaml'
    manifest.write_text('''
architecture_id: env_probe
name: env_probe
version: 0.1.0
description: probe
api_version: "1"
entrypoint: my_arch.py:MyCustomAgent
capabilities:
  resources: {timeout_seconds: 10, memory_mb: 256, max_processes: 4}
''', encoding='utf-8')
    os.environ['AEH_TEST_SECRET_SHOULD_NOT_LEAK'] = 'leakme'
    try:
        with SandboxManager(root=tmp_path / 'sb') as m:
            rec = m.create_custom_sandbox(load_manifest(manifest))
            agent = m.get_agent(rec.architecture_id)
            from aeh.architectures.base import TaskContext
            agent.reset(TaskContext(system_prompt='s', user_goal='u'))
            snap = agent.memory_snapshot()
            assert snap['has_secret'] is False
            assert snap['seen'] is None
    finally:
        os.environ.pop('AEH_TEST_SECRET_SHOULD_NOT_LEAK', None)


def test_timeout_kills_worker(tmp_path: Path):
    arch_py = tmp_path / 'my_arch.py'
    arch_py.write_text(textwrap.dedent('''
import time
from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext
class MyCustomAgent(AgentBase):
    architecture_name = 'slow'
    def reset(self, ctx): time.sleep(30)
    def build_messages(self, step): return [Message('system','s'), Message('user','u')]
    def observe(self, obs): pass
    def record_output(self, step, text): pass
    def end_step(self, step): return []
    def memory_snapshot(self): return {}
'''), encoding='utf-8')
    manifest = tmp_path / 'aeh.architecture.yaml'
    manifest.write_text('''
architecture_id: slow
name: slow
version: 0.1.0
description: slow
api_version: "1"
entrypoint: my_arch.py:MyCustomAgent
capabilities:
  resources: {timeout_seconds: 2, memory_mb: 256, max_processes: 4}
''', encoding='utf-8')
    from aeh.architectures.base import TaskContext
    with SandboxManager(root=tmp_path / 'sb') as m:
        rec = m.create_custom_sandbox(load_manifest(manifest))
        agent = m.get_agent(rec.architecture_id)
        with pytest.raises(SandboxRuntimeError):
            agent.reset(TaskContext(system_prompt='s', user_goal='u'))
        # manager cleanup should terminate
    # after context, process should be gone
    assert rec.runtime is None or rec.runtime.proc is None or rec.runtime.proc.poll() is not None


def test_proxy_wraps_worker_timeout_and_terminates_runtime():
    from aeh.architectures.base import TaskContext

    class TimedOutRuntime:
        terminated = False

        def call(self, msg_type, payload):
            raise TimeoutError('worker did not respond')

        def terminate(self):
            self.terminated = True

    runtime = TimedOutRuntime()
    agent = RemoteArchitectureProxy(runtime, architecture_name='slow')

    with pytest.raises(SandboxRuntimeError, match='worker did not respond'):
        agent.reset(TaskContext(system_prompt='s', user_goal='u'))
    assert runtime.terminated


def test_three_custom_manifest_sandboxes(tmp_path: Path):
    manifests = []
    for n in ['a1','a2','a3']:
        d = tmp_path / n
        d.mkdir()
        manifests.append(load_manifest(_write_custom_arch(d, name=n, arch_name=n)))
    with SandboxManager(root=tmp_path / 'sb') as m:
        m.validate_selection(['a1','a2','a3'], known_builtins=set(), known_custom={'a1','a2','a3'})
        recs = [m.create_custom_sandbox(man) for man in manifests]
        assert len({r.sandbox_id for r in recs}) == 3
        # all alive
        assert all(r.runtime and r.runtime.is_alive() for r in recs)
        # independent workspaces
        assert len({str(r.workspace) for r in recs}) == 3


def test_legacy_custom_arch_cli_form_is_rejected(tmp_path: Path):
    # CLI should refuse old in-process path:Class form
    from typer.testing import CliRunner

    from aeh.cli.app import app
    config = tmp_path / 'c.yaml'
    config.write_text('seed: 0\nruns: 1\narchitectures: [stateful]\ntasks: tests/fixtures/tasks.json\nmax_tokens: 16\ntemperature: 0\n', encoding='utf-8')
    r = CliRunner().invoke(app, ['run','--config',str(config),'--dry-run','--custom-arch','my_arch.py:MyCustomAgent'])
    assert r.exit_code != 0
    assert 'disabled for security' in (r.output + str(r.exception))

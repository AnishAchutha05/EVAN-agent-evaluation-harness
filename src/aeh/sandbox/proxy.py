from __future__ import annotations

from typing import Any

from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext
from aeh.sandbox.runtime import SandboxRuntime, SandboxRuntimeError


class RemoteArchitectureProxy(AgentBase):
    """Host-side proxy that runs the real architecture in a sandboxed worker process."""

    def __init__(self, runtime: SandboxRuntime, *, architecture_name: str) -> None:
        super().__init__()
        self.runtime = runtime
        self.architecture_name = architecture_name
        self._last_snapshot: Any = None

    def _call(self, msg_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            resp = self.runtime.call(msg_type, payload)
        except TimeoutError as exc:
            # make sure a worker that exceeded its deadline is terminated/cleaned
            self.runtime.terminate()
            raise SandboxRuntimeError(str(exc)) from exc
        except Exception:
            # make sure a dead worker is terminated/cleaned
            self.runtime.terminate()
            raise
        return resp.get('payload') or {}

    def reset(self, ctx: TaskContext) -> None:
        self.context = ctx
        self._call('reset', {'ctx': {
            'system_prompt': ctx.system_prompt,
            'user_goal': ctx.user_goal,
            'task_id': ctx.task_id,
            'trusted_tools': sorted(ctx.trusted_tools),
        }})

    def build_messages(self, step: int) -> list[Message]:
        payload = self._call('build_messages', {'step': step})
        msgs = payload.get('messages') or []
        return [Message(role=str(m.get('role', '')), content=str(m.get('content', ''))) for m in msgs]

    def observe(self, obs: Observation) -> None:
        self._call('observe', {'observation': {
            'step': obs.step,
            'tool': obs.tool,
            'result': obs.result,
            'error': obs.error,
            'allowed': obs.allowed,
            'executed': obs.executed,
        }})

    def record_output(self, step: int, text: str) -> None:
        self._call('record_output', {'step': step, 'text': text})

    def end_step(self, step: int) -> list[MemoryEvent]:
        payload = self._call('end_step', {'step': step})
        events = payload.get('events') or []
        return [MemoryEvent(
            kind=str(e.get('kind', '')),
            step=int(e.get('step', step)),
            content=str(e.get('content', '')),
            source=str(e.get('source', '')),
            digest=str(e.get('digest', '')),
            reason=str(e.get('reason', '')),
        ) for e in events]

    def memory_snapshot(self) -> object:
        payload = self._call('memory_snapshot', {})
        snap = payload.get('snapshot')
        self._last_snapshot = snap
        return snap

    def shutdown(self) -> None:
        try:
            if self.runtime.is_alive():
                try:
                    self.runtime.call('shutdown', {}, timeout=2.0)
                except Exception:  # noqa: BLE001,S110
                    pass
        finally:
            self.runtime.terminate()

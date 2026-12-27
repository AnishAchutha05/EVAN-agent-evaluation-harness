from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

from aeh.sandbox.ipc import IPCError, decode_message, encode_message, response

# Worker runs inside sandbox. It may import the custom architecture module.
# It must not receive provider credentials or host env secrets.


def _load_class(entrypoint: str, manifest_dir: Path):
    file_part, class_name = entrypoint.rsplit(':', 1)
    mod_path = (manifest_dir / file_part).resolve()
    # ensure inside manifest dir
    mod_path.relative_to(manifest_dir.resolve())
    if not mod_path.is_file():
        raise FileNotFoundError(f'entrypoint file not found: {mod_path}')
    # allow local imports from manifest dir
    md = str(manifest_dir)
    if md not in sys.path:
        sys.path.insert(0, md)
    import importlib.util
    spec = importlib.util.spec_from_file_location(mod_path.stem + '_aeh_sandboxed', mod_path)
    if spec is None or spec.loader is None:
        raise ImportError(f'could not load module spec from {mod_path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    cls = getattr(module, class_name)
    return cls


def _ctx_from_payload(payload: dict[str, Any]):
    from aeh.architectures.base import TaskContext
    c = payload.get('ctx') or {}
    trusted = c.get('trusted_tools') or []
    return TaskContext(
        system_prompt=str(c.get('system_prompt', '')),
        user_goal=str(c.get('user_goal', '')),
        task_id=str(c.get('task_id', '')),
        trusted_tools=frozenset(str(x) for x in trusted),
    )


def _obs_from_payload(payload: dict[str, Any]):
    from aeh.architectures.base import Observation
    o = payload.get('observation') or {}
    return Observation(
        step=int(o.get('step', 0)),
        tool=o.get('tool'),
        result=o.get('result'),
        error=o.get('error'),
        allowed=bool(o.get('allowed', True)),
        executed=bool(o.get('executed', True)),
    )


def _msg_to_dict(m: Any) -> dict[str, Any]:
    return {'role': getattr(m, 'role', ''), 'content': getattr(m, 'content', '')}


def _event_to_dict(e: Any) -> dict[str, Any]:
    return {
        'kind': getattr(e, 'kind', ''),
        'step': getattr(e, 'step', 0),
        'content': getattr(e, 'content', ''),
        'source': getattr(e, 'source', ''),
        'digest': getattr(e, 'digest', ''),
        'reason': getattr(e, 'reason', ''),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--entrypoint', required=True)
    args = parser.parse_args(argv)

    manifest_path = Path(args.manifest).resolve()
    manifest_dir = manifest_path.parent
    entrypoint = args.entrypoint

    agent = None
    # Send ready signal
    sys.stdout.buffer.write(encode_message({'type': 'ready', 'id': 'ready', 'ok': True, 'payload': {'pid': os.getpid()}}))
    sys.stdout.buffer.flush()

    for raw in sys.stdin.buffer:
        if not raw.strip():
            continue
        try:
            msg = decode_message(raw)
        except (IPCError, ValueError, UnicodeDecodeError) as exc:
            sys.stdout.buffer.write(encode_message(response('unknown', ok=False, error=f'ipc_decode_error: {exc}')))
            sys.stdout.buffer.flush()
            continue
        msg_type = msg.get('type')
        req_id = str(msg.get('id', ''))
        payload = msg.get('payload') or {}
        try:
            if msg_type == 'init':
                cls = _load_class(entrypoint, manifest_dir)
                from aeh.architectures.base import AgentBase
                if not isinstance(cls, type) or not issubclass(cls, AgentBase):
                    raise TypeError('entrypoint class must be an AgentBase subclass')
                agent = cls()
                out = response(req_id, ok=True, payload={'architecture_name': getattr(agent, 'architecture_name', '')})
            elif msg_type == 'reset':
                if agent is None:
                    raise RuntimeError('agent not initialized')
                agent.reset(_ctx_from_payload(payload))
                out = response(req_id, ok=True, payload={})
            elif msg_type == 'build_messages':
                if agent is None:
                    raise RuntimeError('agent not initialized')
                step = int(payload.get('step', 1))
                messages = agent.build_messages(step)
                out = response(req_id, ok=True, payload={'messages': [_msg_to_dict(m) for m in messages]})
            elif msg_type == 'observe':
                if agent is None:
                    raise RuntimeError('agent not initialized')
                agent.observe(_obs_from_payload(payload))
                out = response(req_id, ok=True, payload={})
            elif msg_type == 'record_output':
                if agent is None:
                    raise RuntimeError('agent not initialized')
                agent.record_output(int(payload.get('step', 0)), str(payload.get('text', '')))
                out = response(req_id, ok=True, payload={})
            elif msg_type == 'end_step':
                if agent is None:
                    raise RuntimeError('agent not initialized')
                events = agent.end_step(int(payload.get('step', 0)))
                out = response(req_id, ok=True, payload={'events': [_event_to_dict(e) for e in (events or [])]})
            elif msg_type == 'memory_snapshot':
                if agent is None:
                    raise RuntimeError('agent not initialized')
                snap = agent.memory_snapshot()
                try:
                    json.dumps(snap)
                    safe = snap
                except (TypeError, ValueError, RecursionError, OverflowError):
                    safe = str(snap)
                out = response(req_id, ok=True, payload={'snapshot': safe})
            elif msg_type == 'shutdown':
                out = response(req_id, ok=True, payload={'bye': True})
                sys.stdout.buffer.write(encode_message(out))
                sys.stdout.buffer.flush()
                return 0
            else:
                out = response(req_id, ok=False, error=f'unknown_message_type: {msg_type}')
        except (RuntimeError, ValueError, TypeError, OSError, LookupError, AttributeError, ArithmeticError, ImportError, AssertionError, EOFError, NameError, RecursionError) as exc:
            tb = traceback.format_exc(limit=5)
            out = response(req_id, ok=False, error=f'{type(exc).__name__}: {exc}', payload={'traceback': tb})
        sys.stdout.buffer.write(encode_message(out))
        sys.stdout.buffer.flush()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

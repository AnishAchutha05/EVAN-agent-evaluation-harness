from __future__ import annotations

import contextlib
import queue
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aeh.sandbox.artifact import verify_custom_architecture_artifact
from aeh.sandbox.capabilities import (
    CapabilityProfile,
    default_granted,
    default_requested,
    validate_grantable,
)
from aeh.sandbox.ipc import decode_message, encode_message, request
from aeh.sandbox.manifest import ArchitectureManifest
from aeh.sandbox.windows_backend import WindowsJobObject, WindowsSandboxBackend


class SandboxRuntimeError(RuntimeError):
    pass


@dataclass
class SandboxRuntime:
    sandbox_id: str
    architecture_id: str
    manifest: ArchitectureManifest | None
    backend_name: str
    workspace: Path
    tmp_dir: Path
    capability_profile: CapabilityProfile
    proc: subprocess.Popen[bytes] | None = None
    job: WindowsJobObject | None = None
    enforced: dict[str, Any] = field(default_factory=dict)
    _stdout_queue: queue.Queue[dict[str, Any] | Exception] | None = None
    _reader_thread: threading.Thread | None = None
    _stderr_thread: threading.Thread | None = None
    stderr_tail: list[str] = field(default_factory=list)

    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def terminate(self) -> None:
        backend = WindowsSandboxBackend()
        backend.terminate(self.proc, self.job)
        self.proc = None
        self.job = None

    def _start_reader(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        q: queue.Queue[dict[str, Any] | Exception] = queue.Queue()
        self._stdout_queue = q

        def _read_stdout() -> None:
            try:
                assert self.proc is not None and self.proc.stdout is not None
                for line in self.proc.stdout:
                    if not line:
                        break
                    try:
                        q.put(decode_message(line))
                    except (OSError, RuntimeError, ValueError, UnicodeDecodeError) as exc:
                        q.put(exc)
            except (OSError, RuntimeError, ValueError) as exc:
                q.put(exc)

        def _read_stderr() -> None:
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                assert self.proc is not None and self.proc.stderr is not None
                for raw in self.proc.stderr:
                    try:
                        line = raw.decode('utf-8', errors='replace').rstrip()
                    except (UnicodeDecodeError, AttributeError, TypeError, ValueError):
                        line = repr(raw)
                    if line:
                        self.stderr_tail.append(line)
                        if len(self.stderr_tail) > 200:
                            self.stderr_tail = self.stderr_tail[-200:]

        self._reader_thread = threading.Thread(target=_read_stdout, daemon=True)
        self._reader_thread.start()
        self._stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        self._stderr_thread.start()

    def _recv(self, timeout: float) -> dict[str, Any]:
        if self._stdout_queue is None:
            raise SandboxRuntimeError('worker stdout reader not started')
        try:
            item = self._stdout_queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError(f'worker did not respond within {timeout}s') from exc
        if isinstance(item, Exception):
            raise SandboxRuntimeError(f'worker IPC error: {item}') from item
        return item

    def call(self, msg_type: str, payload: dict[str, Any] | None = None, *, timeout: float | None = None) -> dict[str, Any]:
        if self.proc is None or self.proc.stdin is None:
            raise SandboxRuntimeError('worker process is not running')
        req_id = uuid.uuid4().hex
        msg = request(msg_type, payload, request_id=req_id)
        raw = encode_message(msg)
        try:
            self.proc.stdin.write(raw)
            self.proc.stdin.flush()
        except Exception as exc:
            raise SandboxRuntimeError(f'failed to send to worker: {exc}') from exc
        deadline = time.time() + (timeout if timeout is not None else self.capability_profile.timeout_seconds)
        while True:
            remaining = max(0.01, deadline - time.time())
            resp = self._recv(timeout=remaining)
            if resp.get('type') == 'ready':
                # ignore extra ready messages
                continue
            if resp.get('id') != req_id:
                # ignore stale/unexpected message; continue waiting
                if time.time() > deadline:
                    raise TimeoutError('timed out waiting for matching worker response')
                continue
            if not resp.get('ok', False):
                err = resp.get('error') or 'worker error'
                raise SandboxRuntimeError(str(err))
            return resp


def launch_custom_worker(
    *,
    sandbox_id: str,
    manifest: ArchitectureManifest,
    root: Path,
    python_executable: str | None = None,
    capability_profile: CapabilityProfile | None = None,
) -> SandboxRuntime:
    # Re-verify artifact identity immediately before launching the worker so
    # changes between resolution and execution fail closed.
    verify_custom_architecture_artifact(manifest)
    backend = WindowsSandboxBackend()
    if not backend.is_available():
        raise SandboxRuntimeError('Windows sandbox backend is not available on this platform (fail closed)')

    requested = default_requested() | (manifest.capabilities or {})
    granted = default_granted()
    # carry over safe resource caps from manifest capabilities if present
    caps = manifest.capabilities or {}
    res = caps.get('resources') if isinstance(caps.get('resources'), dict) else {}
    if isinstance(res.get('timeout_seconds'), (int, float)) and res['timeout_seconds'] > 0:
        granted['timeout_seconds'] = float(res['timeout_seconds'])
    if isinstance(res.get('memory_mb'), (int, float)) and res['memory_mb'] > 0:
        granted['memory_mb'] = int(res['memory_mb'])
    if isinstance(res.get('max_processes'), int) and res['max_processes'] > 0:
        granted['max_processes'] = int(res['max_processes'])
    net = caps.get('network') if isinstance(caps.get('network'), dict) else {}
    if net.get('enabled'):
        granted['network'] = {'enabled': True}
    if caps.get('host_filesystem') is True:
        granted['host_filesystem'] = True

    reasons = validate_grantable(granted, requested=requested)
    if reasons:
        raise SandboxRuntimeError(
            'capability profile cannot be provided safely in this phase: ' + '; '.join(reasons)
        )

    profile = capability_profile or CapabilityProfile(requested=requested, granted=granted, enforced={}, unavailable=[])
    ws = backend.prepare_workspace(root, sandbox_id)
    tmp_dir = root / 'sandboxes' / sandbox_id / 'tmp'
    py = python_executable or sys.executable
    cmd = [py, '-m', 'aeh.sandbox.worker', '--manifest', manifest.manifest_path, '--entrypoint', manifest.entrypoint]
    proc, job, enforced = backend.launch_worker(
        cmd=cmd,
        workspace=ws,
        tmp_dir=tmp_dir,
        memory_limit_bytes=profile.memory_limit_bytes,
        max_processes=profile.max_processes,
        timeout_seconds=profile.timeout_seconds,
    )
    runtime = SandboxRuntime(
        sandbox_id=sandbox_id,
        architecture_id=manifest.architecture_id,
        manifest=manifest,
        backend_name=backend.name,
        workspace=ws,
        tmp_dir=tmp_dir,
        capability_profile=CapabilityProfile(requested=requested, granted=granted, enforced=enforced),
        proc=proc,
        job=job,
        enforced=enforced,
    )
    runtime._start_reader()
    # wait for ready
    try:
        ready = runtime._recv(timeout=min(10.0, profile.timeout_seconds))
        if ready.get('type') != 'ready' or not ready.get('ok'):
            raise SandboxRuntimeError(f'worker did not report ready: {ready}')
        # init
        runtime.call('init', {'manifest_path': manifest.manifest_path, 'entrypoint': manifest.entrypoint}, timeout=min(10.0, profile.timeout_seconds))
    except Exception as exc:
        runtime.terminate()
        raise SandboxRuntimeError(f'failed to start sandboxed worker: {exc}') from exc
    return runtime

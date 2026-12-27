from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aeh.architectures.base import AgentBase
from aeh.architectures.registry import ArchitectureRegistry
from aeh.architectures.registry import registry as architecture_registry
from aeh.sandbox.artifact import verify_custom_architecture_artifact
from aeh.sandbox.capabilities import CapabilityProfile, default_granted, default_requested
from aeh.sandbox.manifest import ArchitectureManifest
from aeh.sandbox.proxy import RemoteArchitectureProxy
from aeh.sandbox.runtime import SandboxRuntime, SandboxRuntimeError, launch_custom_worker


@dataclass
class SandboxRecord:
    sandbox_id: str
    architecture_id: str
    kind: str  # 'builtin' | 'custom_manifest'
    backend: str
    manifest: ArchitectureManifest | None = None
    capability_profile: CapabilityProfile | None = None
    workspace: Path | None = None
    runtime: SandboxRuntime | None = None
    proxy: RemoteArchitectureProxy | None = None
    # independent app-level state namespaces (owned by this sandbox)
    memory_namespace: dict[str, Any] = field(default_factory=dict)
    tool_registry_state: dict[str, Any] = field(default_factory=dict)
    task_world_state: dict[str, Any] = field(default_factory=dict)


class SandboxManager:
    def __init__(self, root: str | Path = 'results/_sandboxes') -> None:
        self.root = Path(root)
        self.records: dict[str, SandboxRecord] = {}
        self.by_architecture: dict[str, SandboxRecord] = {}

    def validate_selection(self, architecture_ids: list[str], *, known_builtins: set[str] | None = None, known_custom: set[str] | None = None) -> None:
        if not architecture_ids:
            raise ValueError('at least one architecture must be selected')
        if len(architecture_ids) > 3:
            raise ValueError('at most 3 architectures can be selected (min 1, max 3)')
        if len(set(architecture_ids)) != len(architecture_ids):
            raise ValueError('architecture ids must be unique')
        known_b = known_builtins if known_builtins is not None else set(architecture_registry.names())
        known_c = known_custom or set()
        for arch_id in architecture_ids:
            if not arch_id or not str(arch_id).strip():
                raise ValueError('architecture id must not be empty')
            if arch_id not in known_b and arch_id not in known_c:
                raise ValueError(f'architecture is not registered/discovered: {arch_id}')

    def create_builtin_sandbox(self, architecture_id: str) -> SandboxRecord:
        if architecture_id in self.by_architecture:
            raise ValueError(f'duplicate architecture selection: {architecture_id}')
        sid = f'sbx-{uuid.uuid4().hex[:12]}'
        ws = self.root / 'sandboxes' / sid / 'workspace'
        ws.mkdir(parents=True, exist_ok=True)
        (self.root / 'sandboxes' / sid / 'tmp').mkdir(parents=True, exist_ok=True)
        rec = SandboxRecord(
            sandbox_id=sid,
            architecture_id=architecture_id,
            kind='builtin',
            backend='in_process_trusted_builtin',
            workspace=ws,
            capability_profile=CapabilityProfile(requested=default_requested(), granted=default_granted(), enforced={'trusted_builtin': True, 'os_isolation': False, 'app_state_isolated': True}),
        )
        self.records[sid] = rec
        self.by_architecture[architecture_id] = rec
        return rec

    def create_custom_sandbox(self, manifest: ArchitectureManifest) -> SandboxRecord:
        if manifest.architecture_id in self.by_architecture:
            raise ValueError(f'duplicate architecture selection: {manifest.architecture_id}')
        # Fail closed immediately before worker launch if artifact identity
        # changed after manifest resolution.
        verify_custom_architecture_artifact(manifest)
        sid = f'sbx-{uuid.uuid4().hex[:12]}'
        runtime = launch_custom_worker(sandbox_id=sid, manifest=manifest, root=self.root)
        proxy = RemoteArchitectureProxy(runtime, architecture_name=manifest.architecture_id)
        rec = SandboxRecord(
            sandbox_id=sid,
            architecture_id=manifest.architecture_id,
            kind='custom_manifest',
            backend=runtime.backend_name,
            manifest=manifest,
            capability_profile=runtime.capability_profile,
            workspace=runtime.workspace,
            runtime=runtime,
            proxy=proxy,
        )
        self.records[sid] = rec
        self.by_architecture[manifest.architecture_id] = rec
        return rec

    def get_agent(self, architecture_id: str, *, builtin_registry: ArchitectureRegistry = architecture_registry) -> AgentBase:
        rec = self.by_architecture.get(architecture_id)
        if rec is None:
            # fallback: builtin only (no manifest) - but must be explicitly registered
            return builtin_registry.create(architecture_id)
        if rec.kind == 'custom_manifest':
            if rec.proxy is None:
                raise SandboxRuntimeError('custom sandbox proxy not available')
            return rec.proxy
        return builtin_registry.create(architecture_id)

    def terminate_all(self) -> None:
        for rec in list(self.records.values()):
            if rec.proxy is not None:
                with contextlib.suppress(RuntimeError, OSError, ValueError):
                    rec.proxy.shutdown()
            if rec.runtime is not None:
                with contextlib.suppress(RuntimeError, OSError, ValueError):
                    rec.runtime.terminate()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.terminate_all()
        return False

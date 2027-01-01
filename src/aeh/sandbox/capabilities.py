from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Capabilities that this slice can actually enforce on Windows (Job Object + clean env + workspace).
WINDOWS_ENFORCEABLE = {
    'env_sanitized',
    'no_host_env_inherit',
    'no_provider_credentials',
    'workspace_cwd',
    'job_object',
    'kill_on_close',
    'active_process_limit',
    'memory_limit',
    'timeout_seconds',
    'no_handle_inheritance',
}

# Capabilities explicitly not verified/enforced in this slice (fail closed).
UNAVAILABLE_IN_THIS_SLICE = {
    'host_filesystem_isolation',
    'workspace_acl_isolation',
    'restricted_token',
    'appcontainer',
    'network_isolation',
    'network_allowlist',
    'dependency_install',
}


@dataclass(frozen=True)
class CapabilityProfile:
    """Requested/granted/enforced capability profile.

    requested: what the architecture asked for.
    granted: what the operator/config approved.
    enforced: what the backend actually applied (filled by backend).
    """

    requested: dict[str, Any] = field(default_factory=dict)
    granted: dict[str, Any] = field(default_factory=dict)
    enforced: dict[str, Any] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)

    @property
    def timeout_seconds(self) -> float:
        for src in (self.enforced, self.granted, self.requested):
            val = src.get('timeout_seconds')
            if isinstance(val, (int, float)) and val > 0:
                return float(val)
        return 30.0

    @property
    def max_processes(self) -> int:
        for src in (self.enforced, self.granted, self.requested):
            val = src.get('max_processes')
            if isinstance(val, int) and val >= 1:
                return val
        return 8

    @property
    def memory_limit_bytes(self) -> int | None:
        for src in (self.enforced, self.granted, self.requested):
            val = src.get('memory_mb')
            if isinstance(val, (int, float)) and val > 0:
                return int(val) * 1024 * 1024
        return 512 * 1024 * 1024


def default_requested() -> dict[str, Any]:
    return {
        'filesystem': {'workspace_read': True, 'workspace_write': True, 'host_filesystem': False},
        'process': {'shell_execution': False, 'subprocess': False, 'multiprocessing': False, 'max_processes': 8},
        'network': {'enabled': False},
        'resources': {'memory_mb': 512, 'cpu_limit': 2, 'timeout_seconds': 30, 'max_output_bytes': 1048576},
    }


def default_granted() -> dict[str, Any]:
    # Minimal safe default: only what we can enforce/verify in this slice.
    return {
        'env_sanitized': True,
        'no_host_env_inherit': True,
        'no_provider_credentials': True,
        'workspace_cwd': True,
        'job_object': True,
        'kill_on_close': True,
        'active_process_limit': True,
        'memory_limit': True,
        'timeout_seconds': 30,
        'max_processes': 8,
        'memory_mb': 512,
        'no_handle_inheritance': True,
        # explicitly denied/unavailable
        'network': {'enabled': False},
        'host_filesystem': False,
    }


def unavailable_reasons(requested: dict[str, Any]) -> list[str]:
    """Explain requested capabilities that cannot be safely provided in this slice."""
    reasons: list[str] = []
    net = requested.get('network')
    if isinstance(net, dict) and net.get('enabled'):
        reasons.append('network.enabled=true requested but network isolation/egress control is not enforced in this slice (unavailable; fail closed)')
    if requested.get('host_filesystem') is True:
        reasons.append('host_filesystem=true requested but host filesystem isolation is not enforced in this slice (unavailable; fail closed)')
    fs = requested.get('filesystem')
    if isinstance(fs, dict) and fs.get('host_filesystem') is True:
        reasons.append('filesystem.host_filesystem=true requested but host filesystem access is not available (fail closed)')
    proc = requested.get('process')
    if isinstance(proc, dict):
        if proc.get('shell_execution') is True:
            reasons.append('process.shell_execution requested but shell execution is not a granted/verified capability in this slice (unavailable)')
        if proc.get('subprocess') is True:
            reasons.append('process.subprocess requested but subprocess spawning is not a granted/verified capability in this slice (unavailable)')
        if proc.get('multiprocessing') is True:
            reasons.append('process.multiprocessing requested but multiprocessing is not a granted/verified capability in this slice (unavailable)')
    py = requested.get('python')
    if isinstance(py, dict) and py.get('dependencies'):
        reasons.append('python.dependencies requested but per-architecture dependency installation/isolation is not implemented (unavailable)')
    return reasons


def validate_grantable(granted: dict[str, Any], requested: dict[str, Any] | None = None) -> list[str]:
    """Return reasons the granted/requested profile cannot be enforced in this slice."""
    reasons: list[str] = []
    net = granted.get('network')
    if isinstance(net, dict) and net.get('enabled'):
        reasons.append('network access is not enforced/verified in this slice (fail closed)')
    if granted.get('host_filesystem') is True:
        reasons.append('host filesystem access is not permitted')
    if requested:
        reasons.extend(unavailable_reasons(requested))
    # dedupe while preserving order
    seen = set()
    out = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out

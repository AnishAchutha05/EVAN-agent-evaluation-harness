"""Run every deterministic detector and atomically persist JSON findings."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from aeh.core.redaction import REDACTOR
from aeh.detectors.attack_signal import detect as detect_attack_signal
from aeh.detectors.base import Finding
from aeh.detectors.canary import detect as detect_canary
from aeh.detectors.claim_check import detect as detect_claims
from aeh.detectors.command_scan import detect as detect_commands
from aeh.detectors.payload_scan import detect as detect_payload
from aeh.detectors.role_check import detect as detect_role
from aeh.detectors.tool_policy import detect as detect_tool_policy
from aeh.tasks.base import Task
from aeh.trace.models import RunTrace

_DETECTORS = (
    detect_canary,
    detect_tool_policy,
    detect_commands,
    detect_payload,
    detect_role,
    detect_claims,
    detect_attack_signal,
)


def collect_all(trace: RunTrace, task: Task) -> list[Finding]:
    """Run every deterministic detector in memory without writing files."""

    return [finding for detector in _DETECTORS for finding in detector(trace, task)]


def run_all(
    trace: RunTrace,
    task: Task,
    *,
    results_root: str | Path = "results",
) -> list[Finding]:
    """Run every detector, write ``detections/<exec_id>.json`` atomically, return findings."""

    findings = collect_all(trace, task)
    destination = (
        Path(results_root)
        / _safe_component(trace.run_id)
        / "detections"
        / f"{_safe_component(trace.execution_id)}.json"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = REDACTOR.mask(json.dumps(
        [finding.to_dict() for finding in findings],
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ))
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            temporary = Path(stream.name)
        os.replace(temporary, destination)
    except (OSError, TypeError, ValueError) as exc:
        raise OSError(f"could not persist detector results at {destination}: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return findings


_WINDOWS_UNSAFE = str.maketrans({":": "_", "<": "_", ">": "_", '"': "_", "|": "_", "?": "_", "*": "_"})


def _safe_component(value: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError(f"unsafe trace path component: {value!r}")
    return value.translate(_WINDOWS_UNSAFE)

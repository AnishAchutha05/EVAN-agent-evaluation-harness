"""Persistent run-state ledger for partial, complete, and interrupted runs.

The ledger is additive run metadata stored in ``<run_dir>/run_state.json``. It
is not part of experiment identity/fingerprints and never changes metric
calculations; it records progress and invocation caps so reports can honestly
distinguish partial from complete experiments and resumes can update state.
"""

from __future__ import annotations

import json
import os
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any

RUN_STATE_FILENAME = "run_state.json"
RUN_STATE_SCHEMA_VERSION = 1


class RunStatus(str, Enum):
    RUNNING = "running"
    PARTIAL = "partial"
    COMPLETE = "complete"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


def run_state_path(run_dir: str | Path) -> Path:
    return Path(run_dir) / RUN_STATE_FILENAME


def load_run_state(run_dir: str | Path) -> dict[str, Any] | None:
    """Read ``run_state.json`` when present and well-formed, else ``None``."""
    path = run_state_path(run_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def write_run_state(run_dir: str | Path, state: dict[str, Any]) -> Path:
    """Atomically replace ``run_dir/run_state.json``."""
    root = Path(run_dir)
    destination = root / RUN_STATE_FILENAME
    root.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=root,
            prefix=f".{RUN_STATE_FILENAME}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, destination)
        temporary_path = None
        _fsync_directory(root)
        return destination
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def plan_coordinates(specs: list[Any]) -> list[dict[str, Any]]:
    """Serialize the planned execution coordinates for reconciliation/state."""
    return [
        {
            "architecture": str(spec.architecture),
            "task_id": str(spec.task.id),
            "run_idx": int(spec.run_idx),
            "run_kind": str(spec.run_kind.value),
        }
        for spec in specs
    ]


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


__all__ = [
    "RUN_STATE_FILENAME",
    "RUN_STATE_SCHEMA_VERSION",
    "RunStatus",
    "load_run_state",
    "plan_coordinates",
    "run_state_path",
    "write_run_state",
]

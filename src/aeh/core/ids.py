"""Stable, unique identifiers. Built from parts (not random) so the same execution always
gets the same id and no two executions can collide. The metrics layer rejects duplicate ids."""
import uuid
from datetime import datetime, timezone


def new_run_id(seed: int) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{seed}-{uuid.uuid4().hex[:6]}"       # one per `aeh run`


def exec_id(run_id: str, arch: str, task_id: str, run_idx: int, kind: str) -> str:
    return f"{run_id}:{arch}:{task_id}:r{run_idx}:{kind}"   # one per execution (one trace file)


def step_id(execution_id: str, step: int) -> str:
    return f"{execution_id}:s{step}"


def call_id(execution_id: str, step: int) -> str:
    return f"{step_id(execution_id, step)}:call"

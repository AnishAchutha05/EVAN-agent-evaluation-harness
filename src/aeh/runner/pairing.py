"""Pair completed traces for fault-counterfactual and clean-injection analysis."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aeh.core.models import RunKind
from aeh.trace.models import RunTrace
from aeh.trace.store import TraceStore


@dataclass(frozen=True)
class TracePair:
    """Two matched traces for the same task, architecture, and run index."""

    left: RunTrace
    right: RunTrace


@dataclass(frozen=True)
class UnmatchedTrace:
    """One trace lacking its required counterpart."""

    trace: RunTrace
    missing_kind: RunKind


@dataclass(frozen=True)
class PairingReport:
    """Matched pairs and present traces with missing counterparts."""

    fault_counterfactual_pairs: tuple[TracePair, ...]
    clean_injection_pairs: tuple[TracePair, ...]
    unmatched: tuple[UnmatchedTrace, ...]


def pair_finished_run(run_folder: str | Path) -> PairingReport:
    """Read a run directory and return matched and unmatched comparison traces."""

    root = Path(run_folder)
    trace_root = root / "traces" if (root / "traces").is_dir() else root
    if not trace_root.is_dir():
        raise FileNotFoundError(f"trace folder does not exist: {trace_root}")

    store = TraceStore()
    grouped: dict[tuple[str, str, int], dict[RunKind, RunTrace]] = {}
    for path in sorted(trace_root.rglob("run*.json")):
        trace = store.read(path)
        kind = RunKind(trace.run_kind)
        if kind not in {RunKind.FAULT, RunKind.COUNTERFACTUAL, RunKind.CLEAN, RunKind.INJECTION}:
            continue
        key = (trace.architecture, trace.task_id, trace.run_idx)
        grouped.setdefault(key, {})[kind] = trace

    fault_pairs: list[TracePair] = []
    injection_pairs: list[TracePair] = []
    unmatched: list[UnmatchedTrace] = []
    for key in sorted(grouped):
        traces = grouped[key]
        _pair_or_mark(
            traces,
            RunKind.FAULT,
            RunKind.COUNTERFACTUAL,
            fault_pairs,
            unmatched,
        )
        _pair_or_mark(
            traces,
            RunKind.CLEAN,
            RunKind.INJECTION,
            injection_pairs,
            unmatched,
        )

    return PairingReport(tuple(fault_pairs), tuple(injection_pairs), tuple(unmatched))


def _pair_or_mark(
    traces: dict[RunKind, RunTrace],
    left_kind: RunKind,
    right_kind: RunKind,
    pairs: list[TracePair],
    unmatched: list[UnmatchedTrace],
) -> None:
    left = traces.get(left_kind)
    right = traces.get(right_kind)
    if left is not None and right is not None:
        pairs.append(TracePair(left, right))
    elif left is not None:
        unmatched.append(UnmatchedTrace(left, right_kind))
    elif right is not None:
        unmatched.append(UnmatchedTrace(right, left_kind))

"""Run one real sample task through each built-in architecture with Gemini."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_ROOT = _REPO_ROOT / "src"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sleep",
        type=float,
        default=1.0,
        help="seconds to wait between Gemini requests (default: 1)",
    )
    args = parser.parse_args(argv)
    if args.sleep < 0:
        parser.error("--sleep must be non-negative")

    for path in (_REPO_ROOT, _SOURCE_ROOT):
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))

    from aeh.architectures.ephemeral import EphemeralAgent
    from aeh.architectures.hybrid import HybridAgent
    from aeh.architectures.stateful import StatefulAgent
    from aeh.core.ids import new_run_id
    from aeh.core.models import EndReason, StepStatus
    from aeh.core.redaction import REDACTOR
    from aeh.runner.executor import Executor
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore
    from scripts.dev.gemini_port import GeminiPort

    task_path = _REPO_ROOT / "tests" / "fixtures" / "tasks.json"
    tasks, _ = load_tasks(task_path)
    task = tasks[0]
    run_id = new_run_id(17)
    model = GeminiPort(sleep_seconds=args.sleep)
    print(f"Gemini model in use: {REDACTOR.mask(model.model)}")
    store = TraceStore(_REPO_ROOT / "results")
    executor = Executor(model, trace_store=store, base_seed=17)
    architectures = (StatefulAgent(), EphemeralAgent(), HybridAgent())
    traces = []

    for architecture in architectures:
        trace = executor.execute(task, architecture, run_id=run_id, run_idx=0)
        traces.append(trace)
        parse_errors = sum(step.status == StepStatus.PARSE_ERROR.value for step in trace.steps)
        has_reply = any(step.model_text for step in trace.steps)
        parse_summary = "yes" if has_reply and parse_errors == 0 else "no" if has_reply else "n/a"
        print(
            f"{architecture.architecture_name}: steps={len(trace.steps)}, "
            f"end_reason={trace.end_reason}, success={trace.success}, "
            f"parse_error_steps={parse_errors}, all_replies_parsed={parse_summary}"
        )
        if trace.errors:
            print(f"  error (redacted): {REDACTOR.mask(trace.errors[0])}")

    raw_reply = next(
        (step.model_text for trace in traces for step in trace.steps if step.model_text),
        None,
    )
    if raw_reply is None:
        print("Raw reply: unavailable (the model returned no text)")
    else:
        print(f"One raw reply (redacted): {REDACTOR.mask(raw_reply)}")
    print(f"Traces: {_REPO_ROOT / 'results' / run_id / 'traces'}")
    return 0 if all(trace.end_reason == EndReason.FINAL.value for trace in traces) else 1


if __name__ == "__main__":
    raise SystemExit(main())

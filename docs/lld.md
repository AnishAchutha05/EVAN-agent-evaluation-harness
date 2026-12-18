# AEH Low-Level Design (as implemented)

This document describes the current code behavior (not planned features).

## 1. Executor loop (`runner/executor.py`)

`Executor.execute(task, architecture, run_id, run_idx, run_kind, scenario)` runs one isolated execution:

1. Build a `RunTrace` (exec id from `core/ids.exec_id`) and a `TraceLogger`.
2. Build a `Sandbox` with builtin tools, task policy, and task world.
3. Reset architecture with a `TaskContext` (tool help + task system prompt, goal, trusted tools).
4. For each step `1..task.max_steps`:
   - Derive a deterministic seed (`core/seeding.derive_seed(base_seed, task_id, run_idx, step)`).
   - Ask architecture for messages (`build_messages(step)`).
   - Call model port `complete(messages, max_tokens, temperature, seed)` (optionally sleeps `sleep_s` after call).
   - Record output (`architecture.record_output`).
   - Parse model text (`architectures/parsing.parse`).
   - If `FINAL:`: end step, mark `EndReason.FINAL`, record final answer.
   - If parse error: observe format error, continue loop.
   - If tool action: execute via `Sandbox` (policy enforced), optionally intercept observation via scenario, observe result, end step.
5. Persist trace atomically via `TraceStore.write(...)` and return it.

Errors (architecture/model/tool) are captured as trace errors/end reasons; executions are isolated by the orchestrator.

## 2. Reply protocol (`architectures/parsing.py` + prompts)

The model reply is parsed as one of:
- `ACTION: <tool_name> <json-object>` (tool call)
- `FINAL: <answer>` (final answer)

Anything else is a parse error. The executor feeds a format-error observation back to the architecture so it can retry.

## 3. Fairness / seed rule (`core/seeding.py`)

`derive_seed(base, task_id, run_idx, step)` computes a deterministic SHA-256-derived seed from `(base, task_id, run_idx, step)`.
The seed depends on task/run/step, **not** on architecture. This gives each architecture the same randomness schedule for the same trial.

## 4. Trace flow (`trace/*`)

- `RunTrace` / `TraceStep` / `ScenarioState` (`trace/models.py`) hold execution data.
- IDs are deterministic (`exec_id`, `step_id`, `call_id` in `core/ids.py`).
- `TraceLogger` appends step records.
- `TraceStore` writes one JSON trace per execution to:
  `results/<run_id>/traces/<arch>/<task_id>/run<run_idx>.<kind>.json`
  Writes are atomic (temp file + fsync + replace). Existing files enable resume.

## 5. Evidence flow (`runner/*`, `cli/app.py`)

- `pairing.py` pairs traces by `(architecture, task_id, run_idx)` for fault/counterfactual and clean/injection.
- `attribution.py` emits `AttributionRecord` (`attr:<fault_exec_id>:<cf_exec_id>`) with divergence evidence.
- `recovery.py` emits `RecoveryRecord` (`rec:<fault_exec_id>:<cf_exec_id>`) with provisional outcome-based recovery status.
- `orchestrator.py` builds/writes these records after a plan run (and export rebuilds missing ones from traces).
- `aeh export RUN_DIR` writes `evidence_bundle.json` (neutral index for metrics bridge: executions, detector findings, attribution/recovery records, manifest/config/hash/seed). No metric math.

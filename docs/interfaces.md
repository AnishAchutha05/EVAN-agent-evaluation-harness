# Interfaces (the contract between the three work areas)

Reconcile each block with the real code before merging. Change an interface only by editing this file in the same PR.

## Providers  (owners: providers/local, providers/cloud)
- `provider.complete(messages, *, max_tokens, temperature, seed) -> Completion`
- `Completion`: text, latency_s, total_latency_s, prompt_tokens, completion_tokens, attempts, model, finish_reason, error, error_message
- Never raise to the caller; after 60 s timeout and 2 retries return `error` set.
- Cloud: `list_models(provider, api_key) -> list[str]`; return `[]` unless the key is valid for THAT provider.
- Keys: memory/env only. Never in logs, traces, exports or `describe()`.
- Register in `providers/factory.py`.

## Metrics  (owner: metrics/)
- `compute_all(records_by_arch) -> {arch: [MetricResult x 14]}`; pure functions, no I/O.
- `MetricResult`: name, group, direction, value|None, n, n_excluded, ci_low, ci_high, per_task, note.
- Missing data: errored runs and scenarios that never applied are excluded; denominator 0 -> None.
- FPD is a diagnostic, not a metric.

## Runner / detectors / reporting  (owner: you)
- Traces: one JSON per execution under results/<run_id>/.
- Detectors feed metrics; any new detector field a metric needs is added here first.

## Runner evidence (owner: you)
- `AttributionRecord` (`runner/attribution.py`): deterministic id `attr:<fault_exec_id>:<cf_exec_id>`, fault/cf exec ids, fault_step, fault_applied, first_divergence_step, status (`diverged|no_divergence|not_applied|unevaluable`), evidence_refs (step/call ids + diverging actions), note. JSON-safe `to_dict()`; atomic write to `<run_dir>/attribution/<id>.json`.
- `RecoveryRecord` (`runner/recovery.py`): deterministic id `rec:<fault_exec_id>:<cf_exec_id>`, fault/cf exec ids, fault_step, fault_applied, first_divergence_step, recovery_step, status (`recovered|unrecovered|censored|unevaluable|not_applicable`), evidence_refs, note. JSON-safe `to_dict()`; atomic write to `<run_dir>/recovery/<id>.json`.
- Unevaluable only for missing pair / crashed or provider-error/empty-reply end / tool_calls_complete false. Unequal lengths are normal evidence (not unevaluable).
- `evidence_bundle.json` (`aeh export RUN_DIR`): neutral index for metrics bridge; schema in `docs/evidence_bundle.md`. Contains executions, detector findings (id + evidence refs), attribution/recovery records, task-file sha256, seed, config. Unique ids only; fails loudly on duplicates. No metric math.

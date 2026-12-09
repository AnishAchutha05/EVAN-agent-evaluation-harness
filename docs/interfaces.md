# Interfaces (the contract between the three work areas)

Reconcile each block with the real code before merging. Change an interface only by editing this file in the same PR.

## Providers  (owners: providers/local, providers/cloud)
- `provider.complete(messages, *, max_tokens, temperature, seed) -> Completion`
- `Completion`: text, latency_s, total_latency_s, prompt_tokens, completion_tokens, attempts, model, finish_reason, error, error_message
- Never raise to the caller; after 60 s timeout and 2 retries return `error` set.
- `latency_s` measures the successful request only; `total_latency_s` includes retries and backoff.
- `list_models(provider, api_key=None, base_url=None) -> list[str]`; `list_models_checked(...) -> tuple[list[str], str | None]` also provides a safe failure reason.
- Cloud model discovery requires that provider's API key. `gemini` sends its key in `x-goog-api-key`, never in the URL.
- Cloud completions without a configured key return `AUTH_ERROR` before sending the prompt.
- Local provider `lumina_edge` defaults to `http://127.0.0.1:8090/v1`; `llama_cpp` remains a supported alias.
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

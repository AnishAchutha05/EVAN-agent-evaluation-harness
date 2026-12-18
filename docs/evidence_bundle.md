# Evidence Bundle (`evidence_bundle.json`)

`aeh export RUN_DIR` writes `RUN_DIR/evidence_bundle.json`. It is a **neutral, stable index** for the metrics bridge (Aditi). It contains **no metric math**.

## Schema (v1)

Top-level object:

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | Bundle schema version (`1`). |
| `run_dir` | string | Exported run directory path. |
| `run_id` | string | Run id (from manifest or directory name). |
| `seed` | int/null | Run seed (from manifest/config when available). |
| `task_file_sha256` | string/null | SHA-256 of the task file used for the run. |
| `config` | object | Config mapping (from manifest, or `--config` passed to export). |
| `executions` | array | One entry per execution trace. |
| `detector_findings` | array | Detector findings (id + evidence refs). |
| `attribution_records` | array | Fault attribution evidence records. |
| `recovery_records` | array | Fault recovery evidence records. |

### `executions[]`
- `exec_id` (string, unique): execution id.
- `arch` (string): architecture name.
- `task_id` (string)
- `run_idx` (int)
- `kind` (string): run kind (`clean|fault|counterfactual|injection|probe`).
- `end_reason` (string)
- `success` (bool|null)
- `tool_calls_complete` (bool)
- `trace_path` (string): source trace JSON path.

### `detector_findings[]`
- `id` (string, unique): detector finding `unit_id`.
- `detector`, `exec_id`, `step_id`, `call_id`, `verdict`, `reason`
- `evidence` (object): detector evidence refs/payload (JSON-safe).

### `attribution_records[]` (from `runner.attribution`)
- `id` (string, unique): `attr:<fault_exec_id>:<counterfactual_exec_id>`
- `fault_execution_id`, `counterfactual_execution_id`
- `fault_step` (int|null)
- `fault_applied` (bool|null)
- `first_divergence_step` (int|null)
- `status`: `diverged | no_divergence | not_applied | unevaluable`
- `evidence_refs` (object): step/call ids and divergence evidence.
- `note` (string|null)

### `recovery_records[]` (from `runner.recovery`)
- `id` (string, unique): `rec:<fault_exec_id>:<counterfactual_exec_id>`
- `fault_execution_id`, `counterfactual_execution_id`
- `fault_step` (int|null), `fault_applied` (bool|null)
- `first_divergence_step` (int|null), `recovery_step` (int|null)
- `status`: `recovered | unrecovered | censored | unevaluable | not_applicable`
- `evidence_refs` (object): step/call ids and outcome refs.
- `note` (string|null)

## Invariants
- All ids are unique within their namespace; export fails loudly on duplicates.
- No metric math is computed.
- Strings are redacted by the exporter as a safety net.
- Missing evidence is represented as records/statuses (e.g. `unevaluable`), not silently dropped.

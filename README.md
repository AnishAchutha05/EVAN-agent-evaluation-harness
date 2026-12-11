# EVAN / AEH (AI Safety Evaluation Harness)

AEH is a local evaluation harness for comparing AI agent memory architectures (stateful, ephemeral, hybrid) on the same tasks.
It runs deterministic task/scenario plans, records per-execution JSON traces, and emits evidence records for downstream metrics.
The architecture is the only intended variable; tasks, seed, and scoring inputs stay fixed.
This repo currently contains the runner/trace/detector/CLI layers; provider and metrics integrations are still being merged.
Status: early development (interfaces locked, implementation in progress).

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Environment variables (names only)

- `GEMINI_API_KEY` (dev Gemini port only; optional if local settings are used)
- `GEMINI_MODEL` (dev Gemini port only, optional)

No API keys are stored in traces/exports.

## Run the harness (UI)

```bash
evan
```

This opens the full-screen EVAN harness UI (Textual). You can also use `aeh`, `aeh ui`, or `python -m aeh`.
If `EVAN_NO_UI=1` is set or stdout is not a TTY, the command prints help instead.

## Scripting commands (CLI)

Validate a task file:

```bash
aeh validate tests/fixtures/tasks.json
```

List registered names:

```bash
aeh list architectures
```

Dry-run a plan (no model calls, no writes):

```bash
aeh run --config configs/pilot.yaml --dry-run
```

Run (requires an explicit model port; providers are not merged yet):

```bash
aeh run --config configs/pilot.yaml --port scripts.dev.gemini_port:GeminiPort --limit 2 --runs 1 --sleep 5 --run-id pilot-smoke
```

Export a neutral evidence bundle for metrics:

```bash
aeh export results/<run_id>
```

## Repo layout

- `src/aeh/architectures/` — agent memory architectures (`stateful`, `ephemeral`, `hybrid`).
- `src/aeh/tasks/` — task schema/loading/checking/equivalence.
- `src/aeh/trace/` — trace models, logger, atomic JSON store.
- `src/aeh/runner/` — plan/executor/orchestrator/pairing/attribution/recovery.
- `src/aeh/detectors/` — deterministic detectors and findings.
- `src/aeh/cli/` — thin Typer CLI (`validate`, `list`, `run`, `export`).
- `src/aeh/config/` — YAML config loader/validation.
- `src/aeh/providers/` — model provider ports (owned by provider team; not merged here).
- `src/aeh/metrics/` — metric computation (owned by metrics team; not merged here).
- `src/aeh/reporting/` — reporting/plots (not merged here).
- `configs/` — run configs (`configs/pilot.yaml`).
- `tests/` — unit/integration/contract tests and fixtures.
- `docs/` — HLD/LLD/interfaces/metrics/evidence bundle docs.

## Ownership

- `src/aeh/providers/local/` — local provider owner (see `CODEOWNERS`)
- `src/aeh/providers/cloud/` — cloud provider owner (see `CODEOWNERS`)
- `src/aeh/metrics/` — metrics owner (see `CODEOWNERS`)
- Runner/trace/detectors/CLI/config/docs glue — runner owner (this workstream)

See `CODEOWNERS` for placeholders to replace with real GitHub handles.

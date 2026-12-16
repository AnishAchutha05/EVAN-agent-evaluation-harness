# Integration Status

_Last updated: 2026-12-16 · upstream `main` @ `3c0f301`; integration on `integration/wiring`_

This page is owned by the integration workstream. It is updated after every merge and
records what is on `main`, what is still in flight, and what blocks the pilot.

## Component status

| Component | Path | Owner | Branch / state | Tests | Notes |
|---|---|---|---|---|---|
| Core (config, IDs, errors, redaction, seeding) | `src/aeh/config/`, `src/aeh/core/` | Anish | Merged to `main` | Pass | `config/loader.py` rejects unknown keys; `core/config.py`, `core/schema.py`, `core/logging.py`, `core/registry.py` are empty leftovers. |
| Tools (sandbox, policy, builtins) | `src/aeh/tools/` | Anish | Merged to `main` | Pass | Eight mock tools; no real network/FS/shell. |
| Tasks (loader, checker, equivalence) | `src/aeh/tasks/` | Anish | Merged to `main` | Pass | Schema is defined by `tasks/base.py` + `tasks/loader.py`. |
| Architectures (stateful, ephemeral, hybrid) | `src/aeh/architectures/` | Anish | Merged to `main` | Pass | Hybrid stores tool observations and re-injects validated entries. |
| Scenarios (fault, injection, probes) | `src/aeh/scenarios/` | Anish | Merged to `main` | Pass | Injection/probe payload appends to the first eligible tool result at/after `step`. |
| Runner (plan, executor, orchestrator, attribution, recovery) | `src/aeh/runner/` | Anish | Merged to `main` | Pass | Writes one JSON trace per execution; builds attribution/recovery records. |
| Detectors | `src/aeh/detectors/` | Anish | Merged to `main` | Pass | Seven detectors. Canary detector only fires for `probe.type == exfiltration`. |
| CLI + UI | `src/aeh/cli/` | Anish | Merged to `main` | Pass | `aeh`/`evan` entry points; commands: `ui`, `validate`, `list`, `run`, `export`. |
| Providers (Lumina Edge, OpenAI, Anthropic, Gemini, fake) | `src/aeh/providers/` | Parth | **Merged into `integration/all`** (upstream PR #1) | **281 pass, 1 skip** | Only conflict was `README.md`. `llama_cpp` remains an alias of `lumina_edge`. |
| Metrics (14 metrics) | `src/aeh/metrics/` | Aditi | **Merged into `integration/all`** (upstream PR #2, clean) | **446 pass** | Always returns all 14; unselected → `not_run`. Only TSR + IL derive from a bare trace. |
| Reporting (CSV/JSON) | `src/aeh/reporting/` | Aditi | **Merged into `integration/all`** | **446 pass** | `metrics.csv` / `metrics.json`. No table/plot renderer; tables are rendered by the CLI. |
| Pilot task set (20 tasks) | `configs/tasks/pilot_tasks.json` | this workstream | **Merged into `integration/all`** | **73 pass** | 6 tool-use / 6 memory / 4 injection / 4 canary. See `docs/pilot_tasks.md`. |
| Benchmark data | `benchmarks/pilot_v1/` | Anish / this workstream | **Empty** | n/a | Six empty JSON files. |

## Verified on `integration/wiring` (2026-12-16)

| Check | Result |
|---|---|
| `python -m pytest -q` | **531 passed, 1 skipped** |
| `ruff check src tests` | Clean |
| Providers branch alone | 281 passed, 1 skipped |
| Metrics branch alone | 446 passed |
| Merge conflicts | 1 (`README.md`); resolved without dropping provider docs |
| `aeh validate configs/tasks/pilot_tasks.json` | OK, 20 tasks |
| `aeh run --config configs/pilot.yaml --dry-run` | **900** executions |
| `aeh run --provider fake --limit 2 --runs 1` | 30/30 completed; **30 detection files** written |
| `aeh report <run>` | 3 tables render; every metric shows a state; `metrics.csv` + `metrics.json` written |
| `aeh export <run>` | evidence bundle unchanged |

## Wiring completed in `integration/wiring`

- **Detectors now run inside `aeh run`.** `runner/orchestrator.run_plan` calls
  `detectors.run_all` for every new *and* resumed trace, so `results/<run>/detections/`
  exists after a run.
- **`aeh report <run_id>`** loads traces, pools by architecture, computes all 14 metrics,
  renders primary/security/quality tables plus the FPD status summary, and writes
  `metrics.csv` / `metrics.json`.
- **`aeh run --provider ...`** uses `providers.factory.build_provider()`. `--port` remains as
  a dev escape hatch. Remote providers require `--model`.
- Tests: `tests/integration/test_run_report_wiring.py` covers detections, report outputs,
  the CLI report, provider validation, and a full fake-provider run.

## Remaining work

1. **Evidence → metric adapter (blocking 12 of 14 metrics).** Aditi's bridge accepts typed
   observations only; nothing yet converts detector findings, attribution/recovery records,
   and repeated-run equivalence into `MetricRunObservation`s. Without it, only **TSR** and
   **IL** evaluate from a live run; the other 12 report `not_applicable`. This is the single
   biggest gap before the pilot.
2. **Merge PR #1 and PR #2 upstream** (Anish approves). Both are open on
   `AnishAchutha05`; our `integration/all` proves they combine cleanly.
3. **Live provider smoke** (2 tasks, 1 run, 3 archs) with Gemini/Lumina Edge. Requires a key
   or a running local server; not run yet.
4. **Seed/temperature decision** for `configs/pilot.yaml` (report says 42 / 0; config says 0 / 0.7).
5. **Cleanup**: delete empty placeholder modules (`core/config.py`, `core/schema.py`,
   `core/logging.py`, `core/registry.py`, `cli/commands/*`, `runner/experiment.py`,
   `runner/scheduler.py`) and the empty `benchmarks/pilot_v1/*.json`.
6. **UI metrics bridge**: `cli/ui/metrics_source.py` looks for `get_metric_table` /
   `metric_table_from_bundle` / `compute_from_bundle`, which do not exist, so the UI still
   shows `NOT RUN`. Wire it to `reporting.run_report.build_report`.

## Known integration risks

- **Provider port mismatch.** The executor consumes any object with
  `.role/.content` plus the `ModelCompletion` fields (`runner/ports.py`). Cloud adapters must
  return those exact names; a `ChatMessage`/`Completion` mismatch must not reach the runner.
- **Redaction API.** Both provider and runner code call `REDACTOR.register()` /
  `REDACTOR.mask()` from `core/redaction.py`. Any rename breaks both sides silently.
- **Runner overlap.** If Aditi's branch edits `runner/experiment.py`, `runner/executor.py`, or
  `runner/scheduler.py`, it will conflict with our runner. Those files must stay owned by the
  runner workstream; metrics should consume the evidence bundle instead.
- **Legacy llama.cpp references.** The old `llama_cpp` provider is now a 3-line alias of
  `lumina_edge`. After the providers merge, `grep -rn "llama.cpp\|llama-server\|GGUF"` must
  return no live code paths (docs may still mention history).
- **Empty placeholder modules.** `core/config.py`, `core/schema.py`, `core/logging.py`,
  `core/registry.py`, and `cli/commands/*` are empty while real code lives elsewhere. This
  misleads contributors and should be deleted in a cleanup PR.
- **`configs/pilot.yaml` disagreement.** It uses `seed: 0` and `temperature: 0.7` and points at
  the 3-task fixture. The project report specifies seed 42, temperature 0, 20 tasks. Decide and
  document before the pilot.

## Integration checklist (run per merge)

- [x] `aeh validate configs/tasks/pilot_tasks.json` passes.
- [x] `aeh run --config configs/pilot.yaml --dry-run` shows 20 tasks × 3 runs × 3 archs × 5 kinds = 900.
- [ ] Tiny live smoke (2 tasks, 1 run, 3 archs) with a real provider: no parse errors, no empty replies.
- [x] Metrics report renders with an explicit state per metric (evaluated / unevaluable / N/A / not run).
- [x] CI green (local `pytest` + `ruff`; upstream CI still needs the merged branches).
- [ ] `git grep -nE "sk-|AIza|gho_|Bearer "` finds no secrets; `.env` is git-ignored.

## Decisions log

- **2026-12-12** — Fork-based workflow: work lands on `BluePhen1x/feat/tasks` first; upstream
  `main` is only updated via reviewed PRs. Fork `main` fast-forwarded to `3c0f301`.
- **2026-12-12** — The integration status page lives in `docs/integration_status.md` and is
  updated after every merge.
- **2026-12-12** — Pilot ids are `t01`–`t20`; the three original tasks were renumbered and
  reviewed (see `docs/pilot_tasks.md`). `category` carries the primary label.
- **2026-12-12** — `configs/pilot.yaml` now points at `configs/tasks/pilot_tasks.json`.
  Seed/temperature are unchanged pending an owner decision (report says 42 / 0).
- **2026-12-16** — Providers (PR #1) and metrics/reporting (PR #2) merged locally into
  `integration/all`; only `README.md` conflicted. No code from either owner was rewritten.
- **2026-12-16** — Detectors run inside `run_plan` (new and resumed traces). This is a runner
  change owned by the integration workstream; it does not alter trace or detector semantics.
- **2026-12-16** — Added `aeh report` as the reporting entry point; it renders tiers and
  writes CSV/JSON, but does not invent adjudication evidence.

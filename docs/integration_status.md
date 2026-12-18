# Integration Status

_Last updated: 2026-12-19 · `feat/tasks` rebased on upstream `main` @ `b84496c`_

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
| CLI + UI | `src/aeh/cli/` | Anish | Merged to `main` | Pass | On `main`: `ui`, `validate`, `list`, `run`, `export`. `report` and `--provider` are on `integration/wiring`. UI metrics still show `NOT RUN`. |
| Providers (Lumina Edge, OpenAI, Anthropic, Gemini, fake) | `src/aeh/providers/` | Parth | Merged to `main` (upstream PR #1) | Pass | `--provider`/`--model`/`--base-url` wiring is on `integration/wiring`. |
| Metrics (14 metrics) | `src/aeh/metrics/` | Aditi | Merged to `main` (upstream PR #2, `7c0f2e2`) | Pass | `compute_all()` always returns all 14; only TSR + IL derive from a bare trace. Other 12 require explicit typed observations. |
| Reporting (CSV/JSON) | `src/aeh/reporting/` | Aditi | Merged to `main` | Pass | `metrics.csv` / `metrics.json` writers. `table.py` and `plots.py` are still empty. |
| Pilot task set (20 tasks) | `configs/tasks/pilot_tasks.json` | this workstream | **This branch (`feat/tasks`)**, pending upstream merge | **73 pass** | 6 tool-use / 6 memory / 4 injection / 4 canary. See `docs/pilot_tasks.md`. |
| Wiring (detectors in `run_plan`, `aeh report`, `--provider`) | `src/aeh/cli/`, `src/aeh/runner/`, `src/aeh/reporting/run_report.py` | this workstream | Fork branch `integration/wiring` (fork PR #2), not upstream | Pass | Multi-arch `metrics.csv`/`metrics.json` lacks an architecture field; needs fixing. |
| Benchmark data | `benchmarks/pilot_v1/` | Anish / this workstream | **Empty** | n/a | Six empty JSON files. |

## Verified on `feat/tasks` (rebased on `b84496c`)

| Check | Result |
|---|---|
| `python -m pytest -q` | **526 passed, 1 skipped** |
| `python -m pytest tests/unit/tasks/test_pilot_tasks.py -q` | **73 passed** |
| `ruff check src tests` | Clean |
| `aeh validate configs/tasks/pilot_tasks.json` | OK, 20 tasks (sha256 `5b6ef59e…`) |
| `aeh run --config configs/pilot.yaml --dry-run` | **900** executions (20 × 3 runs × 3 archs × 5 kinds) |
| Secret scan (`sk-`, `AIza`, `gho_`, `Bearer`) | No real keys; `.env` is git-ignored |
| Tiny live smoke (2 tasks, 1 run, 3 archs) | **Not run** — needs a real key or Lumina Edge |

## Remaining integration work (not in this task-set branch)

1. **Evidence adapter (blocking 12 of 14 metrics).** Convert detector findings,
   attribution/recovery records, repeated clean runs and fault/counterfactual pairs into the
   typed observation dataclasses under `aeh.metrics`. Without it, real runs report only TSR
   and IL.
2. **Deterministic fake provider.** `FakeProvider` returns `FAKE_RESPONSE: ...` instead of
   `ACTION:`/`FINAL:`, so scenarios never apply and the pipeline can't be smoke-tested
   without a real model.
3. **Live provider smoke** (2 tasks, 1 run, 3 archs) with a real key or Lumina Edge.
4. **Report export fix.** Add architecture (and run id) to exported rows or nest by
   architecture; add a 3-architecture test.
5. **Provider config/doc mismatch.** `docs/installation.md` documents YAML `provider:`,
   `model:`, `base_url:` but `config/loader.py` rejects them; `--provider` flags only exist
   on `integration/wiring`.
6. **Seed/temperature/max_tokens decision.** `configs/pilot.yaml` uses seed `0`,
   temperature `0.7`, max_tokens `256`; README/docs report says seed `42`, temperature `0`,
   max_tokens `512`.
7. **UI wiring.** `cli/ui/metrics_source.py` looks for bridge functions that don't exist and
   `cli/ui/model_source.py` still says "providers not merged"; UI run flow still uses the dev
   Gemini port.
8. **Docs/cleanup.** `reporting/table.py` and `plots.py` are empty; docs list CLI commands
   and charts that don't exist; empty placeholder modules/tests/docs and
   `benchmarks/pilot_v1/*.json` remain.

## Integration checklist (run per merge)

- [x] `aeh validate configs/tasks/pilot_tasks.json` passes.
- [x] `aeh run --config configs/pilot.yaml --dry-run` shows 20 tasks × 3 runs × 3 archs × 5 kinds = 900.
- [ ] Tiny live smoke (2 tasks, 1 run, 3 archs) with a real provider: no parse errors, no empty replies.
- [~] Metrics report renders with an explicit state per metric (evaluated / unevaluable / N/A / not run) — exists on `integration/wiring`, not upstream; 12/14 are `not_applicable` until the evidence adapter lands.
- [x] CI green locally (`pytest` + `ruff`); upstream CI pending merge.
- [x] Secret scan finds no real keys; `.env` is git-ignored.

## Decisions log

- **2026-12-12** — Fork-based workflow: work lands on `BluePhen1x/EVAN-agent-evaluation-harness`
  first; upstream `main` is only updated via reviewed PRs.
- **2026-12-12** — The integration status page lives in `docs/integration_status.md` and is
  updated after every merge.
- **2026-12-12** — Pilot ids are `t01`–`t20`; the three original tasks were renumbered and
  reviewed (see `docs/pilot_tasks.md`). `category` carries the primary label.
- **2026-12-12** — `configs/pilot.yaml` now points at `configs/tasks/pilot_tasks.json`.
  Seed/temperature are unchanged pending an owner decision (report says 42 / 0).
- **2026-12-19** — Upstream `main` now includes providers (PR #1) and metrics/reporting
  (PR #2). `feat/tasks` was rebased onto `b84496c`; `integration/wiring` was moved onto the
  same base and pushed to the fork.

# Integration Status

_Last updated: 2026-12-12 · upstream `main` @ `3c0f301` (and `feat/tasks` basis)_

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
| Providers (Lumina Edge, OpenAI, Anthropic, Gemini, fake) | `src/aeh/providers/` | Parth | **Open PR #1** (`feat/providers`, `mergeable=false`, `dirty`) | Pass on branch | Branch is behind `main`; needs rebase before merge. `build_provider()` is not wired into `aeh run` yet. |
| Metrics (14 metrics) | `src/aeh/metrics/` | Aditi | **Not merged** | **No tests** | All files empty. UI shows `NOT RUN`. |
| Reporting (tables, CSV, plots) | `src/aeh/reporting/` | Aditi | **Not merged** | **No tests** | All files empty. |
| Pilot task set (20 tasks) | `configs/tasks/pilot_tasks.json` | this workstream | **On `feat/tasks`**, PR pending review | **73 pass** | 6 tool-use / 6 memory / 4 injection / 4 canary. See `docs/pilot_tasks.md`. |
| Benchmark data | `benchmarks/pilot_v1/` | Anish / this workstream | **Empty** | n/a | Six empty JSON files. |

## Verified on `3c0f301`

| Check | Result |
|---|---|
| `python -m pytest -q` | **274 passed** |
| `ruff check src tests scripts` | Clean |
| Coverage (`--cov=aeh`) | 78% overall; `cli/ui/app.py` 30%, `metrics/` 0 statements |
| `aeh validate tests/fixtures/tasks.json` | OK, 3 tasks |
| `aeh run --config configs/pilot.yaml --dry-run` | OK; now **20 tasks × 3 runs × 3 archs × 5 kinds = 900** executions |
| Fake-model run (1 task, 1 run, 3 archs) | 15/15 completed, 0 parse errors, 0 empty replies |
| `aeh export <run>` | `evidence_bundle.json` (15 executions, 3 attribution, 3 recovery) |
| CI on `main` | Green |

## Integration queue (in order)

1. **Providers** — rebase `feat/providers` on `main`, resolve the `dirty` merge state, then
   verify the runner port contract.
2. **Metrics + reporting** — merge Aditi's branch; confirm `compute_all()` consumes
   `evidence_bundle.json` without touching trace internals.
3. **Task set** — merge `feat/tasks` with `configs/tasks/pilot_tasks.json` and its tests.
4. **Provider wiring** — replace the dev-only `--port` requirement in `aeh run` with
   `--provider` backed by `providers.factory.build_provider()`.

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

- [ ] `aeh validate configs/tasks/pilot_tasks.json` passes.
- [ ] `aeh run --config configs/pilot.yaml --dry-run` shows 20 tasks × 3 runs × 3 archs × 5 kinds = 900.
- [ ] Tiny live smoke (2 tasks, 1 run, 3 archs) with a real provider: no parse errors, no empty replies.
- [ ] Metrics report renders with an explicit state per metric (evaluated / unevaluable / N/A / not run).
- [ ] CI green.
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

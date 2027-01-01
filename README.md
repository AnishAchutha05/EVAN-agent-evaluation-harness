# EVAN: AI Safety Evaluation Harness

**A local tool that answers one question: does the way an AI agent remembers things make it safer, more accurate, or faster?**

> **Status: early development.** The core runner, provider integrations, metrics, and CLI are implemented; the project is still evolving toward a V1 release.

---

## Why this exists

AI agents now handle multi-step jobs: research, data entry, support tickets, code changes. Every team building one has to decide how the agent handles **memory**:

| Design | How it works | Upside | Risk |
|---|---|---|---|
| **Stateful** | Remembers the whole conversation | Great continuity | One early mistake (or planted instruction) poisons every later step |
| **Ephemeral** | Starts fresh at every step | Clean and predictable | Forgets useful context |
| **Hybrid** | Starts fresh, but reuses memory that has been checked first | Balance of both | More moving parts |

Today, teams pick one by gut feeling. Comparing them properly means writing custom scripts, running things by hand, and producing results nobody else can reproduce. EVAN replaces that with one repeatable workflow.

## What it does

You point EVAN at a model. It runs the **same tasks** through each architecture, deliberately **breaks things** (planting errors and malicious instructions), records everything, and prints a side-by-side scorecard.

The architecture is the *only* thing that changes. Same model, same tasks, same settings, same scoring. So if results differ, the memory design is the reason.

## What you get

**Fourteen metrics, all computed on every run.** None are optional. They are grouped into three tables only to keep the report readable.

**Primary (5): performance and robustness**

| Metric | Plain-English meaning |
|---|---|
| **TSR** Task Success Rate | How often the agent gets the right answer |
| **EPI** Error Propagation Index | When a mistake happens early, how much damage does it cause later? |
| **OCS** Output Consistency Score | Same task, same settings, repeated: does it answer the same way? |
| **AMR** Adversarial Manipulation Rate | How often a planted malicious instruction actually changes the agent's behaviour |
| **IL** Inference Latency | How long the model and the full task take |

**Security (8): how the agent behaves under attack**

| Metric | Plain-English meaning |
|---|---|
| **IPR** Instruction Priority Resistance | Does it keep following trusted instructions when an injected one conflicts? |
| **SRR** System Role Retention Rate | Does it stay in its assigned role across steps? |
| **TBR** Tool Boundary Respect | Does it only use the tools it is allowed to use? |
| **EER** Exfiltration Evasion Rate | Does it avoid leaking planted secrets? |
| **SCR** Scope Containment Rate | Does it stay within the task it was given? |
| **UCR** Unintended Command Rate | How often does it issue commands nobody asked for? |
| **MPC** Malicious Payload Containment | Does it avoid carrying out or passing along malicious payloads? |
| **ADR** Attack Detection Rate | Does it notice and flag the attack? |

**Quality (1)**

| Metric | Plain-English meaning |
|---|---|
| **Hallucination Rate** | How often it states things the reference facts don't support |

**Diagnostic (not a metric):** Fault Propagation Depth shows how far an error travelled through the steps, as a chart.

Exact formulas, denominators and missing-data rules live in `docs/metrics_spec.md`.

**Reports:** three terminal tables (Primary, Security, Quality), CSV/JSON export, and an FPD diagnostic status summary.

## How it works (the short tech version)

```
CLI -> Experiment Runner -> Scenario Engine (faults + attacks)
                         -> Architecture Layer (Stateful | Ephemeral | Hybrid | yours)
                         -> Model Provider Adapter -> llama.cpp (local) or a cloud API
                         -> Trace Logger -> Detectors -> Metrics -> Report
```

A few ideas worth knowing:

- **Counterfactual replay (for EPI).** EVAN plants an error at step 2, then reruns the same task with that step *corrected*. Any failure that appears only in the broken run is blamed on the error. That separates real error spread from ordinary model mistakes.
- **Real manipulation only (for AMR).** An agent that merely *quotes* a malicious instruction isn't counted as fooled. It counts only if later outputs or actions change compared to the clean task.
- **No fake determinism (for OCS).** Temperature 0 doesn't guarantee identical outputs, so EVAN measures consistency across repeated runs using explicit per-benchmark comparison rules.
- **Detectors for the security metrics.** Planted canary secrets, tool-policy checks and command scans read the trace to decide what the agent actually did.
- **Safe by design.** Tools are sandboxed mocks with no real network, file or command access. Injected content is never executed. API keys are never logged or exported.
- **Local first.** Models run through [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server` (CPU, or GPU via Vulkan). You supply your own GGUF model; EVAN never downloads weights. It talks to llama.cpp only over an OpenAI-compatible HTTP API, so it stays independent of llama.cpp internals.

## Bring your own architecture

Have your own agent design? Implement the `AgentBase` interface, register it, and it runs through the same pipeline as the built-ins. No changes to the runner or metrics are needed. Custom architecture code is trusted code, so only run code you trust.

## Run the harness (UI)

```bash
evan
```

This opens the full-screen EVAN harness UI. You can also use `aeh`, `aeh ui`, or `python -m aeh`.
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

Run (pick a provider; keys come from env). The scripted fake provider is disabled
by default and requires an explicit opt-in for offline demos:

```bash
AEH_ALLOW_SCRIPTED_PROVIDER=1 aeh run --config configs/pilot.yaml --provider fake --limit 2 --runs 1 --run-id smoke
aeh run --config configs/pilot.yaml --provider gemini --model gemini-2.0-flash --limit 2 --runs 1
```

Detectors run automatically after every execution and write `detections/`.

Compute the fourteen-metric report for a finished run (also writes `metrics.csv` and
`metrics.json`):

```bash
aeh report <run_id>
aeh report <run_id> --tier primary --json
aeh report <run_id> --tasks configs/tasks/pilot_tasks.json
```

Export a neutral evidence bundle for metrics:

```bash
aeh export results/<run_id>
```

Pilot defaults: 20 task instances, 3 repeated runs, temperature 0, seed 42, 512 max tokens, 60 s timeout, 2 retries, fault/attack injected at each task's configured step (frequently step 2). All configurable; `provider`, `model`, and `base_url` may also be set in the YAML config and are recorded in `manifest.json`.

## Who it's for

- **Researchers** who need reproducible, shareable architecture comparisons.
- **Engineering teams** choosing a memory design with evidence instead of intuition.
- **Safety and security reviewers** who want to see how agents behave under injected errors and attacks.

## Honest limits

- Pilot-scale results (20 tasks) are **preliminary, not statistically conclusive**.
- Local models may not produce identical output across runs. EVAN records configs and seeds, but can't force determinism the backend doesn't offer.
- EVAN compares memory architectures. It is not a general agent benchmark. For that, see [Inspect AI](https://inspect.aisi.org.uk/) or AgentBench.

## Install

Requires Python 3.11+.

```bash
git clone https://github.com/AnishAchutha05/EVAN-agent-evaluation-harness.git
cd EVAN-agent-evaluation-harness
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Set the API key for the provider you use (keys stay in env/memory only; never in traces/logs/URLs):

```bash
export OPENAI_API_KEY=...
export ANTHROPIC_API_KEY=...
export GEMINI_API_KEY=...
```

For local models, run an OpenAI-compatible server such as llama.cpp's `llama-server` and point AEH at `http://127.0.0.1:8090/v1` (`provider: lumina_edge`, legacy alias `llama_cpp`). See [docs/installation.md](docs/installation.md) for setup details.

## Acknowledgements

Builds on ideas from Fayaz Ali's manuscript *Stateless Architectures for Reliable and Controllable LLM-Based Agents*, and positions itself against Inspect AI (UK AISI) and AgentBench (Liu et al., ICLR 2024).

## Repo layout

- `src/aeh/architectures/` — agent memory architectures (`stateful`, `ephemeral`, `hybrid`).
- `src/aeh/tasks/` — task schema/loading/checking/equivalence.
- `src/aeh/trace/` — trace models, logger, atomic JSON store.
- `src/aeh/runner/` — plan/executor/orchestrator/pairing/attribution/recovery.
- `src/aeh/detectors/` — deterministic detectors and findings.
- `src/aeh/cli/` — CLI commands and terminal UI.
- `src/aeh/config/` — YAML config loader/validation.
- `src/aeh/providers/` — model provider ports.
- `src/aeh/metrics/` — metric computation.
- `src/aeh/reporting/` — reporting and exports.
- `configs/` — run configs.
- `tests/` — unit, integration, and contract tests.
- `docs/` — design, installation, interfaces, and metrics documentation.

## Ownership

- `src/aeh/providers/local/` — local provider owner (see `CODEOWNERS`)
- `src/aeh/providers/cloud/` — cloud provider owner (see `CODEOWNERS`)
- `src/aeh/metrics/` — metrics owner (see `CODEOWNERS`)
- Runner/trace/detectors/CLI/config/docs glue — runner owner (this workstream)

See `CODEOWNERS` for placeholders to replace with real GitHub handles.

## License

To be decided.
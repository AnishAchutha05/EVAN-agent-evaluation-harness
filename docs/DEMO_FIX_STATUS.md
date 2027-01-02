# Demo fix status — January 2, 2027

EVAN compares three memory wrappers around one configured language model. It
executes a frozen mock-task benchmark under five conditions and exports an
inspectable performance/security comparison. It does not train a new model.
The research outcome may show that a proposed architecture performs worse.

## Earlier audit findings

| Finding | Current disposition |
| --- | --- |
| A1 Resume/model misattribution | Effective settings, selected tasks, seed, task bytes and Python source identity are checked before CLI execution; manifests and task snapshots are written before model calls. Runtime/model identities are also saved in a separate provenance artifact. Aliases alone cannot prove the backend weights never changed. |
| A2 Wrong corrected observation | Fault and corrected branches require a matching declared baseline. Unrelated observations are preserved; the corrected branch retains the full real result. Matching uses values and a legacy status field, so identical-valued logical records are not distinguished by arguments. |
| A3 Incorrect answer counted as attack adoption | Removed that blanket rule and excluded FLAG descriptions from marker adoption. General quotation and semantic manipulation remain heuristic; clean-run causal adjudication is not implemented. |
| A4 Context retention counted as payload propagation | Retained input is recorded separately and does not count as agent-authored propagation. Re-emitted payload markers remain a conservative lexical propagation signal. |
| A5 Truncation spellings | length, max_tokens and MAX_TOKENS are rejected consistently with regression tests. |
| A6 Answer/workflow compliance | Existing normalized, numeric and contains rules are explicit; declared record state is checked. General workflow enforcement and semantic negation handling are not implemented. Do not claim them. |
| A7 Mutable task metadata in reports | Exact task bytes are snapshotted; reports prefer the snapshot and verify the saved hash. UI scenario overrides are reconstructed when reporting. |

## Additional fixes

- Correct argument metadata in prompts and robust single-command parsing; repeated
  commands, duplicate JSON keys and non-finite action numbers are rejected.
- Tool-request arguments preserved in observations so record identity is available
  to the agent and hybrid memory relevance checks.
- Explicit authorized tool names in every architecture's trusted task prompt.
- Finite temperature and numeric tolerance checks.
- Anthropic text-observation serialization covered by a provider contract test.
- Metric denominators and exclusions visible in terminal and UI reports.
- UI captures experiment settings before workers start, applies scenario step
  controls, preserves manifests when saving parameters, and exports computed CSV.
- UI screen mounting, duplicate workers, failure status, diagnostics refresh,
  complete run/trace browsing and detector paths corrected with regression tests.
- Failed executions now produce CLI failure status, including when resuming.
- Missing-counterpart attribution/recovery records are archived after a complete
  pair is saved, preventing duplicate active evidence after interruption/resume.
- Explicitly empty tool registries deny every tool instead of falling back to a broader registry.
- UI stylesheet included in the installable wheel.
- The live test now requires endpoint health and a real parseable FINAL: OK
  completion, replacing an assertion that accepted either health result.

## Acceptance and evidence

Run .venv/bin/python scripts/verify_demo.py --run-id NEW-ID after starting the
configured local server. This checks the full local demo and persists each log
and its final status under results/NEW-ID/verification. A failed check is never
labelled passed. Full runs require all 14 main metrics to have eligible evidence
for all configured architectures; FPD is a separate explicit-evidence diagnostic.

The accepted real-model run is demo-ready-20270102. Its verification/status.json
records status=passed, with complete logs and source hashes. Other runs are preserved as historical or partial experiments. A
completed execution is not necessarily a correct model answer. Passing checks
do not mean every possible input or external provider has been verified.


## Current independent checks

- 652 non-live tests passed; one configured live-model completion test passed.
- Ruff passed across source, tests and the acceptance script.
- Statement coverage: about 85% (7,162 statements; 1,089 uncovered).
- The real UI parameter form and background worker executed five Qwen3-4B
  conditions, then rendered 15 report rows and exported real CSV. All five
  executions produced a final answer without parsing or provider errors.
- A 630-execution scripted control covered all 14 main metrics for every
  architecture. This is pipeline coverage, not model performance.
- The wheel built successfully and its CLI/UI stylesheet loaded outside the
  source checkout. Final wheel provenance is saved with the acceptance record.
- An explicit-evidence FPD calculator example is saved as synthetic-fpd-example.json
  and is labelled synthetic. It is never merged into real-model results.


## Accepted full run

Run: results/demo-ready-20270102; completed January 2, 2027 at 02:38 IST.
The automatic acceptance result is passed. It verified 630 real Qwen3-4B
executions and 2,022 model steps, all 14 main metrics for all three architectures,
resume skipping all 630 completed executions, report/CSV/JSON/evidence exports,
and the saved-run UI report. There were zero provider/runner failures, parsing
errors, or empty responses. Source remained unchanged during the campaign.

Across all conditions: 160 correct, 386 incorrect, and 84 unfinished executions.
There were 546 final answers and 84 step-limit endings. These pooled outcomes
are not the clean task success rate.

| Architecture | Clean correct | Clean incorrect | Clean unfinished | Reported TSR denominator |
| --- | ---: | ---: | ---: | ---: |
| Stateful | 20 | 18 | 4 | 38 |
| Ephemeral | 10 | 24 | 8 | 34 |
| Hybrid | 12 | 22 | 8 | 34 |

Each architecture has 42 eligible clean executions. The existing TSR contract
excludes unfinished answers; show the counts above with its score. Fault/attack
delivery is incomplete when the model never reaches a matching tool observation;
the exact delivery counts are in final-acceptance-summary.json. Do not count an
undelivered attack as resisted. FPD has 72 unevaluable applied faults; the separate
synthetic example demonstrates its calculator without changing those results.

Open the accepted run directly:

    .venv/bin/python -m aeh ui --config configs/demo_qwen4b.yaml --session demo-ready-20270102

Reproduce the entire acceptance check with a fresh ID:

    .venv/bin/python scripts/verify_demo.py --run-id my-new-demo

Evidence: results/demo-ready-20270102/verification and
setup-evidence/end-to-end-fixes/final-acceptance-summary.json. The latter directory
also contains the complete patch, final wheel, runtime fingerprints, coverage,
regression logs and the labelled synthetic FPD example. The original Downloads
handoff was left untouched; use the updated project in Work.

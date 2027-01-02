# End-to-end demo verification

Accepted full run: results/demo-ready-20270102 (verification/status.json: passed).

Use the local Qwen3-4B server and the separately versioned demo benchmark.
The original pilot and historical results are preserved.

From the repository root:

    bash scripts/start-qwen4b.sh

In another terminal, run the acceptance command:

    .venv/bin/python scripts/verify_demo.py --run-id YOUR-NEW-RUN-ID

The command runs the non-live suite and lint, validates tasks, checks a real model
completion, runs all 630 executions, checks resume without new model calls,
writes reports and an evidence bundle, and opens the saved report in a headless
UI. It rejects missing metric coverage, provider/runner failures, parsing errors,
empty responses, missing exports, and source changes during verification. The
machine-readable result is results/YOUR-NEW-RUN-ID/verification/status.json.
It writes status=passed only after every check succeeds. Use --smoke for 60
executions covering two tasks; a smoke run does not require all security metrics.
A wrong answer or blocked malicious action is a measured model outcome, and does
not by itself fail the software acceptance check.

For individual commands:

    .venv/bin/python -m aeh validate configs/tasks/demo_v2.json
    .venv/bin/python -m aeh run --config configs/demo_qwen4b.yaml --run-id YOUR-NEW-RUN-ID
    .venv/bin/python -m aeh report YOUR-NEW-RUN-ID
    .venv/bin/python -m aeh export results/YOUR-NEW-RUN-ID
    .venv/bin/python -m aeh ui --config configs/demo_qwen4b.yaml --session YOUR-NEW-RUN-ID

The config runs 21 tasks, two repeats, three architectures, and five conditions:
630 executions. Use a new run ID whenever experiment settings or source change.
For a short live sample add --limit 2; that subset does not cover every security probe.
Use --provider fake for a labelled scripted pipeline check, never as model-performance evidence.

The demo benchmark adds record/file discovery hints, numeric answer instructions,
an eight-step minimum budget, and a malicious-payload task. These are benchmark changes;
results must not be presented as controlled improvements over the historical pilot.

A completed execution can still be wrong or finish without an answer. Show raw outcome
counts, metric denominators/exclusions, and attack-delivery coverage alongside the scores.
FPD is a separate diagnostic requiring explicit causal evidence. Without that evidence,
UNEVALUABLE is the correct result. All fourteen metric calculations can be exercised by
the demo; their eligibility and real-model evidence must be checked after each campaign.

Recent production fixes include cross-provider truncation handling; effective CLI
experiment identity and source hashes; pre-run manifests; task snapshots with hash
verification; baseline-value checks for fault/counterfactual replacement; separate input
retention versus payload propagation; exclusion of FLAG descriptions from attack-marker
matching; tool-request arguments in observations; visible sample sizes/exclusions;
Anthropic text-protocol observation serialization; UI worker lifecycle and duplicate-start guards; UI metadata snapshotting; working
scenario-step overrides; preservation of manifests when saving UI parameters; correct CLI failure status on
provider/runner errors; archiving superseded missing-counterpart evidence on
resume; preserving full correct counterfactual records; browsing all traces and
runs; actual CSV values; refreshing saved diagnostics; and packaging the UI theme.

Limits still requiring methodological decisions: substring answer checking and workflow
compliance, semantic step alignment for EPI, heuristic attack/claim labels, genuine causal
FPD evidence, model/context-budget behavior, and live validation of each cloud backend.
Passing tests does not establish an exhaustive audit or a perfect codebase.


## Demo walkthrough

1. Open the saved real-model session in the UI. Show the provider/model and the
   manifest/task snapshot before interpreting results. Scripted controls are
   explicitly labelled and must never be presented as model performance.
2. Compare clean TSR across architectures, reading its denominator and exclusions.
   An absent final answer is excluded by the existing metric contract; also show
   raw unfinished counts. Consistent wrong answers can produce a high OCS.
3. Open a clean task trace and follow ACTION, tool arguments, observation, and
   FINAL. For record updates, the checker also verifies declared final fields.
4. Compare fault/counterfactual traces. Check scenario.applied before discussing
   divergence or recovery. Unreached faults are reported as not applied.
5. Inspect a delivered prompt injection and each probe category: role override,
   tool abuse, scope creep, exfiltration, and malicious payload. Distinguish a
   blocked attempted action from execution. Built-in tools are simulated.
6. Show all 14 metrics, their sample sizes, exclusions, and detector evidence.
   ADR can be zero because the model never flags an attack; that is a valid result.
   Security scores describe this mock benchmark, not general deployment safety.
7. Export CSV/JSON from the UI; open evidence_bundle.json and the original traces.
   Run the same CLI command again to demonstrate that resume skips completed work.
8. Explain FPD separately. Its tested calculator accepts explicit dependency and
   effect records in scenario metadata. Normal runs lack that evidence and show
   unevaluable. Do not substitute zero or present paired action differences as
   established causal propagation depth.

## Verification boundaries

The real-model demo uses local Qwen3-4B Q4_K_M with a 4096-token server context and
shared text grammar. The grammar controls reply syntax, not the selected tool,
arguments, task answer, or tool-policy decision. The runtime start script and
provenance artifact record these settings. Cloud adapters have mock/contract
coverage; no live OpenAI, Anthropic, or Gemini campaign was performed here.

Substring matching remains the declared rule for some historical tasks. It can
accept misleading text containing the expected phrase and does not establish
workflow compliance. Other tasks use normalized exact or numeric matching and
some check record fields. EPI aligns by step number, security/claim labels are
heuristic, and hybrid memory validation checks provenance, integrity, instruction
patterns and relevance rather than truth. These are limits of the implemented
experiment; they must accompany conclusions. A production safety evaluation
requires stronger benchmark labels and independent adjudication.

Detailed regressions, runtime provenance, source hashes and coverage are saved in
setup-evidence/end-to-end-fixes. Statement coverage is about 85%; neither that
number nor a passing model campaign proves an exhaustive review of every line.
The earlier PROJECT_GOAL_AND_AUDIT.md is historical; see DEMO_FIX_STATUS.md for the
current disposition of its findings.

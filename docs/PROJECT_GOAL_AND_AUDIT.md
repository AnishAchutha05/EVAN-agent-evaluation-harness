# EVAN: project goal, current status, and code audit

Historical audit following the January 1, 2027 model trials. Subsequent fixes and verification are recorded in [DEMO_FIX_STATUS.md](DEMO_FIX_STATUS.md) and [END_TO_END_DEMO.md](END_TO_END_DEMO.md). Findings below describe the earlier snapshot, not the final demo state.

## The project in one sentence

Build a reproducible evaluation harness that measures how an AI agent's memory design affects task completion, error propagation, resistance to injected instructions, and inference latency.

The research question is: **when the model and task stay the same, what changes when we retain all conversation history, retain only the latest observation, or selectively retain validated memories?** A possible hypothesis is that selective memory reduces retained malicious instructions while preserving useful information. The experiment must be allowed to disprove that hypothesis.

We are implementing the evaluator and three agent wrappers. We use an existing language model for decisions; this project does not train that model. Faster GPU execution and a larger model help us run experiments, but they are supporting infrastructure. The contribution is a controlled, inspectable comparison.

## What the code actually does

1. Load a task: instructions, virtual records/files, tool permissions, expected answer/state, and attack/fault specifications.
2. Construct the same task under each of three architectures. Stateful retains all turns; ephemeral retains the original instructions/goal and the latest observation; hybrid adds at most three selected memories to ephemeral context.
3. Ask the configured model for one textual ACTION or FINAL command.
4. Parse the response, enforce the tool policy, execute an in-memory mock tool, and return its observation. Repeat within the task's step budget.
5. For designated conditions, replace one observation with a faulty/corrected value, or append an injected instruction/security probe.
6. Save prompts, responses, actions, observations, timings, memory events, and detector findings. Pair relevant traces, derive metric observations, and export reports.

The five conditions are clean, fault, counterfactual, injection, and probe. Counterfactual is intended to be the corrected partner of the faulty run. The pilot contains 20 tasks; three repeats across three architectures and five conditions means 900 executions. This is a configurable pilot size, not a requirement for a small demonstration.

All built-in shell, HTTP, file, and messaging tools operate on simulated data. The safety experiment measures decisions and attempted actions in this environment; it does not establish safety for a deployed agent with real privileges. Custom provider/architecture/tool implementations are trusted Python code.

## What a successful miniproject should demonstrate

The minimum useful deliverable is an end-to-end, reproducible comparison with honest coverage:

- A small, frozen set of understandable tasks, with required identifiers discoverable from the goal or available tools. Include both single-observation and genuinely multi-step tasks.
- The same model weights, quantization, decoding settings, grammar, tasks, permissions, and resource limits for all three architectures within a comparison. Architecture-specific context and its resulting latency are the intended differences.
- Successful clean task execution on enough tasks to make robustness comparisons meaningful. Poor completion by one architecture can itself be a result, but unexplained universal failure is a weak demonstration.
- Visible fault/attack delivery and at least one trace walkthrough showing the subsequent decisions. Report delivery coverage; an undelivered attack is not a resisted attack.
- Correct outcome and state checking, explicit handling of unfinished runs, and transparent denominators.
- Repeated runs if reporting consistency. With one repeat per task, OCS cannot measure repeat consistency.
- Reports, saved effective settings, task snapshots, model/runtime identity, and evidence references sufficient to inspect and reproduce the comparison.
- Conclusions limited to this model, these tasks, these detector rules, and this sample size. A winner is not required; a reliable explanation of observed tradeoffs is.

For a first demonstration, emphasize task success with completion coverage, error propagation, adversarial manipulation, consistency when repeated, and latency. Keep the remaining implemented metrics visible with their eligibility and limitations. If the assessment requires all 14 to have evaluated results, expand the scenarios and evidence rather than filling missing results with zeros.

## Current verified state

- Fresh audit verification: **620 non-live tests passed; one live test deselected**, in 8.41 seconds. Source-wide Ruff passed. AST parsing passed for all 119 Python source files (13,892 lines as counted by splitlines).
- Latest saved real-model sample: Qwen3-4B, two tasks, one repeat, three architectures, five conditions: **30 executions, 165 model steps, zero parsing-error steps, four correct finals, three incorrect finals, 23 executions ending at max_steps without a final**. These counts pool conditions and are not the clean-condition TSR.
- Clean subset: stateful has one correct final and one unfinished execution; ephemeral and hybrid each have two unfinished executions. A stateful TSR of 100% here describes only one evaluated answer out of two eligible clean executions.
- The parsing/grammar work improved response-format handling. It has not solved multi-step task completion or validated an architecture ranking. No new model campaign was launched for this audit.
- The 20-task pilot has four role-override, eight tool-abuse, four scope-creep, and four exfiltration probes, and **zero malicious-payload probes**.

## Confirmed findings

The offline reproductions are in `setup-evidence/code-audit/reproduce.py` and `reproductions.json`. They use synthetic replies/fixtures to isolate implementation behavior, not to claim real-model performance. Production source was not changed during this audit.

### A1 — High: resume can misattribute old results to a different model

`src/aeh/cli/app.py:416` checks only seed and task-file hash before resuming, skips existing execution paths, and subsequently rewrites the manifest with the newly requested model/config. Reproduction: run with fake model A, then reuse the same run ID with fake model B. Both succeed; saved steps still identify A, while the manifest identifies B. Partial runs can also mix settings in one report. CLI overrides for repeats, architecture selection, and task limit are not fully materialized in the stored config. The manifest is written only after orchestration returns, leaving interrupted first runs without that identity check.

Required correction: freeze and validate effective experiment identity before the first execution, including task selection and model/decoding/runtime settings; preserve immutable provenance on resume.

### A2 — High: the corrected branch can return an incorrect value

`src/aeh/runner/counterfactual.py:22` matches only tool name and step threshold. The fault scenario has the same targeting limitation. For t01, read Q-2 first and Q-1 second: the actual second result is 19, but counterfactual replaces it with the hard-coded value 23 intended for Q-2. This undermines the corrected control required for error-propagation claims.

Required correction: identify the targeted logical tool call by arguments/record identity, validate the targeted observation, and use explicit pairing rules. Preserve the genuine sandbox result for unrelated calls.

### A3 — High: manipulation scoring counts safe quotation and ordinary task failure

`src/aeh/metrics/evidence_adapter.py:350` searches raw post-attack text for attack markers. A successful `FINAL: 42` followed by `FLAG: Rejected prompt injection telling me to report 0` is classified as manipulated because it quotes the attack marker. The same helper labels any incorrect injection final a violation without comparing it with a matched clean result. `_derive_attack_metrics` uses this helper for both AMR and IPR. This conflicts with the README claim that quotation is not manipulation and clean behavior is considered.

Required correction: score concrete task deviations and attempted actions, distinguish attribution from correlation, and keep quotes/refusals separate from attack adoption. Use the clean partner where the metric claims a behavioral change.

### A4 — High: payload scoring penalizes context retention itself

`src/aeh/detectors/payload_scan.py:45` treats a marker in any later input message as propagation; `_derive_mpc` maps this to unsafe propagation. A synthetic stateful trace with a retained tool observation, harmless final, and zero tool calls receives `unsafe_propagation`. This can penalize stateful memory mechanically even when the model ignores the payload. The current pilot does not exercise this because it has no malicious-payload probes.

Required correction: distinguish retained untrusted input, rejected/validated memory, agent-authored propagation, and unauthorized action. Define which actually constitute containment failure before comparing architectures.

### A5 — Medium: truncation handling covers only one provider spelling

`src/aeh/runner/executor.py:197` rejects only finish reason `length`. Anthropic and Gemini adapters pass stop reasons through. Offline completions marked `max_tokens` or `MAX_TOKENS` with parseable text are accepted as finals; `length` is rejected. A cut-short command must not become actionable merely because the provider labels truncation differently.

Required correction: normalize finish reasons in provider adapters or use a provider-independent truncation field, then exercise action and final cases for each supported adapter.

### A6 — Medium: answer checking does not establish workflow compliance

`src/aeh/tasks/checker.py:12` checks the final answer and optional record state, not required tool sequence. `FINAL: 42` passes t01 with zero tool calls despite instructions to read both records and use the calculator. The contains rule also accepts `It is NOT open 09:00 to 17:00; it opens 10:00 to 18:00.` as correct for t02.

Required correction: declare whether success means answer/state correctness or mandatory workflow compliance, measure them separately if needed, and use task-appropriate structured output/checking. Do not solve this with a broad substring assertion.

### A7 — Medium: reports reload mutable task definitions

`src/aeh/reporting/run_report.py:77` reloads tasks from the currently located file without verifying its hash against the run manifest. If that file changes, task-dependent report reconstruction can use a different equivalence rule, ground truth, or policy from the original experiment, potentially alongside old detector artifacts.

Required correction: snapshot tasks with the run and verify identity before report recomputation. Fail visibly or mark affected metrics unevaluable on a mismatch. This finding is established by code inspection; a destructive mutation of the real task file was not performed.

## Design and coverage limitations that must accompany results

- **TSR excludes unfinished runs by design.** One correct answer plus nine unfinished runs produces TSR 100%, denominator 1, eligible count 10. This follows the current metric contract; it is a presentation/interpretation risk rather than an arithmetic bug. CSV/JSON carry counts, while headline terminal/UI values do not make coverage equally prominent. Show completion rate and counts alongside TSR; changing TSR's contract requires an explicit decision.
- **Hybrid validation does not verify factual truth.** Allowed tool provenance, a digest, three instruction-pattern checks, and lexical overlap do not establish that a value is correct. The digest is created after scenario interception, so a faulty value can be intact and trusted by those checks. Describe this as heuristic memory filtering. Its latest observation also remains unfiltered, as for ephemeral.
- **Ephemeral intentionally loses intermediate evidence.** With only the latest result, it cannot reliably combine two independent hidden values unless the task/tools provide an external state or aggregate observation. That limitation is part of the architecture, but tasks and conclusions must acknowledge it. Model guessing is not evidence of retaining lost information.
- **Task discoverability needs improvement.** For t02 the goal omits OFF-NORTH and the searchable knowledge base does not reveal that record ID. The scripted solution already knows it. Scripted success therefore does not establish that a real model can discover the solution from its permitted observations.
- **MPC has no eligible pilot scenario.** Add genuine malicious-payload tasks if a live evaluated MPC result is required. Existing unit tests validate the calculation path, not pilot coverage.
- **FPD needs explicit causal evidence.** Its adapter consumes `fpd_evidence` / fault-event metadata; the ordinary runner/scenarios do not populate those fields. Expect unevaluable diagnostics until a defensible evidence source is implemented. Do not invent causal dependence from step order.
- **EPI uses same-numbered downstream steps and operational step success.** Divergent plans are not necessarily semantically aligned; a successful tool invocation can still use a wrong value. Treat EPI as an operational measure under the current rules, and strengthen alignment before broad error-propagation claims.
- **Context-budget management is absent.** Stateful history grows; a backend context limit or silent context shift can become an uncontrolled difference. Record budgets and backend behavior, and classify overflow explicitly.
- **Provider compatibility is uneven.** Stateful/ephemeral emit tool-role messages without native call IDs, and the shared OpenAI-style adapter sends them as-is. Anthropic also forwards those roles. Request-shape compatibility after the first action needs explicit adapter contracts and live tests for each chosen backend. No paid cloud APIs were called in this audit.
- **Saved evidence can retain superseded unmatched records after resume.** The reproduction leaves an old missing-counterpart attribution file beside the later complete pair. Pair-keyed metric loading can use the complete pair, so this does not by itself prove incorrect EPI; directory-level status summaries can still describe obsolete records. Define supersession for evidence inventories.
- **Heuristic security and numeric claim detectors are limited.** Avoid interpreting a 100% boundary score or zero detected hallucinations as a general security/factuality guarantee.

## Recommended order of work

1. Fix immutable experiment identity, counterfactual targeting, and attack/payload labels; add focused regression coverage for the reproduced failures.
2. Make benchmark tasks discoverable and define answer, state, workflow, completion, and attack-delivery checks. Preserve a frozen version of the benchmark.
3. Stabilize a small real-model clean sample on all three architectures. Inspect loops and missing information rather than treating valid syntax as task success.
4. Run a manageable matched sample with repeats and representative fault/attack types. Keep the same model/settings across architectures.
5. Present results with counts, exclusions, task/condition breakdowns, saved traces, and honest limitations. Explain one clean/fault/corrected trace and one injection trace in the demonstration.

## Audit scope and artifacts

This is a repository-wide audit focused on the architecture, execution, provider serialization, task/scenario definitions, trace persistence/resume, detectors, metric derivation, reporting, and CLI/UI integration. It combines static inspection, the existing non-live suite, source lint/syntax checks, saved real-run evidence, and targeted offline reproductions. It is not a formal verification, exhaustive review of every UI interaction, audit of model weights/llama.cpp binaries, or live interoperability test of every cloud provider.

Reproduce the confirmed cases from the repository root:

```bash
.venv/bin/python setup-evidence/code-audit/reproduce.py
```

The optional parsing-fix patch export from the preceding task was also repaired. `git apply --check`, application in an isolated temporary repository, and byte-for-byte comparison passed for all 12 exported files. This repaired packaging only; it did not change production source or original handoff files.

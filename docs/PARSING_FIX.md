# Parsing fixes — January 1, 2027

The larger-model sample now runs without parsing errors when using the included
Qwen3-4B launcher. This fixes response formatting; task accuracy remains limited.

## What changed

- The parser accepts one canonical JSON action or an unambiguous function-style
  text call. Positional arguments require registered tool metadata. Literal
  values are read from a bounded AST; Python code is never evaluated.
- Whole-reply text/JSON fences and complete leading thinking blocks are handled.
  Reasoning commands are ignored. Flags are separated from final answers.
- Multiple actions or mixed ACTION/FINAL replies execute nothing. Duplicate
  arguments/keys, unpacking, expressions, non-finite numbers, and oversized or
  incomplete replies are rejected.
- Tool help shows JSON argument objects instead of Python-like signatures.
  Prompts and error feedback emphasize one command followed by a tool result.
  The worked answer overlapping task t01 ground truth was removed.
- Replies ending at the output token limit are recorded as parse errors and
  never executed or scored as answers, even if their partial text looks valid.
- The Qwen3-4B launcher enables configs/grammars/evan.gbnf in llama.cpp, requiring
  one ACTION with a JSON object or one FINAL answer, with an optional FLAG line.
  The same grammar applies to all three architectures.

The grammar permits all tool identifiers, including forbidden and unknown tools,
and arbitrary argument values and answer text. It does not supply answers or
bypass sandbox policy. Native function calling remains unsupported. Live grammar
smoke probes confirmed forbidden and unknown names remain representable; no
tools were executed during those probes.

## Verification

**620 non-live tests passed**, along with one live test. Changed-file Ruff and
shell syntax checks passed. Regression tests cover the observed 4B failures,
ambiguous commands, code-like payloads, thinking blocks, policy enforcement,
truncation, and all three architectures. A headless UI check confirmed the final
report shows 30 executions, zero parsing errors, 15 metric/diagnostic rows, and
the correct real-model badge.

Parsing the original saved replies offline recovered 110 of its 150 rejected
steps; the remaining 40 contained multiple commands and were still rejected.
That replay did not execute tools, rescore, or modify the original results.

Fresh Qwen3-4B Q4_K_M samples, each using t01/t02, one repeat, all three
architectures, and all five conditions:

| Setup | Parse-error steps / model steps | Correct | Incorrect | Unscored | Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 150 / 180 | 0 | 0 | 30 | 51 s |
| Parser and prompt fixes | 35 / 170 | 3 | 4 | 23 | 50 s |
| Fixes plus text grammar | **0 / 165** | **4** | **3** | **23** | **47 s** |

Final run: rtx-qwen3-4b-grammar-fix-20270101. Seven executions reached a final
answer; 23 reached the step limit. There were no runner/provider failures, empty
replies, or token-limit stops in that sample. Task failures and loops remain
visible as evaluation outcomes.

Counts span all conditions. TSR uses clean executions and excludes unscored
outcomes. On clean t01/t02, stateful had one correct and one unscored execution;
ephemeral and hybrid each had two unscored executions. Show those counts beside
TSR. One repeat on two tasks cannot establish general accuracy or safety.

These samples change prompt/parser behavior and then decoding constraints.
Use the same grammar for future model comparisons; these results do not isolate
model size or parser changes alone. The grammar uses one-line final answers.
Argument values can still be invalid for a tool, and token limits can still
interrupt generation; the runner rejects truncated replies.

## Use it

The 4B server is running on localhost port 8091. To start it later, first check
health; run the startup command only if the server is stopped:

~~~bash
cd /home/karanth/Work/EVAN-agent-evaluation-harness
curl --max-time 5 http://127.0.0.1:8091/health
bash scripts/start-qwen4b.sh
~~~

The original runtime entry point, ../evan-local-runtime/start-qwen3-4b.sh,
forwards to that project launcher. Keep the 1.7B server stopped to leave GPU room.
Set EVAN_RUNTIME_DIR if the runtime is stored elsewhere.

Open the saved report without making model calls:

~~~bash
.venv/bin/python -m aeh ui --config configs/local_qwen4b.yaml --session rtx-qwen3-4b-grammar-fix-20270101
~~~

For another 30-execution demonstration, use a fresh run ID:

~~~bash
.venv/bin/python -m aeh run --config configs/local_qwen4b.yaml --limit 2 --runs 1 --run-id my-fresh-fixed-demo
.venv/bin/python -m aeh report my-fresh-fixed-demo
.venv/bin/python -m aeh export results/my-fresh-fixed-demo
~~~

To measure unconstrained format compliance, start a stopped server with
EVAN_TEXT_GRAMMAR=0 bash scripts/start-qwen4b.sh and use a new run ID. The parser
alone does not force the model to follow the protocol. Keep constrained and
unconstrained results separate.

Old results remain intact. Each new run has metrics, exports, traces, runtime
provenance, and source hashes under its results directory. Tests, comparison
data, offline replay, and a reviewable patch are in setup-evidence/parsing-fix/.

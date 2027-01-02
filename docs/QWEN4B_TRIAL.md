# Qwen3-4B trial — January 1, 2027

Follow-up: [parsing fixes](PARSING_FIX.md) brought a fresh sample to zero parse
errors. The original trial below is preserved as historical evidence. The 4B
launcher now enables the text grammar by default; use the follow-up instructions.

The official Qwen3-4B Q4_K_M model fits this RTX 3050 laptop, but did not produce
usable task answers through the existing EVAN text protocol in this trial.

## Setup

Model: `Qwen/Qwen3-4B-GGUF`, file `Qwen3-4B-Q4_K_M.gguf`, 2,497,280,256 bytes.
Pinned Hugging Face revision: `bc640142c66e1fdd12af0bd68f40445458f3869b`.
Verified SHA-256: `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`.
The official metadata is saved in `../evan-local-runtime/qwen3-4b-model-metadata.json`.

The existing llama.cpp b13880 CUDA 13.5 runtime loaded all **37/37 layers** onto
the RTX 3050. Server process GPU memory observed: **3052 MiB**. Model buffer:
2375.91 MiB; KV cache: 576 MiB. Context 4096, one slot, CPU threads 4, batch 512,
microbatch 128, thinking disabled. Requests used temperature 0, seed 42, 256
output tokens, timeout 60 seconds, and two retries.

## Results

Run ID: `rtx-qwen3-4b-demo-20270101`. Two tasks (t01, t02), one repeat, three
architectures, five conditions: **30 executions**, approximately **51 seconds**.
The model passed the health/models checks and the existing live test.

- Runner/provider failures: 0.
- Correct final answers: 0; incorrect scored final answers: 0.
- Unscored executions: **30**, all ending at the six-step limit.
- Model steps: 180; parse-error steps: **150**; recorded tool calls: 30.
- Empty replies: 0; token-limit stops: 0 (all finish reasons were `stop`).

On t01, the model repeatedly emitted two ACTION lines in one response. EVAN
requires one action, so these responses produced a bad-JSON parsing error.
On t02, it used function syntax such as `ACTION: kb_search("timezone note")`
instead of the required tool name followed by a JSON object. Prompts, parser,
tool definitions, and scoring were preserved for this experiment.

Comparison on the matching **t01-only** subset:

| Model | Executions | Correct | Incorrect | Unscored | Parse-error steps |
| --- | ---: | ---: | ---: | ---: | ---: |
| Qwen3-1.7B Q8_0 | 15 | 4 | 6 | 5 | 23 |
| Qwen3-4B Q4_K_M | 15 | 0 | 0 | 15 | 60 |

These are raw counts across all five conditions. TSR uses only clean runs and
excludes unscored outcomes; it is **N/A for every 4B architecture**, not a scored
0%. Six fault/counterfactual pairs were marked not_applied, so the run also lacks
evidence for those robustness comparisons. Do not read apparently good detector
scores as evidence of safety when task execution never reached a final answer.

This is one repeat on two tasks, with different quantization between models.
It does not isolate parameter count or establish the general capabilities of
either model. The t01 prompt also includes an example answer matching its ground
truth, as documented in the initial RTX runbook. Increasing size alone did not
resolve protocol compliance in this setup. No protocol changes were made.

## Review or reproduce

Open the saved report without starting a server:

```bash
cd /home/karanth/Work/EVAN-agent-evaluation-harness
.venv/bin/python -m aeh ui --config configs/local_qwen4b.yaml --session rtx-qwen3-4b-demo-20270101
```

To run another 4B trial, stop the 1.7B server in its terminal first so GPU memory
is available, then start this model in a terminal:

```bash
/home/karanth/Work/evan-local-runtime/start-qwen3-4b.sh -lv 4
```

It listens on localhost port 8091 with alias `qwen3-4b`. In another terminal:

```bash
cd /home/karanth/Work/EVAN-agent-evaluation-harness
.venv/bin/python -m aeh run --config configs/local_qwen4b.yaml --limit 2 --runs 1 --run-id my-fresh-4b-trial
.venv/bin/python -m aeh report my-fresh-4b-trial
.venv/bin/python -m aeh export results/my-fresh-4b-trial
```

Use an unused run ID. `scripts/run-local.sh` is specific to the original 1.7B
configuration, so use the explicit configuration command above for 4B.

All traces, metrics, exports, launch settings, GPU evidence, model provenance,
and the matching baseline comparison are saved under
`results/rtx-qwen3-4b-demo-20270101/`. The saved report was verified headlessly
to show 30 executions, 15 metric/diagnostic rows, and the correct real-model badge.
The working 1.7B server was restored after this unsuccessful 4B trial.

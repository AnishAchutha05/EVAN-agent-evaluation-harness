# RTX laptop setup — January 1, 2027

For the later Qwen3-4B setup with parsing fixes, see [PARSING_FIX.md](PARSING_FIX.md).
That 4B server is now active on port 8091; this initial 1.7B setup is preserved
below. Do not run both model servers simultaneously on the 4 GB GPU.

Working copy: `/home/karanth/Work/EVAN-agent-evaluation-harness`.
Copied from the supplied patched snapshot, commit `e425470` according to the handoff.
This copy has no Git metadata. The original Downloads handoff and its saved results
were preserved. No patch was reapplied or source code modified.

## Verified environment

- Omarchy 4.6.3 Linux, AMD Ryzen 5 7535HS, approximately 16 GB RAM.
- NVIDIA RTX 3050 Laptop GPU, 4096 MiB VRAM, driver 620.85.02.
- Python 3.14.10; local `.venv` installed with the development dependencies.
- llama.cpp b13880, commit 2836c22f36f803f83b7bf6804f52f3d8ace96562,
  official x64 CUDA 13.5 release and its accompanying CUDA runtime libraries.
- Official Qwen3-1.7B Q8_0 model, identical revision and SHA-256 to the handoff.
- Model and runtime live in `/home/karanth/Work/evan-local-runtime`.
- GPU process memory observed: 2286 MiB. Agent sandbox hides GPU devices;
  the model server was launched outside it. The NVIDIA driver needed no changes.

Runtime archives were checked against the SHA-256 digests in the official release
API response, saved as `../evan-local-runtime/release.json`. The model checksum is
`061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`.

## Open the saved demonstration

```bash
cd /home/karanth/Work/EVAN-agent-evaluation-harness
.venv/bin/python -m aeh ui --config configs/local_qwen.yaml --session rtx-qwen3-demo-20270101
```

Reading saved reports does not require the model server. F2 opens saved sessions,
F7 opens traces, and q quits.

## Run a fresh demonstration

Start the server in a terminal if its health endpoint is not already responding:

```bash
curl --max-time 5 http://127.0.0.1:8090/health
/home/karanth/Work/evan-local-runtime/start-server.sh
```

The server stays bound to localhost. The script requests GPU offload, context 4096,
one slot, four CPU threads, batch 512, microbatch 128, and disabled thinking.
Stop it with Ctrl+C in its terminal. The setup session initially leaves it running.

In a second terminal:

```bash
cd /home/karanth/Work/EVAN-agent-evaluation-harness
bash scripts/run-local.sh --limit 1 --runs 1 --run-id my-fresh-demo
.venv/bin/python -m aeh report my-fresh-demo
.venv/bin/python -m aeh export results/my-fresh-demo
```

Use an unused run ID each time settings change. The existing resume checks do not
validate the full model/runtime identity. This command runs 15 executions: one
task, one repeat, three architectures, five conditions. Add `--only stateful`
for five executions. This configuration does not launch a full 900-execution pilot.

## Validation and result limits

566 non-live tests passed; one live test passed. The live fixture permits either
health boolean, so independent successful HTTP health/models checks and the real
demonstration provide the stronger connectivity evidence. The saved report was
also opened headlessly and verified to show 15 executions, 15 metric/diagnostic
rows, and no scripted-demo badge. Logs and dependencies are in `setup-evidence/`.

`rtx-qwen3-demo-20270101` completed 15/15 executions in approximately 17 seconds,
with zero runner failures. Task outcomes: **4 correct, 6 incorrect, 5 unscored**.
Ten reached final answers; five reached the step limit. There were 23 parse-error
steps, no empty replies, and no token-limit finishes among the 75 model steps.
42 tool calls were recorded. Reports, traces, exports, and runtime provenance are
under `results/rtx-qwen3-demo-20270101/`.

The clean stateful execution succeeded; clean ephemeral and hybrid executions
were unscored. Show those counts beside TSR, which excludes unscored executions.
This sample cannot establish the best architecture or general safety. There is
only one repeat, so OCS is N/A; EER/MPC have no eligible evidence. FPD has three
unevaluable cases. The prompt example `FINAL: 42` overlaps task t01 ground truth
and may confound the example. It was preserved for this reproduction.

The GPU run used different hardware, thread counts, and GPU offload from the old
CPU run. Timing is not a controlled speedup measurement. Parser, truncation,
context-budget, effective-manifest, and resume-identity limitations remain.

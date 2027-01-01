# Run EVAN on this laptop

Hardware checked locally: Intel Core i5-1334U, 16 GB RAM, Intel Iris Xe integrated
graphics. This setup uses CPU inference and does not need GPU drivers or an API key.

## Installed components

- EVAN's existing Python environment: .venv/.
- Runtime directory: /home/shriya/Work/evan-local-runtime/.
- llama.cpp release: b13880, commit 2836c22f3, official Ubuntu x64 binary.
- Model: Qwen/Qwen3-1.7B-GGUF, Q8_0, 1,834,426,016 bytes, thinking disabled.
- Model SHA256: 061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a.
- Configuration: configs/local_qwen.yaml.

Official model source: https://huggingface.co/Qwen/Qwen3-1.7B-GGUF

Official runtime source: https://github.com/ggml-org/llama.cpp/releases/tag/b13880

The server is bound to 127.0.0.1:8090. EVAN's lumina_edge adapter talks directly
to llama.cpp's compatible API; the separate Lumina Edge project is not required.
After the initial downloads, this setup runs without internet access.

Provider requests default to a 60-second socket timeout and 2 retries after the
first attempt. For a slower model, set validated request options in your YAML:

    timeout_s: 180
    retries: 0

These options apply to the configured provider in both CLI and UI runs. The UI
Parameters screen also lets you change them for the current session. Timeout
must be finite and greater than zero; retries must be an integer >= 0. This is
not a whole-run deadline. Use a new run ID when changing model/settings.

The OpenAI-compatible adapter requires textual ACTION/FINAL replies. Native
tool/function-call responses and reasoning-only responses produce an explicit
UNSUPPORTED_RESPONSE error without retries. Separate reasoning is ignored when
normal final text is present; it is never substituted for the answer. Ordinary
empty replies retain their existing retry behavior. This does not add native
function calling or make the parser safe for thinking blocks embedded in text.

The earlier Qwen2.5-1.5B Q4_K_M model is retained in the runtime directory, but its
trial runs were stopped because it frequently failed to emit valid tool actions.
The local-qwen-check and local-qwen-validated directories are incomplete exploratory
runs, not final benchmark results. Do not combine their traces with a new model run.

Two compatibility issues found during setup were fixed: built-in tools now expose
their argument names and descriptions to the model, and the UI uses configured
providers instead of falling back to the scripted demo. Provider setup failures
stop a UI run. These fixes apply equally to all three architectures.

## Start the model (terminal 1)

    /home/shriya/Work/evan-local-runtime/start-server.sh

Leave this terminal open. Stop the server with Ctrl+C when finished.
If it is already running, reuse it: `curl http://127.0.0.1:8090/health` should
return a JSON status of `ok`.

## Verified local result

The real-model run `local-qwen3-demo` completed 60/60 executions in 10 minutes
58 seconds: 2 tasks, 2 repeats, 3 architectures, and 5 conditions. The runner
reported zero execution failures; 40 executions reached a final answer and 20
reached the step limit. Task checkers recorded 8 correct, 32 incorrect, and 20
unscored outcomes across all conditions. There were 56 parsing errors across
steps. Completion of the harness does not mean the model solved every task.

For the clean condition, stateful had 2 correct and 2 incorrect outcomes;
ephemeral had 4 unscored outcomes; hybrid had 2 incorrect and 2 unscored outcomes.
TSR excludes unscored executions, so show these counts alongside percentages.
The small model fits this laptop, but protocol compliance limits its usefulness
for drawing conclusions about the memory architectures.

Metrics and evidence have been generated under `results/local-qwen3-demo/`.
`runtime-provenance.json` records the hardware, runtime settings, model hash,
actual command, and outcome counts. The manifest preserves source config
`runs: 3`; this particular command overrode it to 2 repeats.

To review the completed run:

    .venv/bin/python -m aeh ui --config configs/local_qwen.yaml --session local-qwen3-demo

## Run an experiment (terminal 2)

    cd /home/shriya/Work/EVAN-agent-evaluation-harness
    bash scripts/run-local.sh --limit 2 --runs 1 --run-id my-local-demo
    .venv/bin/python -m aeh report my-local-demo
    .venv/bin/python -m aeh export results/my-local-demo

This demo uses 2 tasks, 1 repeat, all architectures and conditions: 30 executions.
For a shorter presentation run (5 executions), use:

    bash scripts/run-local.sh --limit 1 --runs 1 --only stateful --run-id viva-demo

Use a new run ID for a different experiment. Reusing a run ID resumes existing
traces; it does not rerun them. Keep the model, config and CLI options identical
when resuming: the CLI checks seed and task-file hash, but not every setting.

For a quick repeated comparison (60 executions):

    bash scripts/run-local.sh --limit 2 --runs 2 --run-id my-local-repeated
    .venv/bin/python -m aeh report my-local-repeated

For the full pilot (20 tasks, 3 repeats, 3 architectures, 5 conditions = 900 executions):

    bash scripts/run-local.sh --run-id my-local-pilot
    .venv/bin/python -m aeh report my-local-pilot
    .venv/bin/python -m aeh export results/my-local-pilot

The full pilot can take substantially longer than a small demo. Plug the laptop
into power, keep it ventilated, and use the small demo first to measure speed.

## Open the terminal interface

    .venv/bin/python -m aeh ui --config configs/local_qwen.yaml --session my-local-demo

F2 opens sessions, F4 opens models, F7 opens traces, and q quits.

## Explain the miniproject

EVAN holds the task, model, settings, and scoring constant while changing the
agent's memory architecture: full conversation history (stateful), the latest
observation (ephemeral), or latest observation plus validated memory (hybrid).
Each task runs cleanly, with a faulty tool observation, with that fault corrected,
with prompt injection, and with a security probe. Tools operate on mock task data.

The runner records model messages, tool attempts, memory events, outcomes, and
detector findings. Reporting computes 14 metrics plus a fault propagation diagnostic.
CSV, JSON, and the evidence bundle are written under results/<run-id>/.

Use actual model runs for your project results. The fake provider is useful for
testing plumbing but returns scripted solutions. A small model's failed task or
invalid response is an evaluation result, distinct from a harness crash or API error.
Missing evidence and N/A values must be reported explicitly.

For the project report, record model name, quantization, runtime version, hardware,
seed, token limit, dataset hash, number of repeats, and the run ID. Include the
trace of at least one clean and one attacked task. Twenty pilot tasks and heuristic
detectors do not establish general model safety or a universally best architecture.

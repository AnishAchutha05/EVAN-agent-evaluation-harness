# Sandbox architecture (Phase 1)

## What this phase provides
EVAN can run **1-3 selected architectures** per experiment (built-in, custom, or mixed), with one independent sandbox/runtime record per selected architecture.

Supported selection examples:
- 1/2/3 built-in architectures (stateful, ephemeral, hybrid)
- mixed built-in + custom manifest architectures
- 1/2/3 custom manifest architectures (no built-ins required)

## Two execution paths (trust split)
- **Built-in architectures (trusted):** run in the host EVAN process (normal in-process AgentBase path) for speed/compatibility. They still get independent app-level state (fresh agent instance per execution, independent sandbox record/workspace/namespace).
- **Custom architectures (untrusted):** discovered from a manifest, **never imported into the host EVAN process**. The host launches a sandboxed worker process (python -m aeh.sandbox.worker) and communicates over validated JSON-line IPC. A host-side RemoteArchitectureProxy implements the AgentBase lifecycle and forwards calls to the worker.

Benchmark mock tools remain the host-side virtual tool path (Sandbox/ToolPolicy + deep-copied task world). This is separate from any real capability a worker process might have.

## Custom architecture manifest (static discovery)
Host discovery is static (no host import). Place a manifest next to the architecture code:

eh.architecture.yaml (or .yml/.json)
`yaml
architecture_id: my_custom
name: My Custom Architecture
version: 0.1.0
description: Example
api_version: "1"
entrypoint: my_arch.py:MyCustomAgent
capabilities:
  resources:
    timeout_seconds: 30
    memory_mb: 512
    max_processes: 4
  network:
    enabled: false
`

Rules:
- required: rchitecture_id, 
ame, ersion, entrypoint, pi_version (must be "1")
- entrypoint is 
elative_file.py:ClassName and must be inside the manifest directory
- manifest is validated statically; the entrypoint file is imported only inside the sandboxed worker

Run:
`powershell
='1'  # only for fake/scripted local runs
.\.venv\Scriptseh.exe run --config configs/pilot.yaml --provider fake --limit 1 --runs 1 --run-id demo ^
  --custom-arch examples/custom_architecture/aeh.architecture.yaml --only my_custom,stateful
`
Legacy in-process --custom-arch path.py:Class is refused for security.

## How isolation works (Phase 1, practical)
Per selected architecture:
- unique sandbox_id / runtime identity
- independent workspace + temp directory (
esults/_sandboxes/<run_id>/sandboxes/<sandbox_id>/{workspace,tmp})
- independent agent instance/memory state
- independent tool registry/policy/world per execution (host executor creates fresh Sandbox + deep-copied world)
- independent lifecycle/cleanup

Custom worker protections (Windows, verified in this slice):
- separate worker process (host never imports custom code)
- clean allowlisted environment (no parent env inheritance; provider/API keys not passed)
- dedicated workspace cwd + temp dir
- Windows Job Object limits: kill-on-close, die-on-unhandled-exception, active-process limit, job/process memory limit
- host-side timeout + terminate; Job Object process-tree termination on cleanup
- JSON-line IPC only (validated JSON object, type required, max 2 MiB); no pickle

## Capabilities (requested/granted/enforced)
- Requested capabilities come from the manifest.
- Unsupported capabilities are **rejected as unavailable (fail closed)** with a clear error (e.g. network enabled, host filesystem, shell/subprocess/multiprocessing, dependency install).
- Capabilities are not marked enforced unless actually applied.

## Current supported / unavailable
Supported/enforced (Windows slice): env sanitization, no host env/credential inheritance, workspace cwd + temp, Job Object (kill-on-close, process/memory limits, active process limit), timeout + termination/cleanup, JSON IPC validation.

Unavailable (fail closed / not claimed): network isolation/egress control, host filesystem ACL isolation, restricted token/AppContainer, per-arch dependency installation, Linux bubblewrap/namespaces/seccomp/cgroups backend, brokered model/tool IPC redesign.

## Windows security limitations (honest)
- **Not a complete security boundary.** Job Objects provide resource/lifetime control, not full containment.
- Same-user filesystem access is **not fully isolated** (no ACL/AppContainer). Network access is **not fully isolated**.
- Worker is assigned to the Job Object immediately after creation (small race window; CREATE_SUSPENDED not used because subprocess thread handle is not exposed).
- Built-in architectures run in-process (trusted path).
- Do not treat this as production-grade adversarial sandbox escape protection.

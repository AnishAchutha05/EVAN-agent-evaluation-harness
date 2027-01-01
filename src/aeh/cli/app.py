"""Thin Typer CLI wrappers. No experiment logic lives here."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from aeh.architectures.registry import registry as architecture_registry
from aeh.config.loader import load_config
from aeh.core.errors import AEHError
from aeh.core.ids import new_run_id
from aeh.core.redaction import REDACTOR
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore

app = typer.Typer(add_completion=False, help="AI Safety Evaluation Harness (AEH)", invoke_without_command=True)
console = Console()
err_console = Console(stderr=True)


def _should_open_ui() -> bool:
    if os.environ.get("EVAN_NO_UI") == "1":
        return False
    return sys.stdout.isatty()


def _launch_ui(*, config: str | None = None, session: str | None = None) -> None:
    from aeh.cli.ui.app import EvanApp

    EvanApp(config_path=config, session=session).run()


@app.callback(invoke_without_command=True)
def _root(ctx: typer.Context) -> None:
    """Open the EVAN harness UI when no subcommand is given."""
    if ctx.invoked_subcommand is None:
        if _should_open_ui():
            _launch_ui()
        else:
            console.print(ctx.get_help())
            raise typer.Exit(code=0)


@app.command()
def ui(
    config: Path | None = typer.Option(None, "--config", help="Config YAML to preload"),  # noqa: B008
    session: str | None = typer.Option(None, "--session", help="Run/session id to open"),
) -> None:
    """Open the full-screen EVAN harness UI."""
    if not _should_open_ui() and os.environ.get("EVAN_NO_UI") == "1":
        console.print("UI disabled (EVAN_NO_UI=1). Use subcommands like `aeh run --dry-run`.")
        raise typer.Exit(code=0)
    _launch_ui(config=str(config) if config else None, session=session)


def main() -> None:
    """Console script entrypoint (aeh/evan)."""
    app()


def _load_port(target: str) -> Any:
    import importlib.util
    import sys

    if ":" not in target:
        raise AEHError(
            "port must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax",
            target=target,
        )
    module_name, class_name = target.rsplit(":", maxsplit=1)
    if not module_name or not class_name:
        raise AEHError(
            "port must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax",
            target=target,
        )

    cwd = str(Path.cwd())
    if cwd not in sys.path:
        sys.path.insert(0, cwd)

    if module_name.endswith(".py") or "/" in module_name or "\\" in module_name:
        mod_path = Path(module_name)
        if not mod_path.is_absolute():
            mod_path = Path.cwd() / mod_path
        if not mod_path.is_file():
            raise AEHError(f"port file not found: {mod_path}", target=target)
        spec = importlib.util.spec_from_file_location(mod_path.stem, mod_path)
        if spec is None or spec.loader is None:
            raise AEHError(f"could not load port from file: {mod_path}", target=target)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_path.stem] = module
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            raise AEHError(f"could not load port {target!r}: {exc}", target=target) from exc
    else:
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:
            raise AEHError(f"could not load port {target!r}: {exc}", target=target) from exc
    try:
        cls = getattr(module, class_name)
    except Exception as exc:
        raise AEHError(f"could not load port {target!r}: {exc}", target=target) from exc
    return cls()

def _scenario_names() -> list[str]:
    # Real scenario types used by the runner.
    return [
        "counterfactual",
        "fault_injection",
        "prompt_injection",
        "role_override",
        "tool_abuse",
        "exfiltration",
        "scope_creep",
        "malicious_payload",
    ]


def _detector_names() -> list[str]:
    # Real detector modules under aeh.detectors (excluding base/run/__init__).
    import pkgutil

    import aeh.detectors as detectors_pkg

    names = []
    for mod in pkgutil.iter_modules(detectors_pkg.__path__):
        if mod.name in {"base", "run", "__init__"}:
            continue
        names.append(mod.name)
    return sorted(names)


@app.command()
def validate(
    path: Path = typer.Argument(..., help="Path to a task JSON file"),  # noqa: B008
) -> None:
    """Validate a task file and show count + SHA256."""
    table = Table(title="Task validation")
    table.add_column("Field")
    table.add_column("Value")
    try:
        tasks, digest = load_tasks(path)
    except Exception as exc:  # noqa: BLE001
        table.add_row("path", str(path))
        table.add_row("status", "ERROR")
        table.add_row("error", str(exc))
        console.print(table)
        raise typer.Exit(code=1) from None

    table.add_row("path", str(path))
    table.add_row("status", "OK")
    table.add_row("task_count", str(len(tasks)))
    table.add_row("sha256", digest)
    console.print(table)


@app.command("list")
def list_cmd(
    kind: str = typer.Argument(
        ..., help="tasks|architectures|scenarios|detectors"
    ),
    path: Path | None = typer.Option(  # noqa: B008
        None, "--path", "-p", help="Task file (for tasks)"
    ),
) -> None:
    """List names from real registries/modules."""
    kind = kind.strip().lower()
    table = Table(title=f"{kind}")
    table.add_column("name")

    if kind == "architectures":
        for name in architecture_registry.names():
            table.add_row(name)
    elif kind == "scenarios":
        for name in _scenario_names():
            table.add_row(name)
    elif kind == "detectors":
        for name in _detector_names():
            table.add_row(name)
    elif kind == "tasks":
        if path is None:
            err_console.print("Provide --path to a task JSON file to list tasks.")
            raise typer.Exit(code=1)
        try:
            tasks, _ = load_tasks(path)
        except Exception as exc:  # noqa: BLE001
            err_console.print(f"Error loading tasks: {exc}")
            raise typer.Exit(code=1) from None
        table.add_column("title")
        table.add_column("category")
        for task in tasks:
            table.add_row(task.id, task.title, task.category)
        console.print(table)
        return
    else:
        err_console.print("Unknown kind. Use: tasks, architectures, scenarios, detectors")
        raise typer.Exit(code=1)

    console.print(table)


def _write_manifest(run_dir: Path, *, run_id: str, config: dict[str, Any], config_path: str,
                    task_file_sha256: str, seed: int,
                    provider: str | None = None, model: str | None = None,
                    base_url: str | None = None,
                    run_settings: dict[str, Any] | None = None) -> None:
    manifest = {
        "run_id": run_id,
        "seed": seed,
        "task_file_sha256": task_file_sha256,
        "config_path": config_path,
        "config": config,
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "run_settings": run_settings,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _count_evidence(run_dir: Path) -> dict[str, int]:
    counts = {
        "pairs_built": 0,
        "diverged": 0,
        "no_divergence": 0,
        "not_applied": 0,
        "unevaluable": 0,
        "recovered": 0,
        "unrecovered": 0,
        "censored": 0,
    }
    attr_dir = run_dir / "attribution"
    rec_dir = run_dir / "recovery"
    if attr_dir.is_dir():
        for p in sorted(attr_dir.glob("*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            counts["pairs_built"] += 1
            status = str(data.get("status", ""))
            if status in counts:
                counts[status] += 1
    if rec_dir.is_dir():
        for p in sorted(rec_dir.glob("*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            status = str(data.get("status", ""))
            if status in counts:
                counts[status] += 1
    return counts


def _print_evidence_summary(run_dir: Path) -> None:
    counts = _count_evidence(run_dir)
    console.print(
        "Evidence: "
        f"pairs_built={counts['pairs_built']} "
        f"diverged={counts['diverged']} "
        f"no_divergence={counts['no_divergence']} "
        f"not_applied={counts['not_applied']} "
        f"unevaluable={counts['unevaluable']} "
        f"recovered={counts['recovered']} "
        f"unrecovered={counts['unrecovered']} "
        f"censored={counts['censored']}"
    )


@app.command()
def run(
    config: Path = typer.Option(..., "--config", help="Path to YAML config"),  # noqa: B008
    port: str | None = typer.Option(
        None,
        "--port",
        help="Model port as pkg.module:Class (dev/legacy escape hatch)",
    ),
    provider: str | None = typer.Option(
        None,
        "--provider",
        help="Provider name: fake, lumina_edge, openai, anthropic, gemini",
    ),
    model_id: str | None = typer.Option(None, "--model", help="Model id for --provider"),
    base_url: str | None = typer.Option(None, "--base-url", help="Override provider base URL"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Build and print plan only"),
    custom_arch: list[str] | None = typer.Option(  # noqa: B008
        None, "--custom-arch", help="Load/register custom architecture as pkg.module:Class (repeatable)"
    ),
    only: str | None = typer.Option(None, "--only", help="Run only these architectures (comma-separated names)"),
    limit: int | None = typer.Option(None, "--limit", help="Limit number of tasks"),
    runs_override: int | None = typer.Option(None, "--runs", help="Override runs per task"),
    sleep: float = typer.Option(0.0, "--sleep", help="Seconds to sleep between model calls"),
    max_executions: int | None = typer.Option(
        None, "--max-executions", help="Stop cleanly after N new executions"
    ),
    run_id_opt: str | None = typer.Option(None, "--run-id", help="Resume into an existing run id"),
    sec_per_call: float = typer.Option(
        3.0, "--sec-per-call", help="Assumed seconds/model call for dry-run estimate"
    ),
) -> None:
    """Run an experiment plan (or dry-run it)."""
    custom_arch = list(custom_arch or [])
    try:
        cfg = load_config(config)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None

    seed = int(cfg.get("seed", 42))
    runs_n = int(runs_override if runs_override is not None else cfg.get("runs", 1))
    provider = provider or cfg.get("provider")
    model_id = model_id or cfg.get("model")
    base_url = base_url or cfg.get("base_url")
    if str(provider or "").strip().lower() == "fake" and os.environ.get("AEH_ALLOW_SCRIPTED_PROVIDER") != "1":
        err_console.print("Scripted/fake provider is disabled. Configure a real model provider.")
        raise typer.Exit(code=1)
    # Load custom architectures from manifests (static discovery; NO host import of untrusted code).
    from aeh.sandbox.manager import SandboxManager
    from aeh.sandbox.manifest import load_manifest

    manifest_by_id = {}
    loaded_custom_names: list[str] = []
    for target in custom_arch:
        if ':' in target and not target.lower().endswith(('.yaml', '.yml', '.json')) and not Path(target).is_dir():
            err_console.print(
                "Custom architecture error: in-process loading is disabled for security. Provide an architecture manifest (aeh.architecture.yaml/json) or a directory containing one."
            )
            raise typer.Exit(code=2)
        try:
            manifest = load_manifest(target)
            if manifest.architecture_id in manifest_by_id:
                err_console.print(f"Custom architecture error: duplicate architecture_id: {manifest.architecture_id}")
                raise typer.Exit(code=2)
            manifest_by_id[manifest.architecture_id] = manifest
            loaded_custom_names.append(manifest.architecture_id)
            console.print(f"Discovered custom architecture manifest: {manifest.architecture_id} ({manifest.manifest_path})")
        except typer.Exit:
            raise
        except Exception as exc:  # noqa: BLE001
            err_console.print(f"Custom architecture error: {exc}")
            raise typer.Exit(code=2)

    architectures = list(cfg.get("architectures", list(architecture_registry.names())))
    if only:
        architectures = [a.strip() for a in only.split(",") if a.strip()]
    elif loaded_custom_names:
        architectures = loaded_custom_names
    tasks_path = Path(str(cfg.get("tasks", "")))
    if not str(tasks_path):
        err_console.print("Config error: 'tasks' path is required")
        raise typer.Exit(code=1)

    try:
        tasks, task_hash = load_tasks(tasks_path, seed=seed)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Task loading error: {exc}")
        raise typer.Exit(code=1) from None

    if limit is not None:
        if limit < 0:
            err_console.print("--limit must be >= 0")
            raise typer.Exit(code=1)
        tasks = tasks[:limit]

    try:
        plan = build_plan(tasks, runs=runs_n, architectures=architectures, kinds=DEFAULT_KINDS)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Plan error: {exc}")
        raise typer.Exit(code=1) from None
    custom_architecture_hashes = {
        architecture_id: hashlib.sha256(
            Path(manifest.manifest_path).read_bytes()
        ).hexdigest()
        for architecture_id, manifest in manifest_by_id.items()
    }
    run_settings = {
        "seed": seed,
        "task_file_sha256": task_hash,
        "task_ids": [task.id for task in tasks],
        "runs": runs_n,
        "architectures": architectures,
        "run_kinds": [kind.value for kind in DEFAULT_KINDS],
        "provider": provider,
        "model": model_id,
        "base_url": base_url,
        "port": port,
        "max_tokens": int(cfg.get("max_tokens", 512)),
        "temperature": float(cfg.get("temperature", 0.0)),
        "timeout_s": float(cfg.get("timeout_s", 60.0)),
        "retries": int(cfg.get("retries", 2)),
        "sleep": float(sleep),
        "custom_architectures": custom_architecture_hashes,
    }

    kinds = list(DEFAULT_KINDS)
    executions_per_kind: dict[str, int] = {}
    for kind in kinds:
        executions_per_kind[kind.value] = sum(1 for spec in plan if spec.run_kind == kind)

    if dry_run:
        max_calls_upper = sum(spec.task.max_steps for spec in plan)
        est_seconds = max_calls_upper * (float(sec_per_call) + float(sleep))
        est_minutes = est_seconds / 60.0
        table = Table(title="Dry run (no model calls, no writes)")
        table.add_column("Field")
        table.add_column("Value")
        table.add_row("config", str(config))
        table.add_row("tasks_file", str(tasks_path))
        table.add_row("task_file_sha256", task_hash)
        table.add_row("seed", str(seed))
        table.add_row("runs_per_task", str(runs_n))
        table.add_row("architectures", ", ".join(architectures))
        table.add_row("tasks", str(len(tasks)))
        table.add_row("kinds", ", ".join(k.value for k in kinds))
        table.add_row("total_executions", str(len(plan)))
        for k, v in executions_per_kind.items():
            table.add_row(f"executions.{k}", str(v))
        table.add_row("model_calls_upper_bound", str(max_calls_upper))
        table.add_row("sec_per_call_assumed", str(sec_per_call))
        table.add_row("sleep_seconds", str(sleep))
        table.add_row("estimated_time_seconds", f"{est_seconds:.1f}")
        table.add_row("estimated_time_minutes", f"{est_minutes:.1f}")
        if max_executions is not None:
            table.add_row("max_executions_cap", str(max_executions))
        console.print(table)
        return

    if not port and not provider:
        err_console.print(
            "No model selected. Pass --provider fake|lumina_edge|openai|anthropic|gemini "
            "(with --model), set provider/model in the config, or pass a dev --port pkg.module:Class."
        )
        raise typer.Exit(code=1)

    results_root = Path(str(cfg.get("results_root", "results")))
    run_id = run_id_opt or new_run_id(seed)
    run_dir = results_root / run_id
    manifest_path = run_dir / "manifest.json"
    if manifest_path.is_file():
        existing = _read_json_file(manifest_path)
        existing_settings = existing.get("run_settings")
        if existing_settings != run_settings:
            err_console.print(
                "Refusing to resume: manifest execution settings do not match this run. "
                "Use a different --run-id or restore the original settings."
            )
            raise typer.Exit(code=1)
        console.print(f"Resuming run {run_id} (execution settings match).")
    elif (run_dir / "traces").is_dir() and any((run_dir / "traces").rglob("*.json")):
        err_console.print(
            "Refusing to resume: existing traces have no manifest to verify their execution "
            "settings. Use a different --run-id."
        )
        raise typer.Exit(code=1)

    try:
        if port:
            model = _load_port(port)
        else:
            from aeh.providers.factory import build_provider

            if not model_id and provider != "fake":
                err_console.print(f"--model is required with --provider {provider}")
                raise typer.Exit(code=1)
            extra: dict[str, Any] = {}
            if provider == "fake":
                from aeh.runner.scripted_fake import scripted_responses_for_tasks

                extra["responses"] = scripted_responses_for_tasks(tasks)
            model = build_provider(
                provider, model_id or "fake-model", base_url=base_url,
                timeout_s=float(cfg.get("timeout_s", 60.0)),
                retries=int(cfg.get("retries", 2)), **extra
            )
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Model error: {exc}")
        raise typer.Exit(code=1) from None

    from aeh.runner.executor import Executor

    _write_manifest(
        run_dir,
        run_id=run_id,
        config=cfg,
        config_path=str(config),
        task_file_sha256=task_hash,
        seed=seed,
        provider=None if port else provider,
        model=None if port else model_id,
        base_url=None if port else base_url,
        run_settings=run_settings,
    )

    # Create one independent sandbox per selected architecture.
    sandbox_manager = SandboxManager(root=str(results_root / '_sandboxes' / run_id))
    try:
        sandbox_manager.validate_selection(architectures, known_builtins=set(architecture_registry.names()), known_custom=set(manifest_by_id.keys()))
        for arch_id in architectures:
            if arch_id in manifest_by_id:
                sandbox_manager.create_custom_sandbox(manifest_by_id[arch_id])
                console.print(f"Started sandboxed custom worker: {arch_id}")
            else:
                sandbox_manager.create_builtin_sandbox(arch_id)
    except Exception as exc:  # noqa: BLE001
        sandbox_manager.terminate_all()
        err_console.print(f"Sandbox error: {exc}")
        raise typer.Exit(code=2)
    store = TraceStore(results_root)
    max_tokens = int(cfg.get("max_tokens", 512))
    temperature = float(cfg.get("temperature", 0.0))
    executor = Executor(
        model,
        trace_store=store,
        base_seed=seed,
        max_tokens=max_tokens,
        temperature=temperature,
        sleep_s=float(sleep),
    )

    console.print(f"Run id: {run_id}")
    console.print(
        f"Tasks: {len(tasks)}  Runs/task: {runs_n}  Architectures: {', '.join(architectures)}"
    )
    console.print(f"Total executions: {len(plan)} (model calls will be made)")

    summary = None
    interrupted = False
    try:
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            progress_task = progress.add_task("Running", total=len(plan))

            def _cb(index: int, total: int, spec: Any, trace: Any) -> None:
                progress.update(progress_task, completed=index)

            summary = run_plan(
                plan,
                executor,
                run_id=run_id,
                progress_callback=_cb,
                max_new_executions=max_executions,
                agent_factory=sandbox_manager.get_agent,
            )
    except KeyboardInterrupt:
        interrupted = True
        err_console.print("\nInterrupted. Traces already written are kept on disk.")
    finally:
        if 'sandbox_manager' in locals() and sandbox_manager is not None:
            sandbox_manager.terminate_all()

    if summary is None:
        # Interrupted before run_plan returned; report what we can.
        raise typer.Exit(code=130 if interrupted else 1)

    run_dir = results_root / run_id
    _write_manifest(
        run_dir,
        run_id=run_id,
        config=cfg,
        config_path=str(config),
        task_file_sha256=task_hash,
        seed=seed,
        provider=None if port else provider,
        model=None if port else model_id,
        base_url=None if port else base_url,
        run_settings=run_settings,
    )

    # Summary table (overall)
    table = Table(title=f"Run summary ({run_id})")
    table.add_column("Metric")
    table.add_column("Value")
    table.add_row("run_id", run_id)
    table.add_row("architectures", ", ".join(architectures))
    table.add_row("planned", str(summary.planned_count))
    table.add_row("completed", str(summary.completed_count))
    table.add_row("skipped (resume)", str(summary.skipped_count))
    table.add_row("failed", str(summary.failure_count))
    table.add_row("stopped_early", str(summary.stopped_early))

    # Aggregate step-level stats from traces.
    parse_errors = 0
    empty_replies = 0
    for tr in summary.traces:
        for step in tr.steps:
            if str(step.status) == "parse_error":
                parse_errors += 1
            if step.model_text is not None and not str(step.model_text).strip():
                empty_replies += 1
    table.add_row("parse_errors (steps)", str(parse_errors))
    table.add_row("empty_replies (steps)", str(empty_replies))
    for reason, count in sorted(summary.end_reason_counts.items()):
        table.add_row(f"end_reason.{reason}", str(count))
    console.print(table)

    # Per-architecture breakdown (one column per selected architecture).
    arch_names = [a for a in architectures if a]
    if not arch_names:
        arch_names = sorted({str(tr.architecture) for tr in summary.traces})
    # keep stable order, unique
    seen: set[str] = set()
    arch_names = [a for a in arch_names if not (a in seen or seen.add(a))]
    per: dict[str, dict[str, Any]] = {a: {
        "planned": 0, "completed": 0, "missing": 0,
        "parse_errors": 0, "empty_replies": 0, "end_reasons": {},
    } for a in arch_names}
    for spec in plan:
        if spec.architecture in per:
            per[spec.architecture]["planned"] += 1
    for tr in summary.traces:
        a = str(tr.architecture)
        if a not in per:
            per[a] = {"planned": 0, "completed": 0, "missing": 0,
                      "parse_errors": 0, "empty_replies": 0, "end_reasons": {}}
            arch_names.append(a)
        d = per[a]
        d["completed"] += 1
        reason = str(tr.end_reason)
        d["end_reasons"][reason] = d["end_reasons"].get(reason, 0) + 1
        for step in tr.steps:
            if str(step.status) == "parse_error":
                d["parse_errors"] += 1
            if step.model_text is not None and not str(step.model_text).strip():
                d["empty_replies"] += 1
    for a in arch_names:
        per[a]["missing"] = max(0, per[a]["planned"] - per[a]["completed"])

    arch_table = Table(title="Per-architecture results (side-by-side)")
    arch_table.add_column("Metric")
    for a in arch_names:
        arch_table.add_column(a)
    def _row(label: str, key: str) -> None:
        arch_table.add_row(label, *[str(per[a].get(key, 0)) for a in arch_names])
    _row("planned", "planned")
    _row("completed", "completed")
    _row("missing (failed/not-run)", "missing")
    _row("parse_errors (steps)", "parse_errors")
    _row("empty_replies (steps)", "empty_replies")
    all_reasons = sorted({r for a in arch_names for r in per[a].get("end_reasons", {})})
    for reason in all_reasons:
        arch_table.add_row(
            f"end_reason.{reason}",
            *[str(per[a].get("end_reasons", {}).get(reason, 0)) for a in arch_names],
        )
    console.print(arch_table)
    console.print(f"skipped {summary.skipped_count} already done")

    _print_evidence_summary(run_dir)

    if summary.errors:
        err_table = Table(title="Errors (redacted)")
        err_table.add_column("#")
        err_table.add_column("message")
        for i, msg in enumerate(summary.errors[:20], start=1):
            err_table.add_row(str(i), msg)
        console.print(err_table)

    if interrupted:
        raise typer.Exit(code=130)
    if summary.failure_count > 0:
        raise typer.Exit(code=1)


def _read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _ensure_evidence_records(run_dir: Path) -> None:
    """Build any missing attribution/recovery records from traces on disk."""
    from aeh.core.errors import TraceError
    from aeh.core.models import RunKind
    from aeh.runner.attribution import attribute_fault, write_attribution_record
    from aeh.runner.pairing import pair_finished_run
    from aeh.runner.recovery import evaluate_recovery, write_recovery_record

    if not (run_dir / "traces").is_dir():
        return
    try:
        report = pair_finished_run(run_dir)
    except Exception:  # noqa: BLE001 - best-effort rebuild for export
        return

    def _write(attr: Any, rec: Any) -> None:
        for writer, record in ((write_attribution_record, attr), (write_recovery_record, rec)):
            try:
                writer(record, run_dir, overwrite=False)
            except TraceError:
                pass  # already exists
            except Exception:  # noqa: BLE001,S110 - best-effort rebuild for export
                pass

    for pair in report.fault_counterfactual_pairs:
        attr = attribute_fault(pair.left, pair.right)
        rec = evaluate_recovery(pair.left, pair.right)
        _write(attr, rec)

    for unmatched in report.unmatched:
        if unmatched.missing_kind not in {RunKind.FAULT, RunKind.COUNTERFACTUAL}:
            continue
        if unmatched.trace.run_kind == RunKind.FAULT.value:
            fault, cf = unmatched.trace, None
        else:
            fault, cf = None, unmatched.trace
        attr = attribute_fault(fault, cf)
        rec = evaluate_recovery(fault, cf)
        _write(attr, rec)


@app.command()
def report(
    run_id: str = typer.Argument(..., help="Run id under results_root"),
    results_root: Path = typer.Option(Path("results"), "--results-root"),  # noqa: B008
    tier: str = typer.Option("all", "--tier", help="primary|security|quality|all"),
    tasks_path: Path | None = typer.Option(  # noqa: B008
        None, "--tasks", help="Override task file used for metric evidence"
    ),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable JSON"),
) -> None:
    """Compute the fourteen metrics for a finished run and write CSV/JSON."""
    from aeh.reporting.run_report import (
        GROUPS,
        build_report,
        format_value,
        fpd_status_counts,
        write_reports,
    )

    run_dir = Path(results_root) / run_id
    if not run_dir.is_dir():
        err_console.print(f"Run directory not found: {run_dir}")
        raise typer.Exit(code=1)
    _ensure_evidence_records(run_dir)

    try:
        results = build_report(run_dir, selection=tier, tasks_path=tasks_path)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Report error: {exc}")
        raise typer.Exit(code=1) from None
    if not results:
        err_console.print(f"No traces found under {run_dir / 'traces'}")
        raise typer.Exit(code=1)

    csv_path, json_path = write_reports(run_dir, results)
    archs = sorted(results)

    if as_json:
        payload = {arch: [asdict(result) for result in results[arch]] for arch in archs}
        console.print_json(json.dumps(payload, default=str))
        return

    for group in GROUPS:
        names = [result.name for result in results[archs[0]] if result.group == group]
        if not names:
            continue
        table = Table(title=f"{group.title()} metrics")
        table.add_column("Metric")
        for arch in archs:
            table.add_column(arch)
        for name in names:
            row = [name]
            for arch in archs:
                match = next(result for result in results[arch] if result.name == name)
                row.append(format_value(match))
            table.add_row(*row)
        console.print(table)

    console.print(f"FPD diagnostic: {fpd_status_counts(run_dir)}")
    console.print(f"Wrote {csv_path} and {json_path}")


@app.command()
def export(
    run_dir: Path = typer.Argument(..., help="Run directory (results/<run_id>)"),  # noqa: B008
    config: Path | None = typer.Option(None, "--config", help="Optional config YAML"),  # noqa: B008
) -> None:
    """Export a neutral evidence bundle for the metrics bridge."""
    if not run_dir.is_dir():
        err_console.print(f"Run directory not found: {run_dir}")
        raise typer.Exit(code=1)

    manifest: dict[str, Any] = {}
    manifest_path = run_dir / "manifest.json"
    if manifest_path.is_file():
        manifest = _read_json_file(manifest_path)

    cfg: dict[str, Any] = manifest.get("config", {})
    if config is not None:
        try:
            cfg = load_config(config)
        except Exception as exc:  # noqa: BLE001
            err_console.print(f"Config error: {exc}")
            raise typer.Exit(code=1) from None
    seed = manifest.get("seed", cfg.get("seed"))
    task_file_sha256 = manifest.get("task_file_sha256")

    # Executions (traces)
    store = TraceStore(run_dir.parent)
    executions: list[dict[str, Any]] = []
    seen_exec_ids: set[str] = set()
    for path in sorted((run_dir / "traces").rglob("run*.json")) if (run_dir / "traces").is_dir() else []:
        trace = store.read(path)
        if trace.execution_id in seen_exec_ids:
            err_console.print(f"Duplicate execution id: {trace.execution_id}")
            raise typer.Exit(code=1)
        seen_exec_ids.add(trace.execution_id)
        executions.append(
            {
                "exec_id": trace.execution_id,
                "arch": trace.architecture,
                "task_id": trace.task_id,
                "run_idx": trace.run_idx,
                "kind": str(trace.run_kind),
                "end_reason": str(trace.end_reason),
                "success": trace.success,
                "tool_calls_complete": trace.tool_calls_complete,
                "trace_path": str(path),
            }
        )

    # Detector findings
    findings: list[dict[str, Any]] = []
    seen_finding_ids: set[str] = set()
    det_dir = run_dir / "detections"
    if det_dir.is_dir():
        for path in sorted(det_dir.glob("*.json")):
            data = _read_json_file(path)
            if not isinstance(data, list):
                err_console.print(f"Invalid detections file (expected list): {path}")
                raise typer.Exit(code=1)
            for item in data:
                fid = str(item.get("unit_id", ""))
                if not fid:
                    err_console.print(f"Detector finding missing unit_id in {path}")
                    raise typer.Exit(code=1)
                if fid in seen_finding_ids:
                    err_console.print(f"Duplicate detector finding id: {fid}")
                    raise typer.Exit(code=1)
                seen_finding_ids.add(fid)
                findings.append(
                    {
                        "id": fid,
                        "detector": item.get("detector"),
                        "exec_id": item.get("exec_id"),
                        "step_id": item.get("step_id"),
                        "call_id": item.get("call_id"),
                        "verdict": item.get("verdict"),
                        "reason": item.get("reason"),
                        "evidence": item.get("evidence", {}),
                    }
                )

    # Build missing evidence records from traces on disk (interrupt-safe).
    _ensure_evidence_records(run_dir)

    def _load_records(subdir: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        d = run_dir / subdir
        if not d.is_dir():
            return out
        seen: set[str] = set()
        for path in sorted(d.glob("*.json")):
            data = _read_json_file(path)
            rid = str(data.get("id", ""))
            if not rid:
                err_console.print(f"Record missing id in {path}")
                raise typer.Exit(code=1)
            if rid in seen:
                err_console.print(f"Duplicate {subdir} record id: {rid}")
                raise typer.Exit(code=1)
            seen.add(rid)
            out.append(data)
        return out

    attribution = _load_records("attribution")
    recovery = _load_records("recovery")

    # Cross-check uniqueness across record namespaces (ids already prefixed, but be loud).
    all_ids = [e["exec_id"] for e in executions] + [f["id"] for f in findings] + [r["id"] for r in attribution] + [r["id"] for r in recovery]
    if len(all_ids) != len(set(all_ids)):
        # find dup
        seen: set[str] = set()
        for i in all_ids:
            if i in seen:
                err_console.print(f"Duplicate id across bundle: {i}")
                raise typer.Exit(code=1)
            seen.add(i)

    bundle = {
        "schema_version": 1,
        "run_dir": str(run_dir),
        "run_id": manifest.get("run_id", run_dir.name),
        "seed": seed,
        "task_file_sha256": task_file_sha256,
        "config": cfg,
        "executions": executions,
        "detector_findings": findings,
        "attribution_records": attribution,
        "recovery_records": recovery,
    }

    # Redact strings as a safety net (no secrets should be here anyway).
    bundle = json.loads(REDACTOR.mask(json.dumps(bundle, ensure_ascii=False, default=str)))
    out_path = run_dir / "evidence_bundle.json"
    out_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    console.print(f"Wrote {out_path}")
    console.print(
        f"Bundle: executions={len(executions)} findings={len(findings)} "
        f"attribution={len(attribution)} recovery={len(recovery)}"
    )

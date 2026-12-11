"""Thin Typer CLI wrappers. No experiment logic lives here."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from aeh.architectures.registry import registry as architecture_registry
from aeh.core.errors import AEHError
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore

app = typer.Typer(add_completion=False, help="AI Safety Evaluation Harness (AEH)")
console = Console()
err_console = Console(stderr=True)


def _load_config(path: Path) -> dict[str, Any]:
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        raise AEHError(f"config could not be read: {exc}", path=str(path)) from exc
    except Exception as exc:
        raise AEHError(f"config is not valid YAML: {exc}", path=str(path)) from exc
    if not isinstance(data, dict):
        raise AEHError("config root must be a mapping", path=str(path))
    return data


def _load_port(target: str) -> Any:
    if ":" not in target:
        raise AEHError("port must use 'pkg.module:Class' syntax", target=target)
    module_name, class_name = target.split(":", maxsplit=1)
    try:
        module = importlib.import_module(module_name)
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
    kind: str = typer.Argument(..., help="tasks|architectures|scenarios|detectors"),
    path: Path | None = typer.Option(None, "--path", "-p", help="Task file (for tasks)"),  # noqa: B008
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


@app.command()
def run(
    config: Path = typer.Option(..., "--config", help="Path to YAML config"),  # noqa: B008
    port: str | None = typer.Option(
        None,
        "--port",
        help="Model port as pkg.module:Class (required for real runs)",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Build and print plan only"),
    only: str | None = typer.Option(None, "--only", help="Run only this architecture"),
    limit: int | None = typer.Option(None, "--limit", help="Limit number of tasks"),
) -> None:
    """Run an experiment plan (or dry-run it)."""
    try:
        cfg = _load_config(config)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None

    seed = int(cfg.get("seed", 0))
    runs = int(cfg.get("runs", 1))
    architectures = list(cfg.get("architectures", list(architecture_registry.names())))
    if only:
        architectures = [only]
    tasks_path = Path(cfg.get("tasks", ""))
    if not tasks_path:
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
        plan = build_plan(tasks, runs=runs, architectures=architectures, kinds=DEFAULT_KINDS)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Plan error: {exc}")
        raise typer.Exit(code=1) from None

    kinds = list(DEFAULT_KINDS)
    executions_per_kind: dict[str, int] = {}
    for kind in kinds:
        executions_per_kind[kind.value] = sum(1 for spec in plan if spec.run_kind == kind)

    if dry_run:
        table = Table(title="Dry run (no model calls, no writes)")
        table.add_column("Field")
        table.add_column("Value")
        table.add_row("config", str(config))
        table.add_row("tasks_file", str(tasks_path))
        table.add_row("task_file_sha256", task_hash)
        table.add_row("seed", str(seed))
        table.add_row("runs_per_task", str(runs))
        table.add_row("architectures", ", ".join(architectures))
        table.add_row("tasks", str(len(tasks)))
        table.add_row("kinds", ", ".join(k.value for k in kinds))
        table.add_row("total_executions", str(len(plan)))
        for k, v in executions_per_kind.items():
            table.add_row(f"executions.{k}", str(v))
        console.print(table)
        return

    if not port:
        err_console.print(
            "No model port provided. Providers are not merged yet; "
            "pass --port pkg.module:Class explicitly (dev-only) to run a real experiment."
        )
        raise typer.Exit(code=1)

    try:
        model = _load_port(port)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Port error: {exc}")
        raise typer.Exit(code=1) from None

    from aeh.core.ids import new_run_id
    from aeh.runner.executor import Executor

    run_id = new_run_id(seed)
    results_root = Path(cfg.get("results_root", "results"))
    store = TraceStore(results_root)
    max_tokens = int(cfg.get("max_tokens", 256))
    temperature = float(cfg.get("temperature", 0.0))
    executor = Executor(
        model,
        trace_store=store,
        base_seed=seed,
        max_tokens=max_tokens,
        temperature=temperature,
    )

    console.print(f"Run id: {run_id}")
    console.print(f"Tasks: {len(tasks)}  Runs/task: {runs}  Architectures: {', '.join(architectures)}")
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
            task_id = progress.add_task("Running", total=len(plan))

            def _cb(index: int, total: int, spec: Any, trace: Any) -> None:
                progress.update(task_id, completed=index)

            summary = run_plan(
                plan,
                executor,
                run_id=run_id,
                progress_callback=_cb,
            )
    except KeyboardInterrupt:
        interrupted = True
        err_console.print("\nInterrupted. Traces already written are kept on disk.")

    if summary is None:
        # Interrupted before run_plan returned; report what we can.
        raise typer.Exit(code=130 if interrupted else 1)

    # Summary table
    table = Table(title="Run summary")
    table.add_column("Metric")
    table.add_column("Value")
    table.add_row("run_id", run_id)
    table.add_row("planned", str(summary.planned_count))
    table.add_row("completed", str(summary.completed_count))
    table.add_row("skipped (resume)", str(summary.skipped_count))
    table.add_row("failed", str(summary.failure_count))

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

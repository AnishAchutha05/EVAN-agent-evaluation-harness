"""Thin Typer CLI wrappers. No experiment logic lives here."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from aeh.architectures.registry import registry as architecture_registry
from aeh.config.loader import load_config
from aeh.core.errors import AEHError
from aeh.core.redaction import REDACTOR
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore

app = typer.Typer(add_completion=False, help="AI Safety Evaluation Harness (AEH)")
console = Console()
err_console = Console(stderr=True)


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
                    task_file_sha256: str, seed: int) -> None:
    manifest = {
        "run_id": run_id,
        "seed": seed,
        "task_file_sha256": task_file_sha256,
        "config_path": config_path,
        "config": config,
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
        help="Model port as pkg.module:Class (required for real runs)",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Build and print plan only"),
    only: str | None = typer.Option(None, "--only", help="Run only this architecture"),
    limit: int | None = typer.Option(None, "--limit", help="Limit number of tasks"),
) -> None:
    """Run an experiment plan (or dry-run it)."""
    try:
        cfg = load_config(config)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None

    seed = int(cfg.get("seed", 0))
    runs_n = int(cfg.get("runs", 1))
    architectures = list(cfg.get("architectures", list(architecture_registry.names())))
    if only:
        architectures = [only]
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
        table.add_row("runs_per_task", str(runs_n))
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
    results_root = Path(str(cfg.get("results_root", "results")))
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
            )
    except KeyboardInterrupt:
        interrupted = True
        err_console.print("\nInterrupted. Traces already written are kept on disk.")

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
    )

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

"""Thin Typer CLI wrappers. No experiment logic lives here."""

from __future__ import annotations

import copy
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from aeh.architectures.registry import registry as architecture_registry
from aeh.config.identity import build_execution_identity
from aeh.config.loader import load_config
from aeh.config.local_port import (
    resolve_local_port_identity,
    verify_local_port_identity,
)
from aeh.config.metadata import (
    build_experiment_metadata,
    compare_experiment_metadata,
    experiment_fingerprint,
)
from aeh.config.modes import ALL_RUN_KINDS
from aeh.config.selection import resolve_experiment_selection
from aeh.core.errors import AEHError, ConfigError, RunError, RunLockedError
from aeh.core.redaction import REDACTOR
from aeh.providers.revision import (
    REVISION_STATUS_AVAILABLE,
    RevisionVerificationGuard,
    finalize_run_revision_provenance,
    metadata_model_revision,
    normalize_model_revision,
    observed_revision_from_model,
)
from aeh.providers.settings import resolve_provider_settings
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import build_plan
from aeh.runner.preview import build_preview
from aeh.runner.run_store import (
    RunDirectoryKind,
    RunLock,
    create_manifest_atomic,
    inspect_run_directory,
    update_manifest_atomic,
    validate_run_id,
)
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore

app = typer.Typer(
    add_completion=False,
    help="EVAN — AI Safety Evaluation Harness (local CLI/TUI).",
    invoke_without_command=True,
    no_args_is_help=False,
)
ls_app = typer.Typer(help="List EVAN resources (tasks, architectures, scenarios, detectors, runs, experiments).", no_args_is_help=True)
show_app = typer.Typer(help="Show details for an EVAN run/architecture/task.", no_args_is_help=True)
app.add_typer(ls_app, name="ls")
app.add_typer(show_app, name="show")
console = Console()
err_console = Console(stderr=True)


def _ui_disabled() -> bool:
    return os.environ.get("EVAN_NO_UI") == "1"


def _launch_ui(*, config: str | None = None, session: str | None = None) -> None:
    from aeh.cli.ui.app import EvanApp

    EvanApp(config_path=config, session=session).run()


@app.callback(invoke_without_command=True)
def _root(ctx: typer.Context) -> None:
    """Launch the EVAN TUI when no subcommand is given."""
    if ctx.invoked_subcommand is None:
        if _ui_disabled():
            console.print("UI disabled (EVAN_NO_UI=1). Use CLI subcommands, e.g. `evan plan <config.yaml>`.")
            raise typer.Exit(code=0)
        _launch_ui()
        raise typer.Exit(code=0)


@app.command(hidden=True)
def ui(
    config: Path | None = typer.Option(None, "--config", "-c", help="Config YAML to preload"),  # noqa: B008
    session: str | None = typer.Option(None, "--session", "-s", help="Run/session id to open"),
) -> None:
    """Compatibility alias: launch the TUI (hidden; `evan` launches the TUI directly)."""
    if _ui_disabled():
        console.print("UI disabled (EVAN_NO_UI=1). Use subcommands like `evan run --dry-run`.")
        raise typer.Exit(code=0)
    _launch_ui(config=str(config) if config else None, session=session)


def main() -> None:
    """Console script entrypoint (aeh/evan)."""
    app()


def _load_port(target: str) -> Any:
    import importlib.util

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
def new(
    config: Path | None = typer.Option(None, "--config", "-c", help="Optional config YAML to preload"),  # noqa: B008
) -> None:
    """Open the EVAN TUI to start a new experiment session."""
    if _ui_disabled():
        console.print("UI disabled (EVAN_NO_UI=1). Use `evan plan <config.yaml>` or `evan run <config.yaml>`.")
        raise typer.Exit(code=0)
    _launch_ui(config=str(config) if config else None, session=None)


@app.command()
def version() -> None:
    """Show EVAN package version."""
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as pkg_version

    try:
        v = pkg_version("aeh")
    except PackageNotFoundError:
        v = "0.0.0+unknown"
    console.print(f"evan {v}")


@app.command()
def check(
    config: Path | None = typer.Option(None, "--config", "-c", help="Optional config YAML to validate"),  # noqa: B008
    results_root: Path = typer.Option(Path("results"), "--results-root", "--root", help="Results root to check"),  # noqa: B008
) -> None:
    """Run safe local readiness checks (no model calls, no execution)."""
    from aeh.services.providers import ProviderService

    table = Table(title="EVAN check")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    ok = True

    table.add_row("results_root", "OK" if results_root.exists() or results_root.parent.exists() else "WARN", str(results_root))

    if config is not None:
        try:
            cfg = load_config(config)
            table.add_row("config", "OK", str(config))
            provider = cfg.get("provider")
            model = cfg.get("model")
            table.add_row("provider", "OK" if provider else "WARN", str(provider or "(not set)"))
            table.add_row("model", "OK" if model else "WARN", str(model or "(not set)"))
            try:
                settings = ProviderService().resolve_settings(cfg)
                table.add_row("provider_settings", "OK", f"timeout={settings['timeout_s']} retries={settings['retries']}")
            except Exception as exc:  # noqa: BLE001
                ok = False
                table.add_row("provider_settings", "ERROR", str(exc))
            tasks = cfg.get("tasks")
            if tasks:
                try:
                    loaded, digest = load_tasks(tasks)
                    table.add_row("tasks", "OK", f"{len(loaded)} tasks sha256={digest[:12]}...")
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    table.add_row("tasks", "ERROR", str(exc))
            else:
                table.add_row("tasks", "WARN", "(not set)")
        except Exception as exc:  # noqa: BLE001
            ok = False
            table.add_row("config", "ERROR", str(exc))
    else:
        table.add_row("config", "SKIP", "No --config provided (pass --config to validate config/tasks/provider settings)")

    console.print(table)
    if not ok:
        raise typer.Exit(code=1)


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


def _list_tasks_table(path: Path) -> None:
    from aeh.services.catalog import CatalogService

    try:
        loaded = CatalogService().load_task_catalog(path)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Error loading tasks: {exc}")
        raise typer.Exit(code=1) from None
    table = Table(title="tasks")
    table.add_column("id")
    table.add_column("title")
    table.add_column("category")
    for task in loaded["tasks"]:
        table.add_row(task["id"], task["title"], task["category"])
    console.print(table)


def _list_runs_table(results_root: Path, *, title: str = "runs") -> None:
    from aeh.services.inspection import RunInspectionService

    runs = RunInspectionService(results_root).list_runs()
    table = Table(title=title)
    table.add_column("run_id")
    table.add_column("status")
    table.add_column("mode")
    table.add_column("provider")
    table.add_column("model")
    table.add_column("completed/planned")
    table.add_column("updated_at")
    for run in runs:
        completed = run.get("completed")
        planned = run.get("planned")
        progress = "" if completed is None or planned is None else f"{completed}/{planned}"
        table.add_row(
            str(run.get("run_id", "")),
            str(run.get("status", "")),
            str(run.get("evaluation_mode", "")),
            str(run.get("provider") or ""),
            str(run.get("model") or ""),
            progress,
            str(run.get("updated_at") or ""),
        )
    console.print(table)


@ls_app.command("tasks")
def ls_tasks(
    path: Path = typer.Argument(..., help="Task JSON file"),  # noqa: B008
) -> None:
    """List tasks from a task file."""
    _list_tasks_table(path)


@ls_app.command("archs")
def ls_archs() -> None:
    """List available architectures."""
    from aeh.services.catalog import CatalogService

    table = Table(title="architectures")
    table.add_column("id")
    table.add_column("builtin")
    for item in CatalogService().list_architectures():
        table.add_row(item["id"], str(item.get("builtin", True)))
    console.print(table)


@ls_app.command("scenarios")
def ls_scenarios() -> None:
    """List scenario names."""
    table = Table(title="scenarios")
    table.add_column("name")
    for name in _scenario_names():
        table.add_row(name)
    console.print(table)


@ls_app.command("detectors")
def ls_detectors() -> None:
    """List detector modules."""
    table = Table(title="detectors")
    table.add_column("name")
    for name in _detector_names():
        table.add_row(name)
    console.print(table)


@ls_app.command("runs")
def ls_runs(
    results_root: Path = typer.Option(Path("results"), "--results-root", "--root", help="Results root"),  # noqa: B008
) -> None:
    """List runs/sessions under a results root."""
    _list_runs_table(results_root, title="runs")


@ls_app.command("experiments")
def ls_experiments(
    results_root: Path = typer.Option(Path("results"), "--results-root", "--root", help="Results root"),  # noqa: B008
) -> None:
    """List experiment runs (same artifacts as runs; session=run)."""
    _list_runs_table(results_root, title="experiments")


@show_app.command("run")
def show_run(
    run_id: str = typer.Argument(..., help="Run/session id"),
    results_root: Path = typer.Option(Path("results"), "--results-root", "--root", help="Results root"),  # noqa: B008
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Show details for a run/session."""
    from aeh.services.inspection import RunInspectionService

    try:
        detail = RunInspectionService(results_root).get_run_detail(run_id)
    except RunError as exc:
        err_console.print(str(exc))
        raise typer.Exit(code=1) from None
    if as_json:
        console.print_json(json.dumps(detail, default=str))
        return
    table = Table(title=f"run {run_id}")
    table.add_column("Field")
    table.add_column("Value")
    for key in ["run_id", "status", "has_manifest", "has_run_state", "planned", "completed", "remaining", "failed"]:
        if key in detail:
            table.add_row(key, str(detail.get(key)))
    manifest = detail.get("manifest") or {}
    for key in ["provider", "model", "seed"]:
        if key in manifest:
            table.add_row(key, str(manifest.get(key)))
    console.print(table)
    warnings = detail.get("warnings") or []
    if warnings:
        warn = Table(title="Warnings")
        warn.add_column("warning")
        for item in warnings:
            warn.add_row(str(item))
        console.print(warn)


@show_app.command("arch")
def show_arch(
    arch_id: str = typer.Argument(..., help="Architecture id"),
) -> None:
    """Show basic information about an architecture."""
    from aeh.services.catalog import CatalogService

    items = {item["id"]: item for item in CatalogService().list_architectures()}
    item = items.get(arch_id)
    if item is None:
        err_console.print(f"Unknown architecture: {arch_id}")
        raise typer.Exit(code=1)
    table = Table(title=f"architecture {arch_id}")
    table.add_column("Field")
    table.add_column("Value")
    for k, v in item.items():
        table.add_row(str(k), str(v))
    console.print(table)


@show_app.command("task")
def show_task(
    task_id: str = typer.Argument(..., help="Task id"),
    tasks_path: Path = typer.Option(..., "--tasks", "--path", "-p", help="Task JSON file"),  # noqa: B008
) -> None:
    """Show a task from a task file."""
    from aeh.services.catalog import CatalogService

    try:
        loaded = CatalogService().load_task_catalog(tasks_path)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Error loading tasks: {exc}")
        raise typer.Exit(code=1) from None
    match = next((task for task in loaded["tasks"] if task.get("id") == task_id), None)
    if match is None:
        err_console.print(f"Task not found: {task_id}")
        raise typer.Exit(code=1)
    table = Table(title=f"task {task_id}")
    table.add_column("Field")
    table.add_column("Value")
    for k, v in match.items():
        table.add_row(str(k), str(v))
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
    """Compatibility command: list names (prefer `evan ls ...`)."""
    from aeh.services.catalog import CatalogService

    kind = kind.strip().lower()
    table = Table(title=f"{kind}")
    table.add_column("name")
    catalog = CatalogService()

    if kind == "architectures":
        for item in catalog.list_architectures():
            table.add_row(item["id"])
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
        _list_tasks_table(path)
        return
    else:
        err_console.print("Unknown kind. Use: tasks, architectures, scenarios, detectors")
        raise typer.Exit(code=1)

    console.print(table)


def _manifest_payload(
    *,
    run_id: str,
    config: dict[str, Any],
    config_path: str,
    task_file_sha256: str,
    seed: int,
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    experiment_metadata: dict[str, Any] | None = None,
    experiment_identity: dict[str, Any] | None = None,
    experiment_fingerprint_value: str | None = None,
    custom_architecture_provenance: dict[str, Any] | None = None,
    local_port_provenance: dict[str, Any] | None = None,
    model_revision_provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "seed": seed,
        "task_file_sha256": task_file_sha256,
        "config_path": config_path,
        "config": config,
        "provider": provider,
        "model": model,
        "base_url": base_url,
    }
    if experiment_metadata is not None:
        manifest["experiment_metadata"] = experiment_metadata
        if model_revision_provenance is None:
            metadata_revision = experiment_metadata.get("model_revision")
            if isinstance(metadata_revision, Mapping):
                model_revision_provenance = copy.deepcopy(dict(metadata_revision))
    if experiment_identity is not None:
        manifest["experiment_identity"] = experiment_identity
    if experiment_fingerprint_value is not None:
        manifest["experiment_fingerprint"] = experiment_fingerprint_value
    if custom_architecture_provenance:
        manifest["custom_architecture_provenance"] = custom_architecture_provenance
    if local_port_provenance:
        manifest["local_port_provenance"] = local_port_provenance
    if model_revision_provenance is not None:
        manifest["model_revision_provenance"] = model_revision_provenance
    return manifest


def _write_manifest(
    run_dir: Path,
    *,
    run_id: str,
    config: dict[str, Any],
    config_path: str,
    task_file_sha256: str,
    seed: int,
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    experiment_metadata: dict[str, Any] | None = None,
    experiment_identity: dict[str, Any] | None = None,
    experiment_fingerprint_value: str | None = None,
    custom_architecture_provenance: dict[str, Any] | None = None,
    local_port_provenance: dict[str, Any] | None = None,
    model_revision_provenance: dict[str, Any] | None = None,
) -> None:
    create_manifest_atomic(
        run_dir,
        _manifest_payload(
            run_id=run_id,
            config=config,
            config_path=config_path,
            task_file_sha256=task_file_sha256,
            seed=seed,
            provider=provider,
            model=model,
            base_url=base_url,
            experiment_metadata=experiment_metadata,
            experiment_identity=experiment_identity,
            experiment_fingerprint_value=experiment_fingerprint_value,
            custom_architecture_provenance=custom_architecture_provenance,
            local_port_provenance=local_port_provenance,
            model_revision_provenance=model_revision_provenance,
        ),
    )


def _count_evidence(run_dir: Path) -> dict[str, int]:
    from aeh.services.reports import count_evidence

    return count_evidence(run_dir)


def _persist_run_revision_provenance(
    run_dir: Path,
    manifest: Mapping[str, Any],
    model: object,
    *,
    provider: str | None,
    model_id: str | None,
    had_prior_executions: bool,
    new_calls: bool,
) -> None:
    metadata = manifest.get("experiment_metadata")
    if not isinstance(metadata, Mapping):
        return
    observed = observed_revision_from_model(model)
    stored_raw = manifest.get("model_revision_provenance")
    if not isinstance(stored_raw, Mapping):
        stored_raw = metadata.get("model_revision")
    if stored_raw is None and observed is None:
        # Pre-provenance manifests stay valid and are left untouched when a
        # resuming invocation has no new revision observation.
        return
    try:
        stored_revision = (
            normalize_model_revision(stored_raw)
            if isinstance(stored_raw, Mapping)
            else None
        )
    except ConfigError:
        stored_revision = None
    updated_provenance = finalize_run_revision_provenance(
        stored_revision,
        observed,
        provider=provider,
        model=model_id,
        had_prior_executions=had_prior_executions,
        new_calls=new_calls,
    )
    current_metadata_revision = metadata.get("model_revision")
    current_top_level = manifest.get("model_revision_provenance")
    if (
        updated_provenance == current_metadata_revision
        and updated_provenance == current_top_level
    ):
        return
    updated_metadata = copy.deepcopy(dict(metadata))
    updated_metadata["model_revision"] = updated_provenance
    identity = manifest.get("experiment_identity")
    try:
        if isinstance(identity, Mapping):
            fingerprint = experiment_fingerprint(
                updated_metadata, identity=identity
            )
        else:
            fingerprint = experiment_fingerprint(updated_metadata)
    except ConfigError as exc:
        raise RunError(
            "could not compute updated fingerprint for model revision "
            f"provenance: {exc}"
        ) from exc
    updated_manifest = copy.deepcopy(dict(manifest))
    updated_manifest["experiment_metadata"] = updated_metadata
    updated_manifest["model_revision_provenance"] = updated_provenance
    updated_manifest["experiment_fingerprint"] = fingerprint
    update_manifest_atomic(run_dir, updated_manifest)


def _print_evidence_summary(run_dir: Path) -> None:
    counts = _count_evidence(run_dir)
    console.print(
        "Evidence: "
        f"pairs_built={counts['pairs_built']} "
        f"diverged={counts['diverged']} "
        f"no_divergence={counts['no_divergence']} "
        f"not_applied={counts['not_applied']} "
        f"unevaluable={counts['unevaluable']} "
        f"provisional={counts['provisional']} "
        f"recovered={counts['recovered']} "
        f"unrecovered={counts['unrecovered']} "
        f"censored={counts['censored']}"
    )



@app.command()
def plan(
    config: Path = typer.Argument(..., help="Path to YAML config"),  # noqa: B008
    provider: str | None = typer.Option(None, "--provider", "-P", help="Provider name"),
    model_id: str | None = typer.Option(None, "--model", "-m", help="Model id for --provider"),
    base_url: str | None = typer.Option(None, "--base-url", help="Override provider base URL"),
    port: str | None = typer.Option(None, "--port", help="Model port as pkg.module:Class (dev/legacy)"),
    only: str | None = typer.Option(None, "--only", "-a", help="Run only these architectures (comma-separated)"),
    mode: str | None = typer.Option(None, "--mode", help="Evaluation mode preset: quick | full_research"),
    all_tasks: bool = typer.Option(False, "--all-tasks", help="Select all available tasks"),
    task_category: list[str] | None = typer.Option(None, "--task-category", "--category", "-C", help="Select tasks by category (repeatable)"),  # noqa: B008
    task_id: list[str] | None = typer.Option(None, "--task-id", "-t", help="Select task id (repeatable)"),  # noqa: B008
    run_kind: list[str] | None = typer.Option(None, "--run-kind", "-k", help="Scenario run kind (repeatable)"),  # noqa: B008
    limit: int | None = typer.Option(None, "--limit", "-n", help="Limit number of tasks"),
    runs_override: int | None = typer.Option(None, "--runs", "-r", help="Override runs per task"),
    timeout: float | None = typer.Option(None, "--timeout", help="Provider request timeout in seconds"),
    retries: int | None = typer.Option(None, "--retries", help="Provider retry count"),
    retry_backoff: float | None = typer.Option(None, "--retry-backoff", "--retry-backoff-s", help="Provider retry backoff base seconds"),
    sleep: float = typer.Option(0.0, "--sleep", help="Seconds to sleep between model calls"),
    sec_per_call: float = typer.Option(3.0, "--sec-per-call", help="Assumed seconds/model call for estimate"),
    max_executions: int | None = typer.Option(None, "--max-executions", help="Stop cleanly after N new executions"),
    custom_arch: list[str] | None = typer.Option(None, "--custom-arch", help="Custom architecture manifest/dir (repeatable)"),  # noqa: B008
) -> None:
    """Preview an experiment plan (safe: no model calls, no writes)."""
    _run_command_impl(
        config=config, port=port, provider=provider, model_id=model_id, base_url=base_url,
        timeout=timeout, retries=retries, retry_backoff=retry_backoff, dry_run=True,
        custom_arch=custom_arch, only=only, mode=mode, all_tasks=all_tasks,
        task_category=task_category, task_id=task_id, run_kind=run_kind, limit=limit,
        runs_override=runs_override, sleep=sleep, max_executions=max_executions,
        run_id_opt=None, sec_per_call=sec_per_call,
    )


@app.command()
def resume(
    run_id: str = typer.Argument(..., help="Existing run/session id to resume"),
    config: Path = typer.Argument(..., help="Path to YAML config"),  # noqa: B008
    provider: str | None = typer.Option(None, "--provider", "-P", help="Provider name"),
    model_id: str | None = typer.Option(None, "--model", "-m", help="Model id for --provider"),
    base_url: str | None = typer.Option(None, "--base-url", help="Override provider base URL"),
    port: str | None = typer.Option(None, "--port", help="Model port as pkg.module:Class (dev/legacy)"),
    only: str | None = typer.Option(None, "--only", "-a", help="Run only these architectures (comma-separated)"),
    mode: str | None = typer.Option(None, "--mode", help="Evaluation mode preset: quick | full_research"),
    all_tasks: bool = typer.Option(False, "--all-tasks", help="Select all available tasks"),
    task_category: list[str] | None = typer.Option(None, "--task-category", "--category", "-C", help="Select tasks by category (repeatable)"),  # noqa: B008
    task_id: list[str] | None = typer.Option(None, "--task-id", "-t", help="Select task id (repeatable)"),  # noqa: B008
    run_kind: list[str] | None = typer.Option(None, "--run-kind", "-k", help="Scenario run kind (repeatable)"),  # noqa: B008
    limit: int | None = typer.Option(None, "--limit", "-n", help="Limit number of tasks"),
    runs_override: int | None = typer.Option(None, "--runs", "-r", help="Override runs per task"),
    timeout: float | None = typer.Option(None, "--timeout", help="Provider request timeout in seconds"),
    retries: int | None = typer.Option(None, "--retries", help="Provider retry count"),
    retry_backoff: float | None = typer.Option(None, "--retry-backoff", "--retry-backoff-s", help="Provider retry backoff base seconds"),
    sleep: float = typer.Option(0.0, "--sleep", help="Seconds to sleep between model calls"),
    max_executions: int | None = typer.Option(None, "--max-executions", help="Stop cleanly after N new executions"),
    custom_arch: list[str] | None = typer.Option(None, "--custom-arch", help="Custom architecture manifest/dir (repeatable)"),  # noqa: B008
) -> None:
    """Resume an existing run/session explicitly (uses existing safe resume checks)."""
    _run_command_impl(
        config=config, port=port, provider=provider, model_id=model_id, base_url=base_url,
        timeout=timeout, retries=retries, retry_backoff=retry_backoff, dry_run=False,
        custom_arch=custom_arch, only=only, mode=mode, all_tasks=all_tasks,
        task_category=task_category, task_id=task_id, run_kind=run_kind, limit=limit,
        runs_override=runs_override, sleep=sleep, max_executions=max_executions,
        run_id_opt=run_id, sec_per_call=3.0,
    )


def _run_command_impl(
    *,
    config: Path,
    port: str | None = None,
    provider: str | None = None,
    model_id: str | None = None,
    base_url: str | None = None,
    timeout: float | None = None,
    retries: int | None = None,
    retry_backoff: float | None = None,
    dry_run: bool = False,
    custom_arch: list[str] | None = None,
    only: str | None = None,
    mode: str | None = None,
    all_tasks: bool = False,
    task_category: list[str] | None = None,
    task_id: list[str] | None = None,
    run_kind: list[str] | None = None,
    limit: int | None = None,
    runs_override: int | None = None,
    sleep: float = 0.0,
    max_executions: int | None = None,
    run_id_opt: str | None = None,
    sec_per_call: float = 3.0,
) -> None:
    """Run an experiment plan (or dry-run it)."""
    custom_arch = list(custom_arch or [])
    try:
        cfg = load_config(config)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None
    try:
        provider_settings = resolve_provider_settings(
            cfg,
            cli_timeout=timeout,
            cli_retries=retries,
            cli_retry_backoff=retry_backoff,
        )
    except ConfigError as exc:
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None

    seed = int(cfg.get("seed", 42))
    provider = provider or cfg.get("provider")
    model_id = model_id or cfg.get("model")
    base_url = base_url or cfg.get("base_url")
    if str(provider or "").strip().lower() == "fake" and os.environ.get("AEH_ALLOW_SCRIPTED_PROVIDER") != "1":
        err_console.print("Scripted/fake provider is disabled. Configure a real model provider.")
        raise typer.Exit(code=1)
    # Load custom architectures from manifests (static discovery; NO host import of untrusted code).
    from aeh.sandbox.artifact import custom_architecture_provenance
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

    cli_architectures: list[str] | None = None
    if only is not None:
        cli_architectures = [part.strip() for part in only.split(",")]
    elif loaded_custom_names:
        cli_architectures = loaded_custom_names

    tasks_path = Path(str(cfg.get("tasks", "")))
    if not str(tasks_path):
        err_console.print("Config error: 'tasks' path is required")
        raise typer.Exit(code=1)

    try:
        tasks, task_hash = load_tasks(tasks_path, seed=seed)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Task loading error: {exc}")
        raise typer.Exit(code=1) from None

    try:
        selection = resolve_experiment_selection(
            cfg,
            tasks,
            cli_mode=mode,
            cli_runs=runs_override,
            cli_limit=limit,
            cli_architectures=cli_architectures,
            cli_all_tasks=True if all_tasks else None,
            cli_task_categories=list(task_category) if task_category else None,
            cli_task_ids=list(task_id) if task_id else None,
            cli_run_kinds=list(run_kind) if run_kind else None,
            custom_manifests=manifest_by_id,
            known_builtin_architectures=architecture_registry.names(),
        )
    except ConfigError as exc:
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None

    tasks = list(selection.tasks)
    runs_n = selection.repetitions
    architectures = list(selection.architectures)
    run_kinds = selection.run_kinds

    try:
        plan = build_plan(
            tasks, runs=runs_n, architectures=architectures, kinds=run_kinds
        )
        preview = build_preview(
            tasks, runs=runs_n, architectures=architectures, kinds=run_kinds
        )
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Plan error: {exc}")
        raise typer.Exit(code=1) from None

    resolved_port_identity = None
    if port:
        try:
            resolved_port_identity = resolve_local_port_identity(port)
        except ConfigError as exc:
            err_console.print(f"Local port identity error: {exc}")
            raise typer.Exit(code=1) from None

    if dry_run:
        max_calls_upper = preview.estimated_model_api_calls_upper_bound
        est_seconds = max_calls_upper * (float(sec_per_call) + float(sleep))
        est_minutes = est_seconds / 60.0
        table = Table(title="Dry run (no model calls, no writes)")
        table.add_column("Field")
        table.add_column("Value")
        table.add_row("config", str(config))
        table.add_row("tasks_file", str(tasks_path))
        table.add_row("task_file_sha256", task_hash)
        table.add_row("seed", str(seed))
        table.add_row("evaluation_mode", selection.mode_value)
        table.add_row("evaluation_mode_source", selection.mode_source.value)
        table.add_row("evaluation_mode_label", selection.mode_label)
        if selection.mode_advisory:
            table.add_row("evaluation_mode_advisory", selection.mode_advisory)
        table.add_row(
            "runs_per_task_source", selection.source_for("repetitions").value
        )
        table.add_row("runs_per_task", str(preview.repetitions))
        table.add_row(
            "task_limit_requested",
            "all" if selection.settings.requested_task_limit is None else str(selection.settings.requested_task_limit),
        )
        table.add_row(
            "task_limit_effective",
            "all" if selection.settings.effective_task_limit is None else str(selection.settings.effective_task_limit),
        )
        table.add_row(
            "task_limit_source", selection.source_for("task_limit").value
        )
        table.add_row(
            "task_selection_source", selection.task_selection.source.value
        )
        table.add_row(
            "task_coverage",
            f"{selection.task_coverage} ({len(tasks)}/{selection.task_selection.available_task_count})",
        )
        table.add_row("architectures", ", ".join(preview.selected_architectures))
        table.add_row(
            "architecture_selection_source",
            selection.architecture_selection.source.value,
        )
        table.add_row(
            "architecture_comparison_scope",
            f"{len(architectures)} selected ({', '.join(architectures)}); "
            "independent of task/scenario benchmark coverage",
        )
        table.add_row("tasks", str(preview.tasks_total))
        table.add_row("task_ids", ", ".join(preview.selected_task_ids))
        table.add_row(
            "scenario_selection_source",
            selection.scenario_selection.source.value,
        )
        table.add_row("kinds", ", ".join(preview.selected_run_kinds))
        table.add_row(
            "scenario_coverage",
            f"{selection.scenario_coverage} ({len(run_kinds)}/{len(ALL_RUN_KINDS)})",
        )
        table.add_row(
            "missing_run_kinds",
            ", ".join(
                kind.value for kind in selection.scenario_selection.missing_run_kinds
            )
            or "none",
        )
        table.add_row("benchmark_scope", selection.benchmark_scope)
        table.add_row(
            "complete_benchmark_coverage",
            "yes" if selection.is_complete_benchmark else "no",
        )
        table.add_row(
            "reduction_reasons",
            "; ".join(selection.reduction_reasons) or "none",
        )
        table.add_row("total_executions", str(preview.planned_task_executions))
        table.add_row(
            "total_executions_note",
            "Exact count from build_plan() (tasks x repetitions x kinds x architectures).",
        )
        for arch, count in preview.executions_by_architecture.items():
            table.add_row(f"executions.architecture.{arch}", str(count))
        for kind, count in preview.executions_by_run_kind.items():
            table.add_row(f"executions.kind.{kind}", str(count))
        for task_key, count in preview.executions_by_task.items():
            table.add_row(f"executions.task.{task_key}", str(count))
        table.add_row("model_calls_upper_bound", str(max_calls_upper))
        table.add_row(
            "model_calls_note",
            "Upper-bound estimate only; actual model/API calls are known only after execution.",
        )
        table.add_row("sec_per_call_assumed", str(sec_per_call))
        table.add_row("sleep_seconds", str(sleep))
        table.add_row("provider_timeout_s", str(provider_settings.timeout_s))
        table.add_row(
            "provider_timeout_source",
            provider_settings.source_for("timeout_s").value,
        )
        table.add_row("provider_retries", str(provider_settings.retries))
        table.add_row(
            "provider_retries_source",
            provider_settings.source_for("retries").value,
        )
        table.add_row(
            "provider_retry_backoff_s", str(provider_settings.retry_backoff_s)
        )
        table.add_row(
            "provider_retry_backoff_source",
            provider_settings.source_for("retry_backoff_s").value,
        )
        if resolved_port_identity is not None:
            table.add_row(
                "local_port_target", resolved_port_identity.canonical_target
            )
            table.add_row(
                "local_port_implementation_digest",
                resolved_port_identity.implementation_digest,
            )
            table.add_row(
                "local_port_source_files",
                ", ".join(resolved_port_identity.source_files),
            )
        table.add_row("estimated_time_seconds", f"{est_seconds:.1f}")
        table.add_row("estimated_time_minutes", f"{est_minutes:.1f}")
        if max_executions is not None:
            table.add_row("max_executions_cap", str(max_executions))
        if preview.warnings:
            for warning in preview.warnings:
                table.add_row(
                    f"warning.{warning.code}",
                    f"[{warning.status}] {warning.metric}: {warning.message}",
                )
        else:
            table.add_row("warnings", "none")
        console.print(table)
        return

    from aeh.core.ids import new_run_id
    from aeh.runner.executor import Executor

    results_root = Path(str(cfg.get("results_root", "results")))
    run_id = run_id_opt or new_run_id(seed)
    try:
        validate_run_id(run_id)
    except RunError as exc:
        err_console.print(f"Run error: {exc}")
        raise typer.Exit(code=1) from None
    run_dir = results_root / run_id
    max_tokens = int(cfg.get("max_tokens", 512))
    temperature = float(cfg.get("temperature", 0.0))
    manifest_provider = None if port else provider
    manifest_model = None if port else model_id
    manifest_base_url = None if port else base_url
    execution_settings = {
        "max_tokens": max_tokens,
        "temperature": temperature,
        "provider": manifest_provider,
        "model": manifest_model,
        "base_url": manifest_base_url,
    }
    experiment_metadata = build_experiment_metadata(
        selection,
        seed=seed,
        task_file_sha256=task_hash,
        preview=preview,
        planned_executions=len(plan),
        execution_settings=execution_settings,
        provider_settings=provider_settings,
        config_path=str(config),
    )
    selected_custom_manifests = {
        arch_id: manifest_by_id[arch_id]
        for arch_id in architectures
        if arch_id in manifest_by_id
    }
    try:
        experiment_identity = build_execution_identity(
            architectures,
            custom_manifests=selected_custom_manifests,
            local_port_identity=(
                resolved_port_identity.identity
                if resolved_port_identity is not None
                else None
            ),
        )
        fingerprint = experiment_fingerprint(
            experiment_metadata, identity=experiment_identity
        )
        custom_provenance = {
            arch_id: custom_architecture_provenance(manifest)
            for arch_id, manifest in selected_custom_manifests.items()
        }
        local_port_provenance = (
            resolved_port_identity.provenance
            if resolved_port_identity is not None
            else None
        )
    except ConfigError as exc:
        err_console.print(f"Execution identity error: {exc}")
        raise typer.Exit(code=1) from None

    if not port and not provider:
        err_console.print(
            "No model selected. Pass --provider fake|lumina_edge|openai|anthropic|gemini "
            "(with --model), set provider/model in the config, or pass a dev --port pkg.module:Class."
        )
        raise typer.Exit(code=1)
    if not port and not model_id and provider != "fake":
        err_console.print(f"--model is required with --provider {provider}")
        raise typer.Exit(code=1)

    run_lock = RunLock(results_root, run_id)
    try:
        run_lock.acquire()
    except RunLockedError as exc:
        err_console.print(f"Refusing to start run {run_id}: {exc}")
        raise typer.Exit(code=1) from None
    except RunError as exc:
        err_console.print(f"Run error: {exc}")
        raise typer.Exit(code=1) from None

    run_manifest: dict[str, Any] | None = None
    expected_revision: str | None = None
    had_prior_executions = False
    revision_guard: RevisionVerificationGuard | None = None
    base_model: Any | None = None
    try:
        try:
            directory_kind = inspect_run_directory(run_dir)
        except RunError as exc:
            err_console.print(f"Refusing to run {run_id}: {exc}")
            raise typer.Exit(code=1) from None
        if directory_kind is RunDirectoryKind.EXISTING:
            try:
                existing_manifest = _read_json_file(run_dir / "manifest.json")
            except Exception as exc:  # noqa: BLE001
                err_console.print(
                    f"Refusing to resume run {run_id}: manifest could not be read: {exc}"
                )
                raise typer.Exit(code=1) from None
            existing_metadata = existing_manifest.get("experiment_metadata")
            existing_revision_raw = existing_manifest.get("model_revision_provenance")
            if (
                not isinstance(existing_revision_raw, Mapping)
                and isinstance(existing_metadata, Mapping)
            ):
                existing_revision_raw = existing_metadata.get("model_revision")
            try:
                existing_revision = (
                    normalize_model_revision(existing_revision_raw)
                    if isinstance(existing_revision_raw, Mapping)
                    else metadata_model_revision(existing_metadata or {})
                )
            except ConfigError:
                existing_revision = metadata_model_revision(existing_metadata or {})
            if (
                existing_revision.get("status") == REVISION_STATUS_AVAILABLE
                and isinstance(existing_revision.get("revision"), str)
            ):
                expected_revision = existing_revision["revision"]
            comparison_metadata = experiment_metadata
            comparison_fingerprint = fingerprint
            if (
                expected_revision is not None
                and metadata_model_revision(experiment_metadata).get("status")
                != REVISION_STATUS_AVAILABLE
            ):
                comparison_metadata = copy.deepcopy(experiment_metadata)
                comparison_metadata["model_revision"] = existing_revision
                try:
                    comparison_fingerprint = experiment_fingerprint(
                        comparison_metadata, identity=experiment_identity
                    )
                except ConfigError as exc:
                    err_console.print(f"Execution identity error: {exc}")
                    raise typer.Exit(code=1) from None
            differences = compare_experiment_metadata(
                existing_manifest,
                comparison_metadata,
                requested_fingerprint=comparison_fingerprint,
                requested_identity=experiment_identity,
            )
            if differences:
                err_console.print(
                    f"Refusing to resume run {run_id}: incompatible experiment "
                    "configuration in existing manifest:"
                )
                for difference in differences:
                    err_console.print(f"  - {difference}")
                err_console.print(
                    "Use a different --run-id or remove the existing run directory."
                )
                raise typer.Exit(code=1)
            run_manifest = existing_manifest
            traces_dir = run_dir / "traces"
            had_prior_executions = bool(
                traces_dir.is_dir() and any(traces_dir.rglob("run*.json"))
            )
            console.print(
                f"Resuming run {run_id} (manifest matches resolved experiment selection)."
            )
        else:
            # Claim the new run directory atomically before model loading or
            # sandbox setup so future recovery sees a tracked run.
            manifest_payload = _manifest_payload(
                run_id=run_id,
                config=cfg,
                config_path=str(config),
                task_file_sha256=task_hash,
                seed=seed,
                provider=manifest_provider,
                model=manifest_model,
                base_url=manifest_base_url,
                experiment_metadata=experiment_metadata,
                experiment_identity=experiment_identity,
                experiment_fingerprint_value=fingerprint,
                custom_architecture_provenance=custom_provenance,
                local_port_provenance=local_port_provenance,
            )
            try:
                create_manifest_atomic(run_dir, manifest_payload)
            except RunError as exc:
                err_console.print(f"Refusing to start run {run_id}: {exc}")
                raise typer.Exit(code=1) from None
            run_manifest = manifest_payload
        try:
            if port:
                assert resolved_port_identity is not None
                verify_local_port_identity(port, resolved_port_identity.identity)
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
                    provider,
                    model_id or "fake-model",
                    base_url=base_url,
                    timeout_s=provider_settings.timeout_s,
                    retries=provider_settings.retries,
                    retry_backoff_s=provider_settings.retry_backoff_s,
                    **extra,
                )
            base_model = model
            if expected_revision is not None:
                revision_guard = RevisionVerificationGuard(
                    base_model, expected_revision
                )
                model = revision_guard
        except typer.Exit:
            raise
        except ConfigError as exc:
            err_console.print(f"Local port identity error: {exc}")
            raise typer.Exit(code=1) from None
        except Exception as exc:  # noqa: BLE001
            err_console.print(f"Model error: {exc}")
            raise typer.Exit(code=1) from None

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
        executor = Executor(
            model,
            trace_store=store,
            base_seed=seed,
            max_tokens=max_tokens,
            temperature=temperature,
            sleep_s=float(sleep),
        )

        console.print(f"Run id: {run_id}")
        if not selection.is_legacy:
            console.print(
                f"Evaluation mode: {selection.mode_value} ({selection.mode_label}) "
                f"[source: {selection.mode_source.value}]"
            )
            if selection.mode_advisory:
                console.print(selection.mode_advisory)
        console.print(
            f"Tasks: {len(tasks)}  Runs/task: {runs_n}  Architectures: {', '.join(architectures)}"
        )
        console.print(
            "Run kinds: " + ", ".join(kind.value for kind in run_kinds)
        )
        # Keep the existing summary table layout stable while exposing the
        # resolved metadata on stdout for human-readable run output.
        if selection.reduction_reasons:
            console.print(
                "Selection scope: "
                + selection.benchmark_scope
                + " ("
                + "; ".join(selection.reduction_reasons)
                + ")"
            )
        console.print(
            "Benchmark scope: "
            + selection.benchmark_scope
            + " (benchmark coverage: "
            + ("complete" if selection.is_complete_benchmark else "reduced")
            + ")"
        )
        console.print(
            f"Selected tasks: {', '.join(preview.selected_task_ids)}  "
            f"Selected scenarios: {', '.join(kind.value for kind in run_kinds)}"
        )
        if preview.warnings:
            console.print(
                "Experiment warnings: "
                + ", ".join(warning.code for warning in preview.warnings)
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

        if revision_guard is not None and revision_guard.violations:
            err_console.print(
                f"Run {run_id} failed: model revision changed during resumed "
                f"execution: {REDACTOR.mask(revision_guard.violations[0])}"
            )
            raise typer.Exit(code=1)
        try:
            if run_manifest is not None and base_model is not None:
                _persist_run_revision_provenance(
                    run_dir,
                    run_manifest,
                    base_model,
                    provider=manifest_provider,
                    model_id=manifest_model,
                    had_prior_executions=had_prior_executions,
                    new_calls=(
                        revision_guard.calls > 0
                        if revision_guard is not None
                        else True
                    ),
                )
        except RunError as exc:
            err_console.print(f"Manifest error: {exc}")
            raise typer.Exit(code=1) from None

        if summary is None:
            # Interrupted before run_plan returned; report what we can.
            raise typer.Exit(code=130 if interrupted else 1)

        # Summary table (overall)
        table = Table(title=f"Run summary ({run_id})")
        table.add_column("Metric")
        table.add_column("Value")
        table.add_row("run_id", run_id)
        table.add_row("architectures", ", ".join(architectures))
        table.add_row("status", str(summary.status or "unknown"))
        table.add_row("planned", str(summary.planned_count))
        table.add_row("completed", str(summary.completed_count))
        table.add_row("remaining", str(summary.remaining_count))
        table.add_row("skipped (resume)", str(summary.skipped_count))
        table.add_row("failed", str(summary.failure_count))
        table.add_row("stop_reason", str(summary.stop_reason or "none"))
        table.add_row("stopped_early", str(summary.stopped_early))
        if summary.run_state is not None:
            table.add_row("invocation_count", str(summary.run_state.get("invocation_count", 0)))
            table.add_row("max_executions", str(summary.run_state.get("max_executions")))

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
    finally:
        run_lock.release()



@app.command("run")
def run(
    config_arg: Path | None = typer.Argument(None, help="Path to YAML config (positional)"),  # noqa: B008
    config: Path | None = typer.Option(None, "--config", "-c", help="Path to YAML config"),  # noqa: B008
    port: str | None = typer.Option(None, "--port", help="Model port as pkg.module:Class (dev/legacy escape hatch)"),
    provider: str | None = typer.Option(None, "--provider", "-P", help="Provider name: fake, lumina_edge, openai, anthropic, gemini"),
    model_id: str | None = typer.Option(None, "--model", "-m", help="Model id for --provider"),
    base_url: str | None = typer.Option(None, "--base-url", help="Override provider base URL"),
    timeout: float | None = typer.Option(None, "--timeout", help="Provider request timeout in seconds (default 60)"),
    retries: int | None = typer.Option(None, "--retries", help="Provider retry count (default 2)"),
    retry_backoff: float | None = typer.Option(None, "--retry-backoff", "--retry-backoff-s", help="Provider retry backoff base in seconds (default 2)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Build and print plan only"),
    custom_arch: list[str] | None = typer.Option(None, "--custom-arch", help="Load/register custom architecture as pkg.module:Class (repeatable)"),  # noqa: B008
    only: str | None = typer.Option(None, "--only", "-a", help="Run only these architectures (comma-separated names)"),
    mode: str | None = typer.Option(None, "--mode", help="Evaluation mode preset: quick | full_research"),
    all_tasks: bool = typer.Option(False, "--all-tasks", help="Select all available tasks"),
    task_category: list[str] | None = typer.Option(None, "--task-category", "--category", "-C", help="Select tasks by category (repeatable)"),  # noqa: B008
    task_id: list[str] | None = typer.Option(None, "--task-id", "-t", help="Select an individual task id (repeatable)"),  # noqa: B008
    run_kind: list[str] | None = typer.Option(None, "--run-kind", "-k", help="Select scenario run kind: CLEAN|FAULT|COUNTERFACTUAL|INJECTION|PROBE (repeatable)"),  # noqa: B008
    limit: int | None = typer.Option(None, "--limit", "-n", help="Limit number of tasks"),
    runs_override: int | None = typer.Option(None, "--runs", "-r", help="Override runs per task"),
    sleep: float = typer.Option(0.0, "--sleep", help="Seconds to sleep between model calls"),
    max_executions: int | None = typer.Option(None, "--max-executions", help="Stop cleanly after N new executions"),
    run_id_opt: str | None = typer.Option(None, "--run-id", "--session", help="Resume into an existing run id"),
    sec_per_call: float = typer.Option(3.0, "--sec-per-call", help="Assumed seconds/model call for dry-run estimate"),
) -> None:
    """Run an experiment plan (or dry-run it)."""
    config_resolved = config or config_arg
    if config_resolved is None:
        err_console.print("Missing config. Use: evan run <config.yaml> (or --config <config.yaml>)")
        raise typer.Exit(code=1)
    _run_command_impl(
        config=config_resolved, port=port, provider=provider, model_id=model_id, base_url=base_url,
        timeout=timeout, retries=retries, retry_backoff=retry_backoff, dry_run=dry_run,
        custom_arch=custom_arch, only=only, mode=mode, all_tasks=all_tasks,
        task_category=task_category, task_id=task_id, run_kind=run_kind, limit=limit,
        runs_override=runs_override, sleep=sleep, max_executions=max_executions,
        run_id_opt=run_id_opt, sec_per_call=sec_per_call,
    )

def _read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _ensure_evidence_records(run_dir: Path) -> None:
    """Reconcile generated attribution/recovery evidence with traces on disk.

    Best-effort for report/export/UI paths: stale provisional missing-pair
    records are removed when counterparts appear, unrelated files are preserved.
    """
    from aeh.services.reports import ensure_evidence_records

    ensure_evidence_records(run_dir)


@app.command()
def report(
    run_id: str = typer.Argument(..., help="Run id under results_root"),
    results_root: Path = typer.Option(Path("results"), "--results-root", "--root"),  # noqa: B008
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
        experiment_metadata_rows,
        format_value,
        run_state_rows,
    )
    from aeh.services.reports import ReportService

    run_dir = Path(results_root) / run_id
    if not run_dir.is_dir():
        err_console.print(f"Run directory not found: {run_dir}")
        raise typer.Exit(code=1)

    service = ReportService(results_root)
    try:
        generated = service.generate_report(run_id, tier=tier, tasks_path=tasks_path)
    except RunError as exc:
        err_console.print(str(exc) if "No traces found" in str(exc) else f"Report error: {exc}")
        if "No traces found" in str(exc):
            err_console.print(f"No traces found under {run_dir / 'traces'}")
        raise typer.Exit(code=1) from None
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Report error: {exc}")
        raise typer.Exit(code=1) from None

    try:
        results = build_report(run_dir, selection=tier, tasks_path=tasks_path)
    except Exception as exc:  # noqa: BLE001
        err_console.print(f"Report error: {exc}")
        raise typer.Exit(code=1) from None
    if not results:
        err_console.print(f"No traces found under {run_dir / 'traces'}")
        raise typer.Exit(code=1)

    archs = sorted(results)
    if as_json:
        payload = {arch: [asdict(result) for result in results[arch]] for arch in archs}
        console.print_json(json.dumps(payload, default=str))
        return

    run_state = (generated.get("run_state") or {})
    state_table = Table(title="Run state")
    state_table.add_column("Field")
    state_table.add_column("Value")
    for field_name, value in run_state_rows(run_state):
        state_table.add_row(field_name, value)
    console.print(state_table)
    console.print(
        "Experiment status: "
        f"{run_state.get('status', 'unknown')} "
        f"(completed={run_state.get('completed')}, "
        f"planned={run_state.get('planned')}, "
        f"remaining={run_state.get('remaining')})"
    )

    manifest = generated.get("manifest") or {}
    metadata = generated.get("experiment_metadata") or {}
    metadata_table = Table(title="Experiment metadata")
    metadata_table.add_column("Field")
    metadata_table.add_column("Value")
    for field, value in experiment_metadata_rows(
        metadata,
        fingerprint=generated.get("experiment_fingerprint"),
        manifest=manifest,
    ):
        metadata_table.add_row(field, value)
    console.print(metadata_table)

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

    console.print(f"FPD diagnostic: {generated.get('fpd_status_counts', {})}")
    console.print(f"Wrote {generated.get('csv_path')} and {generated.get('json_path')}")


@app.command()
def export(
    run_dir: Path = typer.Argument(..., help="Run directory (results/<run_id>) or run id"),  # noqa: B008
    config: Path | None = typer.Option(None, "--config", "-c", help="Optional config YAML"),  # noqa: B008
    results_root: Path = typer.Option(Path("results"), "--results-root", "--root", help="Results root (used when run id is given)"),  # noqa: B008
    out: Path | None = typer.Option(None, "--out", "-o", help="Output bundle path (defaults to <run_dir>/evidence_bundle.json)"),  # noqa: B008
) -> None:
    """Export a neutral evidence bundle for the metrics bridge."""
    from aeh.services.reports import build_evidence_bundle

    resolved_run_dir = run_dir
    if not resolved_run_dir.is_dir():
        candidate = results_root / str(run_dir)
        if candidate.is_dir():
            resolved_run_dir = candidate

    try:
        bundle = build_evidence_bundle(resolved_run_dir, config_path=config)
    except ConfigError as exc:
        err_console.print(f"Config error: {exc}")
        raise typer.Exit(code=1) from None
    except RunError as exc:
        err_console.print(str(exc))
        raise typer.Exit(code=1) from None
    except Exception as exc:  # noqa: BLE001
        err_console.print(str(exc))
        raise typer.Exit(code=1) from None

    out_path = out or (resolved_run_dir / "evidence_bundle.json")
    out_path.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    console.print(f"Wrote {out_path}")
    console.print(
        "Bundle: "
        f"executions={len(bundle.get('executions', []))} "
        f"findings={len(bundle.get('detector_findings', []))} "
        f"attribution={len(bundle.get('attribution_records', []))} "
        f"recovery={len(bundle.get('recovery_records', []))}"
    )

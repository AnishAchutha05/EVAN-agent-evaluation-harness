"""Run execution service with in-process job tracking.

This service orchestrates EVAN runs using existing runner, sandbox, provider,
config, and persistence components. It does not depend on FastAPI, Typer, or
Textual.
"""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import json
import queue
import sys
import threading
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeh.architectures.registry import registry as architecture_registry
from aeh.config.loader import load_config
from aeh.config.local_port import resolve_local_port_identity, verify_local_port_identity
from aeh.config.metadata import compare_experiment_metadata, experiment_fingerprint
from aeh.core.errors import ConfigError, RunError
from aeh.core.ids import new_run_id
from aeh.core.models import RunKind
from aeh.core.redaction import REDACTOR
from aeh.providers.revision import (
    REVISION_STATUS_AVAILABLE,
    RevisionVerificationGuard,
    finalize_run_revision_provenance,
    metadata_model_revision,
    normalize_model_revision,
    observed_revision_from_model,
)
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import build_plan
from aeh.runner.run_store import (
    RunDirectoryKind,
    RunLock,
    create_manifest_atomic,
    inspect_run_directory,
    update_manifest_atomic,
    validate_run_id,
)
from aeh.sandbox.manager import SandboxManager
from aeh.sandbox.manifest import load_manifest as load_architecture_manifest
from aeh.services.experiments import ExperimentService
from aeh.services.providers import ProviderService
from aeh.services.types import jsonable
from aeh.trace.store import TraceStore


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _event_payload(event: object) -> dict[str, Any]:
    if hasattr(event, "__dataclass_fields__"):
        payload = asdict(event)
    elif isinstance(event, dict):
        payload = dict(event)
    else:
        payload = {"repr": str(event)}
    payload.setdefault("event_type", type(event).__name__)
    return jsonable(payload)


def _manifest_payload(
    *,
    run_id: str,
    config: dict[str, Any],
    config_path: str,
    task_file_sha256: str,
    seed: int,
    provider: str | None,
    model: str | None,
    base_url: str | None,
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
            fingerprint = experiment_fingerprint(updated_metadata, identity=identity)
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


def _load_port(target: str) -> Any:
    if ":" not in target:
        raise ConfigError(
            "port must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax",
            target=target,
        )
    module_name, class_name = target.rsplit(":", maxsplit=1)
    if not module_name or not class_name:
        raise ConfigError(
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
        spec = importlib.util.spec_from_file_location(mod_path.stem, mod_path)
        if spec is None or spec.loader is None:
            raise ConfigError(f"could not load port from file: {mod_path}", target=target)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_path.stem] = module
        spec.loader.exec_module(module)
    else:
        module = __import__(module_name, fromlist=[class_name])
    cls = getattr(module, class_name)
    return cls()


@dataclass
class RunJob:
    job_id: str
    run_id: str
    status: str = "queued"
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    planned: int = 0
    completed: int = 0
    skipped: int = 0
    failed: int = 0
    remaining: int = 0
    stop_reason: str | None = None
    errors: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None
    cancel_requested: bool = False
    on_progress: Any = None
    on_event: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "run_id": self.run_id,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "planned": self.planned,
            "completed": self.completed,
            "skipped": self.skipped,
            "failed": self.failed,
            "remaining": self.remaining,
            "stop_reason": self.stop_reason,
            "errors": list(self.errors),
            "event_count": len(self.events),
            "result": jsonable(self.result),
            "error": self.error,
            "cancel_requested": self.cancel_requested,
        }


class RunJobSubscription:
    """Simple in-process subscription for run job events."""

    def __init__(self, registry: RunExecutionService, job_id: str) -> None:
        self.registry = registry
        self.job_id = job_id
        self.queue: queue.Queue[dict[str, Any]] = queue.Queue()

    def poll(self, timeout: float | None = None) -> dict[str, Any] | None:
        try:
            return self.queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.registry._detach_subscription(self)


class RunExecutionService:
    """Start and track experiment runs using existing EVAN execution components."""

    def __init__(
        self,
        *,
        results_root: str | Path = "results",
        experiment_service: ExperimentService | None = None,
        provider_service: ProviderService | None = None,
    ) -> None:
        self.results_root = Path(results_root)
        self.experiment_service = experiment_service or ExperimentService()
        self.provider_service = provider_service or ProviderService()
        self._jobs: dict[str, RunJob] = {}
        self._subscriptions: dict[str, list[RunJobSubscription]] = {}
        self._lock = threading.Lock()

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [job.to_dict() for job in self._jobs.values()]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job is not None else None

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise RunError(f"unknown job: {job_id}", job_id=job_id)
            job.cancel_requested = True
            if job.status == "running":
                job.status = "cancel_requested"
            job.updated_at = _now()
            self._publish_locked(job, {"type": "job.cancel_requested", "job_id": job_id, "run_id": job.run_id})
            return job.to_dict()

    def subscribe(self, job_id: str, *, after: int = 0) -> RunJobSubscription:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise RunError(f"unknown job: {job_id}", job_id=job_id)
            sub = RunJobSubscription(self, job_id)
            self._subscriptions.setdefault(job_id, []).append(sub)
            for event in job.events[max(0, after):]:
                sub.queue.put(event)
            return sub

    def _detach_subscription(self, subscription: RunJobSubscription) -> None:
        with self._lock:
            items = self._subscriptions.get(subscription.job_id, [])
            self._subscriptions[subscription.job_id] = [
                item for item in items if item is not subscription
            ]

    def _publish_locked(self, job: RunJob, event: dict[str, Any]) -> None:
        payload = {"ts": _now(), "job_id": job.job_id, "run_id": job.run_id, **jsonable(event)}
        job.events.append(payload)
        for sub in list(self._subscriptions.get(job.job_id, [])):
            sub.queue.put(payload)

    def _update_job_locked(self, job: RunJob, **fields: Any) -> RunJob:
        for key, value in fields.items():
            setattr(job, key, value)
        job.updated_at = _now()
        return job

    def start_run(self, *, background: bool = True, job_id: str | None = None, **kwargs: Any) -> dict[str, Any]:
        actual_job_id = str(job_id or uuid.uuid4())
        run_id = str(kwargs.get("run_id") or "<pending>")
        on_progress = kwargs.pop("on_progress", None)
        on_event = kwargs.pop("on_event", None)
        job = RunJob(job_id=actual_job_id, run_id=run_id, on_progress=on_progress, on_event=on_event)
        with self._lock:
            self._jobs[actual_job_id] = job
            self._publish_locked(job, {"type": "job.queued"})

        if not background:
            return self._run_job(job, **kwargs)

        thread = threading.Thread(
            target=self._run_job_thread,
            args=(job,),
            kwargs=kwargs,
            name=f"aeh-run-{actual_job_id[:8]}",
            daemon=True,
        )
        thread.start()
        return job.to_dict()

    def run_sync(self, **kwargs: Any) -> dict[str, Any]:
        return self.start_run(background=False, **kwargs)

    def _run_job_thread(self, job: RunJob, **kwargs: Any) -> None:
        try:
            self._run_job(job, **kwargs)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                if job.status not in {"completed", "failed", "cancelled", "interrupted"}:
                    self._update_job_locked(job, status="failed", error=REDACTOR.mask(str(exc)))
                    self._publish_locked(job, {"type": "job.failed", "error": job.error})

    def _run_job(self, job: RunJob, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            self._update_job_locked(job, status="running")
            self._publish_locked(job, {"type": "job.started"})

        try:
            result = self._execute(job, **kwargs)
        except KeyboardInterrupt:
            with self._lock:
                self._update_job_locked(job, status="interrupted", error="interrupted")
                self._publish_locked(job, {"type": "job.interrupted"})
            raise
        except Exception as exc:
            msg = str(exc)
            with self._lock:
                self._update_job_locked(job, status="failed", error=REDACTOR.mask(msg) or msg)
                self._publish_locked(job, {"type": "job.failed", "error": job.error})
            raise

        with self._lock:
            self._update_job_locked(
                job,
                status=str(result.get("status") or "completed"),
                planned=int(result.get("planned") or 0),
                completed=int(result.get("completed") or 0),
                skipped=int(result.get("skipped") or 0),
                failed=int(result.get("failed") or 0),
                remaining=int(result.get("remaining") or 0),
                stop_reason=result.get("stop_reason"),
                errors=list(result.get("errors") or []),
                result=jsonable(result),
            )
            self._publish_locked(job, {"type": "job.finished", "status": job.status, "run_id": job.run_id})
            return job.to_dict()

    def _execute(self, job: RunJob, **kwargs: Any) -> dict[str, Any]:
        config_path = Path(kwargs["config_path"])
        results_root = Path(kwargs.get("results_root") or self.results_root)
        run_id_opt = kwargs.get("run_id")
        provider = kwargs.get("provider")
        model_id = kwargs.get("model")
        base_url = kwargs.get("base_url")
        port = kwargs.get("port")
        max_executions = kwargs.get("max_executions")
        sleep_s = float(kwargs.get("sleep_s", 0.0) or 0.0)

        resolved = self.experiment_service.resolve(
            config_path=config_path,
            cli_mode=kwargs.get("mode"),
            cli_runs=kwargs.get("runs"),
            cli_limit=kwargs.get("limit"),
            cli_architectures=kwargs.get("architectures"),
            cli_all_tasks=kwargs.get("all_tasks"),
            cli_task_categories=kwargs.get("task_categories"),
            cli_task_ids=kwargs.get("task_ids"),
            cli_run_kinds=kwargs.get("run_kinds"),
            provider=provider,
            model=model_id,
            base_url=base_url,
            timeout_s=kwargs.get("timeout_s"),
            retries=kwargs.get("retries"),
            retry_backoff_s=kwargs.get("retry_backoff_s"),
            port=port,
            custom_arch_manifest_paths=kwargs.get("custom_arch_manifest_paths"),
            max_executions=max_executions,
        )

        cfg = load_config(config_path)
        tasks, _ = self.experiment_service.load_tasks(cfg["tasks"], seed=resolved["seed"])
        selected_ids = set(resolved["selection"]["selected_task_ids"])
        tasks = [task for task in tasks if task.id in selected_ids]
        task_hash = resolved["task_file_sha256"]
        selection_meta = resolved["selection"]
        kinds = [k if isinstance(k, RunKind) else RunKind(str(k)) for k in selection_meta["selected_run_kinds"]]
        plan = build_plan(
            tasks,
            runs=int(selection_meta["repetitions"]),
            architectures=list(selection_meta["selected_architectures"]),
            kinds=kinds,
        )

        run_id = run_id_opt or new_run_id(resolved["seed"])
        validate_run_id(run_id)
        with self._lock:
            self._update_job_locked(job, run_id=run_id, planned=len(plan), remaining=len(plan))
            self._publish_locked(job, {"type": "run.resolved", "run_id": run_id, "planned": len(plan)})

        run_dir = results_root / run_id
        run_lock = RunLock(results_root, run_id)
        run_lock.acquire()
        sandbox_manager: SandboxManager | None = None
        revision_guard: RevisionVerificationGuard | None = None
        base_model: Any = None
        run_manifest: dict[str, Any] | None = None
        expected_revision: str | None = None
        had_prior_executions = False
        try:
            directory_kind = inspect_run_directory(run_dir)
            if directory_kind is RunDirectoryKind.EXISTING:
                existing_manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
                existing_metadata = existing_manifest.get("experiment_metadata")
                existing_revision_raw = existing_manifest.get("model_revision_provenance")
                if not isinstance(existing_revision_raw, dict) and isinstance(existing_metadata, dict):
                    existing_revision_raw = existing_metadata.get("model_revision")
                try:
                    existing_revision = (
                        normalize_model_revision(existing_revision_raw)
                        if isinstance(existing_revision_raw, dict)
                        else metadata_model_revision(existing_metadata or {})
                    )
                except ConfigError:
                    existing_revision = metadata_model_revision(existing_metadata or {})
                if (
                    existing_revision.get("status") == REVISION_STATUS_AVAILABLE
                    and isinstance(existing_revision.get("revision"), str)
                ):
                    expected_revision = existing_revision["revision"]

                comparison_metadata = copy.deepcopy(resolved["experiment_metadata"])
                comparison_fingerprint = resolved["experiment_fingerprint"]
                if (
                    expected_revision is not None
                    and metadata_model_revision(comparison_metadata).get("status")
                    != REVISION_STATUS_AVAILABLE
                ):
                    comparison_metadata["model_revision"] = existing_revision
                    comparison_fingerprint = experiment_fingerprint(
                        comparison_metadata, identity=resolved["experiment_identity"]
                    )
                differences = compare_experiment_metadata(
                    existing_manifest,
                    comparison_metadata,
                    requested_fingerprint=comparison_fingerprint,
                    requested_identity=resolved["experiment_identity"],
                )
                if differences:
                    raise RunError(
                        "incompatible experiment configuration in existing manifest: "
                        + "; ".join(differences),
                        run_id=run_id,
                    )
                run_manifest = existing_manifest
                traces_dir = run_dir / "traces"
                had_prior_executions = bool(traces_dir.is_dir() and any(traces_dir.rglob("run*.json")))
                with self._lock:
                    self._publish_locked(job, {"type": "run.resumed", "run_id": run_id})
            else:
                manifest_payload = _manifest_payload(
                    run_id=run_id,
                    config=cfg,
                    config_path=str(config_path),
                    task_file_sha256=task_hash,
                    seed=resolved["seed"],
                    provider=None if port else provider,
                    model=None if port else model_id,
                    base_url=None if port else base_url,
                    experiment_metadata=resolved["experiment_metadata"],
                    experiment_identity=resolved["experiment_identity"],
                    experiment_fingerprint_value=resolved["experiment_fingerprint"],
                    custom_architecture_provenance=resolved.get("custom_architecture_provenance"),
                    local_port_provenance=resolved.get("local_port_provenance"),
                )
                create_manifest_atomic(run_dir, manifest_payload)
                run_manifest = manifest_payload
                with self._lock:
                    self._publish_locked(job, {"type": "run.manifest_created", "run_id": run_id})

            if port:
                resolved_port_identity = resolve_local_port_identity(port)
                verify_local_port_identity(port, resolved_port_identity.identity)
                model = _load_port(port)
            else:
                extra: dict[str, Any] = {}
                provider_name = (provider or cfg.get("provider") or "fake").lower()
                if provider_name == "fake":
                    from aeh.runner.scripted_fake import scripted_responses_for_tasks

                    extra["responses"] = scripted_responses_for_tasks(tasks)
                model = self.provider_service.build_provider(
                    provider_name,
                    model_id or cfg.get("model") or "fake-model",
                    api_key=kwargs.get("api_key"),
                    base_url=base_url or cfg.get("base_url"),
                    timeout_s=float(resolved["provider_settings"]["timeout_s"]),
                    retries=int(resolved["provider_settings"]["retries"]),
                    retry_backoff_s=float(resolved["provider_settings"]["retry_backoff_s"]),
                    **extra,
                )
            base_model = model
            if expected_revision is not None:
                revision_guard = RevisionVerificationGuard(base_model, expected_revision)
                model = revision_guard

            sandbox_manager = SandboxManager(root=str(results_root / "_sandboxes" / run_id))
            manifest_by_id = {
                m.architecture_id: m
                for m in self._load_custom_manifests(kwargs.get("custom_arch_manifest_paths"))
            }
            sandbox_manager.validate_selection(
                list(selection_meta["selected_architectures"]),
                known_builtins=set(architecture_registry.names()),
                known_custom=set(manifest_by_id.keys()),
            )
            for arch_id in selection_meta["selected_architectures"]:
                if arch_id in manifest_by_id:
                    sandbox_manager.create_custom_sandbox(manifest_by_id[arch_id])
                else:
                    sandbox_manager.create_builtin_sandbox(arch_id)

            executor = Executor(
                model,
                trace_store=TraceStore(results_root),
                base_seed=resolved["seed"],
                max_tokens=int(cfg.get("max_tokens", 512)),
                temperature=float(cfg.get("temperature", 0.0)),
                sleep_s=sleep_s,
            )

            def _progress(index: int, total: int, spec: Any, trace: Any) -> None:
                with self._lock:
                    job.completed = index
                    job.remaining = max(0, total - index)
                    self._publish_locked(
                        job,
                        {
                            "type": "run.progress",
                            "index": index,
                            "total": total,
                            "task_id": getattr(spec.task, "id", None),
                            "architecture": getattr(spec, "architecture", None),
                            "run_idx": getattr(spec, "run_idx", None),
                            "run_kind": str(getattr(spec, "run_kind", "")),
                            "trace_execution_id": getattr(trace, "execution_id", None) if trace else None,
                        },
                    )
                cb = job.on_progress
                if cb is not None:
                    cb(index, total, spec, trace)

            def _event(event: object) -> None:
                with self._lock:
                    self._publish_locked(job, {"type": "run.event", "event": _event_payload(event)})
                cb = job.on_event
                if cb is not None:
                    cb(event)

            summary = run_plan(
                plan,
                executor,
                run_id=run_id,
                progress_callback=_progress,
                max_new_executions=max_executions,
                on_event=_event,
                agent_factory=sandbox_manager.get_agent,
                should_stop=lambda: job.cancel_requested,
            )

            if revision_guard is not None and revision_guard.violations:
                raise RunError(
                    "model revision changed during resumed execution: "
                    + REDACTOR.mask(revision_guard.violations[0]),
                    run_id=run_id,
                )

            if run_manifest is not None and base_model is not None:
                _persist_run_revision_provenance(
                    run_dir,
                    run_manifest,
                    base_model,
                    provider=None if port else (provider or cfg.get("provider")),
                    model_id=None if port else (model_id or cfg.get("model")),
                    had_prior_executions=had_prior_executions,
                    new_calls=(revision_guard.calls > 0 if revision_guard is not None else True),
                )

            status = str(summary.status or "unknown")
            stop_reason = summary.stop_reason
            if job.cancel_requested and summary.remaining_count > 0:
                status = "cancelled"
                stop_reason = "cancelled"
            return {
                "run_id": run_id,
                "status": status,
                "planned": summary.planned_count,
                "completed": summary.completed_count,
                "skipped": summary.skipped_count,
                "failed": summary.failure_count,
                "remaining": summary.remaining_count,
                "stop_reason": stop_reason,
                "errors": list(summary.errors),
                "run_dir": str(run_dir),
                "resolved": jsonable(
                    {
                        "selection": resolved["selection"],
                        "experiment_fingerprint": resolved["experiment_fingerprint"],
                    }
                ),
            }
        finally:
            if sandbox_manager is not None:
                with contextlib.suppress(Exception):
                    sandbox_manager.terminate_all()
            run_lock.release()

    def _load_custom_manifests(
        self, manifest_paths: list[str | Path] | tuple[str | Path, ...] | None
    ) -> list[Any]:
        manifests = []
        for raw in manifest_paths or []:
            manifests.append(load_architecture_manifest(Path(raw)))
        return manifests

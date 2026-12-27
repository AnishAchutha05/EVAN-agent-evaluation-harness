"""Experiment configuration, selection, preview, and resume-preflight services."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aeh.architectures.registry import registry as architecture_registry
from aeh.config.identity import build_execution_identity
from aeh.config.loader import load_config
from aeh.config.local_port import resolve_local_port_identity
from aeh.config.metadata import (
    build_experiment_metadata,
    compare_experiment_metadata,
    experiment_fingerprint,
    metadata_from_manifest,
)
from aeh.config.selection import resolve_experiment_selection
from aeh.core.errors import ConfigError, RunError
from aeh.providers.settings import resolve_provider_settings
from aeh.runner.plan import build_plan
from aeh.runner.preview import build_preview
from aeh.runner.run_store import RunDirectoryKind, inspect_run_directory, validate_run_id
from aeh.sandbox.manifest import load_manifest as load_architecture_manifest
from aeh.services.types import jsonable
from aeh.tasks.loader import load_tasks


class ExperimentService:
    """Resolve and preflight experiments without executing them."""

    def load_config(self, config_path: str | Path) -> dict[str, Any]:
        return load_config(config_path)

    def load_tasks(self, tasks_path: str | Path, *, seed: int = 0) -> tuple[list[Any], str]:
        return load_tasks(tasks_path, seed=seed)

    def _resolve_custom_manifests(
        self,
        *,
        manifest_paths: list[str | Path] | tuple[str | Path, ...] | None,
        architecture_ids: list[str] | tuple[str, ...] | None,
    ) -> dict[str, Any]:
        manifests: dict[str, Any] = {}
        for raw in manifest_paths or []:
            manifest = load_architecture_manifest(Path(raw))
            manifests[manifest.architecture_id] = manifest
        requested = {str(item) for item in (architecture_ids or [])}
        unresolved = [name for name in requested if name not in architecture_registry.names() and name not in manifests]
        if unresolved:
            raise ConfigError(
                "unknown architecture selection(s) without --arch-manifest: "
                + ", ".join(sorted(unresolved)),
                architectures=sorted(unresolved),
            )
        return manifests

    def resolve(
        self,
        *,
        config_path: str | Path,
        cli_mode: str | None = None,
        cli_runs: int | None = None,
        cli_limit: int | None = None,
        cli_architectures: list[str] | tuple[str, ...] | None = None,
        cli_all_tasks: bool | None = None,
        cli_task_categories: list[str] | tuple[str, ...] | None = None,
        cli_task_ids: list[str] | tuple[str, ...] | None = None,
        cli_run_kinds: list[str] | tuple[str, ...] | None = None,
        provider: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout_s: float | None = None,
        retries: int | None = None,
        retry_backoff_s: float | None = None,
        port: str | None = None,
        custom_arch_manifest_paths: list[str | Path] | tuple[str | Path, ...] | None = None,
        max_executions: int | None = None,
    ) -> dict[str, Any]:
        cfg = self.load_config(config_path)
        seed = int(cfg.get("seed", 0)) if isinstance(cfg.get("seed", 0), int) and not isinstance(cfg.get("seed", 0), bool) else 0
        tasks_path = Path(str(cfg["tasks"]))
        tasks, task_hash = self.load_tasks(tasks_path, seed=seed)

        manifest_by_id = self._resolve_custom_manifests(
            manifest_paths=custom_arch_manifest_paths,
            architecture_ids=cli_architectures,
        )

        selection = resolve_experiment_selection(
            cfg,
            tasks,
            cli_mode=cli_mode,
            cli_runs=cli_runs,
            cli_limit=cli_limit,
            cli_architectures=list(cli_architectures) if cli_architectures else None,
            cli_all_tasks=True if cli_all_tasks else None,
            cli_task_categories=list(cli_task_categories) if cli_task_categories else None,
            cli_task_ids=list(cli_task_ids) if cli_task_ids else None,
            cli_run_kinds=list(cli_run_kinds) if cli_run_kinds else None,
            custom_manifests=manifest_by_id,
            known_builtin_architectures=architecture_registry.names(),
        )

        tasks_selected = list(selection.tasks)
        runs_n = selection.repetitions
        architectures = list(selection.architectures)
        run_kinds = selection.run_kinds
        plan = build_plan(tasks_selected, runs=runs_n, architectures=architectures, kinds=run_kinds)
        preview = build_preview(tasks_selected, runs=runs_n, architectures=architectures, kinds=run_kinds)

        provider_settings = resolve_provider_settings(
            cfg,
            cli_timeout_s=timeout_s,
            cli_retries=retries,
            cli_retry_backoff_s=retry_backoff_s,
        )

        requested_port_identity = None
        local_port_provenance = None
        if port:
            # Static identity only: no target import/execution during preflight.
            requested_port_identity = resolve_local_port_identity(port)
            local_port_provenance = requested_port_identity.provenance

        custom_provenance: dict[str, Any] = {}
        custom_identities = {
            arch_id: manifest.artifact_digest
            for arch_id, manifest in manifest_by_id.items()
            if arch_id in architectures
        }
        for arch_id, manifest in manifest_by_id.items():
            if arch_id in architectures:
                custom_provenance[arch_id] = {
                    "manifest_path": str(manifest.manifest_path),
                    "artifact_digest": manifest.artifact_digest,
                }

        experiment_identity = build_execution_identity(
            architectures,
            custom_architecture_digests=custom_identities,
            local_port_identity=(
                requested_port_identity.identity if requested_port_identity else None
            ),
        )
        execution_settings = {
            "max_tokens": cfg.get("max_tokens"),
            "temperature": cfg.get("temperature"),
            "provider": provider or cfg.get("provider"),
            "model": model or cfg.get("model"),
            "base_url": base_url or cfg.get("base_url"),
        }
        experiment_metadata = build_experiment_metadata(
            selection,
            seed=seed,
            task_file_sha256=task_hash,
            preview=preview,
            planned_executions=len(plan),
            execution_settings=execution_settings,
            provider_settings=provider_settings,
            config_path=str(config_path),
        )
        fingerprint = experiment_fingerprint(
            experiment_metadata, identity=experiment_identity
        )

        return {
            "config_path": str(config_path),
            "config": jsonable(cfg),
            "seed": seed,
            "task_file_sha256": task_hash,
            "selection": {
                "evaluation_mode": selection.mode_value,
                "evaluation_mode_source": selection.mode_source.value,
                "evaluation_mode_label": selection.mode_label,
                "evaluation_mode_advisory": selection.mode_advisory,
                "selected_task_ids": list(selection.task_selection.selected_task_ids),
                "selected_architectures": list(architectures),
                "selected_run_kinds": [kind.value for kind in run_kinds],
                "repetitions": runs_n,
            },
            "tasks": [
                {
                    "id": task.id,
                    "title": task.title,
                    "category": task.category,
                }
                for task in tasks_selected
            ],
            "plan": {
                "total_executions": len(plan),
                "max_executions": max_executions,
                "runs_per_task": runs_n,
                "architectures": architectures,
                "run_kinds": [kind.value for kind in run_kinds],
            },
            "preview": jsonable(preview.to_dict()) if hasattr(preview, "to_dict") else jsonable(preview),
            "provider_settings": {
                "timeout_s": provider_settings.timeout_s,
                "retries": provider_settings.retries,
                "retry_backoff_s": provider_settings.retry_backoff_s,
                "sources": provider_settings.metadata_sources(),
            },
            "execution_settings": jsonable(execution_settings),
            "experiment_metadata": jsonable(experiment_metadata),
            "experiment_identity": jsonable(experiment_identity),
            "experiment_fingerprint": fingerprint,
            "custom_architecture_provenance": jsonable(custom_provenance),
            "local_port_provenance": jsonable(local_port_provenance),
            "warnings": [
                jsonable(item.to_dict()) if hasattr(item, "to_dict") else jsonable(item)
                for item in preview.warnings
            ],
            "port": port,
        }

    def preview(self, **kwargs: Any) -> dict[str, Any]:
        return self.resolve(**kwargs)

    def check_resume_compatibility(
        self,
        *,
        results_root: str | Path,
        run_id: str,
        resolved_experiment: dict[str, Any],
    ) -> dict[str, Any]:
        validate_run_id(run_id)
        run_dir = Path(results_root) / run_id
        try:
            kind = inspect_run_directory(run_dir)
        except RunError as exc:
            return {
                "can_resume": False,
                "status": "invalid",
                "differences": [str(exc)],
                "manifest": None,
            }

        if kind is RunDirectoryKind.NEW:
            return {"can_resume": True, "status": "new", "differences": [], "manifest": None}
        if kind is RunDirectoryKind.EMPTY:
            return {"can_resume": True, "status": "empty", "differences": [], "manifest": None}
        if kind is not RunDirectoryKind.EXISTING:
            return {
                "can_resume": False,
                "status": str(kind),
                "differences": [f"unsupported run directory state: {kind}"],
                "manifest": None,
            }

        manifest_path = run_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {
                "can_resume": False,
                "status": "existing_manifest",
                "differences": [f"manifest could not be read: {exc}"],
                "manifest": None,
            }
        if not isinstance(manifest, dict):
            return {
                "can_resume": False,
                "status": "existing_manifest",
                "differences": ["manifest is not a JSON object"],
                "manifest": None,
            }

        differences = compare_experiment_metadata(
            manifest,
            resolved_experiment["experiment_metadata"],
            requested_fingerprint=resolved_experiment.get("experiment_fingerprint"),
            requested_identity=resolved_experiment.get("experiment_identity"),
        )

        return {
            "can_resume": len(differences) == 0,
            "status": "existing_manifest",
            "differences": list(differences),
            "manifest": jsonable(manifest),
            "existing_experiment_metadata": jsonable(metadata_from_manifest(manifest)),
        }

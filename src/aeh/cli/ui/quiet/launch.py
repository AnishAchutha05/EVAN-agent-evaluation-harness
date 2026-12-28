"""Shared Quiet Bench adapter for preview and launch arguments.

This module only translates UI draft state into the existing service
contracts. It does not plan, execute or validate research logic itself.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from aeh.cli.ui.quiet.state import DesignerDraft

DEFAULT_CONFIG_PATH = "configs/pilot.yaml"


class PlanChangedError(ValueError):
    """Raised when a fresh revalidation no longer matches the reviewed plan."""


_REVIEW_FIELDS = (
    "config_path",
    "selection",
    "plan",
    "preview",
    "execution_settings",
    "provider_settings",
    "experiment_metadata",
    "experiment_identity",
    "experiment_fingerprint",
)


def parse_optional_int(value: str, name: str, *, allow_zero: bool) -> int | None:
    """Parse an optional integer field from the Designer draft."""
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if allow_zero:
        if parsed < 0:
            raise ValueError(f"{name} must be >= 0")
    elif parsed < 1:
        raise ValueError(f"{name} must be >= 1")
    return parsed


def preview_kwargs(draft: DesignerDraft) -> dict[str, Any]:
    """Build ExperimentService preview/resolve keyword arguments from a draft."""
    config_path = draft.config_path.strip() or DEFAULT_CONFIG_PATH
    mode = draft.evaluation_mode.strip() or None
    repetitions = parse_optional_int(draft.repetitions, "repetitions", allow_zero=False)
    limit = parse_optional_int(draft.task_limit, "task limit", allow_zero=False)
    max_exec = parse_optional_int(draft.max_executions, "max executions", allow_zero=True)
    selected_arches = list(draft.selected_architectures)
    selected_kinds = list(draft.selected_run_kinds)
    selected_tasks = list(draft.selected_task_ids)
    task_mode = draft.task_selection_mode

    if task_mode == "explicit" and not selected_tasks:
        raise ValueError(
            "explicit task selection is empty; select at least one task or switch to "
            "Default (mode/config selection)"
        )

    return {
        "config_path": config_path,
        "cli_mode": mode,
        "cli_runs": repetitions,
        "cli_limit": limit,
        "cli_architectures": selected_arches or None,
        "cli_task_ids": selected_tasks if task_mode == "explicit" else None,
        "cli_run_kinds": selected_kinds or None,
        "provider": draft.provider.strip() or None,
        "model": draft.model.strip() or None,
        "base_url": draft.base_url.strip() or None,
        "max_executions": max_exec,
    }


def launch_kwargs_from_preview(preview_args: Mapping[str, Any]) -> dict[str, Any]:
    """Translate preview kwargs to RunExecutionService.start_run kwargs.

    The preview API uses ``cli_*`` names; RunExecutionService expects the
    unprefixed execution names and maps them back to resolver arguments.
    """
    return {
        "config_path": preview_args.get("config_path"),
        "mode": preview_args.get("cli_mode"),
        "runs": preview_args.get("cli_runs"),
        "limit": preview_args.get("cli_limit"),
        "architectures": preview_args.get("cli_architectures"),
        "all_tasks": preview_args.get("cli_all_tasks"),
        "task_categories": preview_args.get("cli_task_categories"),
        "task_ids": preview_args.get("cli_task_ids"),
        "run_kinds": preview_args.get("cli_run_kinds"),
        "provider": preview_args.get("provider"),
        "model": preview_args.get("model"),
        "base_url": preview_args.get("base_url"),
        "timeout_s": preview_args.get("timeout_s"),
        "retries": preview_args.get("retries"),
        "retry_backoff_s": preview_args.get("retry_backoff_s"),
        "port": preview_args.get("port"),
        "custom_arch_manifest_paths": preview_args.get("custom_arch_manifest_paths"),
        "max_executions": preview_args.get("max_executions"),
    }


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def previews_match(reviewed: Mapping[str, Any], fresh: Mapping[str, Any]) -> bool:
    """Return True when a freshly resolved preview matches the reviewed plan."""
    for field in _REVIEW_FIELDS:
        if _canonical(reviewed.get(field)) != _canonical(fresh.get(field)):
            return False
    return True

"""User-controlled task, architecture, and scenario selection.

This module represents and resolves experiment selections without changing the
execution planner. Evaluation modes provide defaults; explicit YAML or CLI
selections override those defaults while preserving deterministic ordering and
selection provenance.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from aeh.config.modes import (
    ALL_RUN_KINDS,
    MODE_PRESETS,
    EvaluationMode,
    ResolvedExperimentSettings,
    ValueSource,
    resolve_experiment_settings,
)
from aeh.core.errors import ConfigError
from aeh.core.models import RunKind

if TYPE_CHECKING:
    from aeh.sandbox.manifest import ArchitectureManifest
    from aeh.tasks.base import Task

TASK_SELECTION_KEYS = frozenset({"all", "categories", "task_ids"})


@dataclass(frozen=True)
class TaskSelectionRequest:
    """Parsed task-selection request before applying it to available tasks."""

    all_tasks: bool = False
    categories: tuple[str, ...] = ()
    task_ids: tuple[str, ...] = ()

    @property
    def is_specified(self) -> bool:
        return self.all_tasks or bool(self.categories) or bool(self.task_ids)


@dataclass(frozen=True)
class ResolvedTaskSelection:
    """Resolved task subset in deterministic source-task order."""

    tasks: tuple[Task, ...]
    available_task_count: int
    available_categories: tuple[str, ...]
    requested: TaskSelectionRequest | None
    source: ValueSource

    @property
    def selected_task_ids(self) -> tuple[str, ...]:
        return tuple(task.id for task in self.tasks)

    @property
    def is_explicit(self) -> bool:
        return self.source in {ValueSource.CLI, ValueSource.YAML}

    @property
    def selects_all_available_tasks(self) -> bool:
        return (
            self.available_task_count > 0
            and len(self.tasks) == self.available_task_count
        )


@dataclass(frozen=True)
class ResolvedArchitectureSelection:
    """Resolved architecture subset plus selected custom manifests."""

    architectures: tuple[str, ...]
    source: ValueSource
    known_builtins: tuple[str, ...]
    custom_manifests: Mapping[str, ArchitectureManifest]

    @property
    def is_explicit(self) -> bool:
        return self.source in {ValueSource.CLI, ValueSource.YAML}

    def manifest_for(self, architecture_id: str) -> ArchitectureManifest | None:
        return self.custom_manifests.get(architecture_id)


@dataclass(frozen=True)
class ResolvedScenarioSelection:
    """Resolved run-kind/scenario subset in canonical RunKind order."""

    run_kinds: tuple[RunKind, ...]
    source: ValueSource

    @property
    def is_explicit(self) -> bool:
        return self.source in {ValueSource.CLI, ValueSource.YAML}

    @property
    def is_complete(self) -> bool:
        return self.run_kinds == ALL_RUN_KINDS

    @property
    def missing_run_kinds(self) -> tuple[RunKind, ...]:
        selected = set(self.run_kinds)
        return tuple(kind for kind in ALL_RUN_KINDS if kind not in selected)


@dataclass(frozen=True)
class ResolvedExperimentSelection:
    """Combined mode defaults and user-controlled experiment selections."""

    settings: ResolvedExperimentSettings
    task_selection: ResolvedTaskSelection
    architecture_selection: ResolvedArchitectureSelection
    scenario_selection: ResolvedScenarioSelection

    @property
    def mode(self) -> EvaluationMode | None:
        return self.settings.mode

    @property
    def mode_value(self) -> str:
        return self.settings.mode_value

    @property
    def mode_label(self) -> str:
        return self.settings.mode_label

    @property
    def mode_advisory(self) -> str | None:
        return self.settings.mode_advisory

    @property
    def mode_source(self) -> ValueSource:
        return self.settings.mode_source

    @property
    def is_legacy(self) -> bool:
        return self.settings.is_legacy

    @property
    def preset_version(self) -> str:
        return self.settings.preset_version

    @property
    def repetitions(self) -> int:
        return self.settings.repetitions

    @property
    def tasks(self) -> tuple[Task, ...]:
        return self.task_selection.tasks

    @property
    def architectures(self) -> tuple[str, ...]:
        return self.architecture_selection.architectures

    @property
    def run_kinds(self) -> tuple[RunKind, ...]:
        return self.scenario_selection.run_kinds

    def source_for(self, field: str) -> ValueSource:
        return self.settings.source_for(field)

    @property
    def selects_all_tasks(self) -> bool:
        return self.task_selection.selects_all_available_tasks

    @property
    def selects_all_run_kinds(self) -> bool:
        return self.scenario_selection.is_complete

    @property
    def task_coverage(self) -> str:
        return "complete" if self.selects_all_tasks else "reduced"

    @property
    def scenario_coverage(self) -> str:
        return "complete" if self.selects_all_run_kinds else "reduced"

    @property
    def reduction_reasons(self) -> tuple[str, ...]:
        reasons: list[str] = []
        if self.mode is None:
            reasons.append("legacy configuration is unclassified")
        elif self.mode is EvaluationMode.QUICK:
            reasons.append(
                "quick mode is exploratory and not suitable for full research claims"
            )
        if not self.selects_all_tasks:
            reasons.append(
                f"task selection covers {len(self.tasks)} of "
                f"{self.task_selection.available_task_count} available tasks"
            )
        if not self.selects_all_run_kinds:
            missing = ", ".join(k.value for k in self.scenario_selection.missing_run_kinds)
            reasons.append(f"scenario selection excludes: {missing}")
        if (
            self.mode is EvaluationMode.FULL_RESEARCH
            and self.repetitions < MODE_PRESETS[self.mode].repetitions
        ):
            reasons.append(
                f"repetitions {self.repetitions} below full_research preset of "
                f"{MODE_PRESETS[self.mode].repetitions}"
            )
        return tuple(reasons)

    @property
    def is_complete_benchmark(self) -> bool:
        """Whether this selection has full benchmark scope.

        This reflects coverage only (full-research mode, all available tasks,
        all five run kinds, and at least the preset repetition count). It does
        not assert statistical conclusiveness.
        """

        return (
            self.mode is EvaluationMode.FULL_RESEARCH
            and self.selects_all_tasks
            and self.selects_all_run_kinds
            and self.repetitions >= MODE_PRESETS[self.mode].repetitions
        )

    @property
    def benchmark_scope(self) -> str:
        if self.is_complete_benchmark:
            return "complete_benchmark"
        if self.mode is EvaluationMode.FULL_RESEARCH:
            return "reduced_selection"
        if self.mode is EvaluationMode.QUICK:
            return "quick_exploratory"
        return "legacy_unclassified"


def _unique_strings(values: object, *, key: str) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or isinstance(values, (str, bytes)):
        raise ConfigError(f"config key '{key}' must be a list of strings", key=key)
    if not values:
        raise ConfigError(f"config key '{key}' must not be empty", key=key)
    normalized: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(
                f"config key '{key}' must contain non-empty strings", key=key
            )
        text = item.strip()
        if text not in seen:
            seen.add(text)
            normalized.append(text)
    if not normalized:
        raise ConfigError(f"config key '{key}' must not be empty", key=key)
    return tuple(normalized)


def parse_task_selection(value: object) -> TaskSelectionRequest:
    """Validate and parse a ``task_selection`` configuration mapping."""

    if not isinstance(value, Mapping):
        raise ConfigError(
            "config key 'task_selection' must be a mapping with 'all', "
            "'categories', and/or 'task_ids'",
            key="task_selection",
        )
    unknown = sorted(
        str(key) for key in value if str(key) not in TASK_SELECTION_KEYS
    )
    if unknown:
        raise ConfigError(
            f"unknown task_selection key(s): {', '.join(unknown)}",
            key="task_selection",
        )
    all_tasks = value.get("all", False)
    if not isinstance(all_tasks, bool):
        raise ConfigError(
            "config key 'task_selection.all' must be a boolean",
            key="task_selection.all",
        )
    categories = (
        _unique_strings(value["categories"], key="task_selection.categories")
        if "categories" in value
        else ()
    )
    task_ids = (
        _unique_strings(value["task_ids"], key="task_selection.task_ids")
        if "task_ids" in value
        else ()
    )
    if all_tasks and (categories or task_ids):
        raise ConfigError(
            "task_selection.all cannot be combined with categories or task_ids",
            key="task_selection",
        )
    if not all_tasks and not categories and not task_ids:
        raise ConfigError(
            "task_selection must select all tasks, at least one category, or "
            "at least one task id",
            key="task_selection",
        )
    return TaskSelectionRequest(
        all_tasks=all_tasks,
        categories=categories,
        task_ids=task_ids,
    )


def _parse_run_kind_item(item: object, *, key: str) -> RunKind:
    if isinstance(item, RunKind):
        return item
    if not isinstance(item, str) or not item.strip():
        raise ConfigError(
            f"config key '{key}' must contain scenario names", key=key
        )
    normalized = item.strip().lower()
    try:
        return RunKind(normalized)
    except ValueError as exc:
        allowed = ", ".join(kind.value for kind in ALL_RUN_KINDS)
        raise ConfigError(
            f"invalid scenario {item!r} in '{key}'; expected one of: {allowed}",
            key=key,
        ) from exc


def parse_run_kinds(value: object, *, key: str = "run_kinds") -> tuple[RunKind, ...]:
    """Validate configured scenarios and return them in canonical RunKind order."""

    if not isinstance(value, (list, tuple)) or isinstance(value, (str, bytes)):
        raise ConfigError(f"config key '{key}' must be a list of scenarios", key=key)
    if not value:
        raise ConfigError(f"config key '{key}' must not be empty", key=key)
    selected: set[RunKind] = set()
    for item in value:
        kind = _parse_run_kind_item(item, key=key)
        if kind in selected:
            raise ConfigError(
                f"config key '{key}' contains duplicate scenario {kind.value!r}",
                key=key,
            )
        selected.add(kind)
    return tuple(kind for kind in ALL_RUN_KINDS if kind in selected)


def resolve_scenario_selection(
    config: Mapping[str, Any],
    *,
    cli_run_kinds: Sequence[str | RunKind] | None = None,
    mode: EvaluationMode | None = None,
) -> ResolvedScenarioSelection:
    """Resolve scenarios from CLI, YAML, mode preset, or legacy default."""

    if cli_run_kinds is not None:
        return ResolvedScenarioSelection(
            run_kinds=parse_run_kinds(list(cli_run_kinds)),
            source=ValueSource.CLI,
        )
    if "run_kinds" in config:
        return ResolvedScenarioSelection(
            run_kinds=parse_run_kinds(config["run_kinds"]),
            source=ValueSource.YAML,
        )
    if mode is not None:
        return ResolvedScenarioSelection(
            run_kinds=MODE_PRESETS[mode].run_kinds,
            source=ValueSource.MODE_PRESET,
        )
    return ResolvedScenarioSelection(
        run_kinds=ALL_RUN_KINDS,
        source=ValueSource.LEGACY_DEFAULT,
    )


def _normalize_architecture_list(value: object, *, key: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or isinstance(value, (str, bytes)):
        raise ConfigError(
            f"config key '{key}' must be a non-empty list of architecture names",
            key=key,
        )
    if not value:
        raise ConfigError(
            f"config key '{key}' must be a non-empty list of architecture names",
            key=key,
        )
    names: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(
                f"config key '{key}' must be a non-empty list of architecture names",
                key=key,
            )
        text = item.strip()
        if text in seen:
            raise ConfigError(
                f"config key '{key}' must not contain duplicate architectures",
                key=key,
            )
        seen.add(text)
        names.append(text)
    return tuple(names)


def _normalize_custom_manifests(
    value: Mapping[str, ArchitectureManifest]
    | Sequence[ArchitectureManifest]
    | None,
) -> dict[str, ArchitectureManifest]:
    if value is None:
        return {}
    from aeh.sandbox.manifest import ArchitectureManifest

    result: dict[str, ArchitectureManifest] = {}
    if isinstance(value, Mapping):
        items: Iterable[tuple[object, object]] = value.items()
        for raw_key, manifest in items:
            if not isinstance(manifest, ArchitectureManifest):
                raise ConfigError(
                    "custom_manifests values must be ArchitectureManifest instances",
                    key="architectures",
                )
            if str(raw_key) != manifest.architecture_id:
                raise ConfigError(
                    "custom_manifests mapping keys must match manifest architecture_id",
                    key="architectures",
                )
            result[manifest.architecture_id] = manifest
        return result
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ConfigError(
            "custom_manifests must be a mapping or sequence of manifests",
            key="architectures",
        )
    for manifest in value:
        if not isinstance(manifest, ArchitectureManifest):
            raise ConfigError(
                "custom_manifests must contain ArchitectureManifest instances",
                key="architectures",
            )
        if manifest.architecture_id in result:
            raise ConfigError(
                f"duplicate custom architecture_id {manifest.architecture_id!r}",
                key="architectures",
            )
        result[manifest.architecture_id] = manifest
    return result


def resolve_architecture_selection(
    config: Mapping[str, Any],
    *,
    cli_architectures: Sequence[str] | None = None,
    custom_manifests: Mapping[str, ArchitectureManifest]
    | Sequence[ArchitectureManifest]
    | None = None,
    known_builtins: Sequence[str] | None = None,
) -> ResolvedArchitectureSelection:
    """Resolve architectures using existing registry and sandbox validation."""

    from aeh.architectures.registry import registry as architecture_registry
    from aeh.sandbox.manager import SandboxManager

    manifests = _normalize_custom_manifests(custom_manifests)
    if known_builtins is None:
        builtins = tuple(architecture_registry.names())
    else:
        if isinstance(known_builtins, (str, bytes)):
            raise ConfigError(
                "known_builtins must be a sequence of architecture names",
                key="architectures",
            )
        builtin_items = tuple(known_builtins)
        if any(not isinstance(name, str) or not name.strip() for name in builtin_items):
            raise ConfigError(
                "known_builtins must be a sequence of architecture names",
                key="architectures",
            )
        builtins = tuple(name.strip() for name in builtin_items)

    if cli_architectures is not None:
        requested = _normalize_architecture_list(
            cli_architectures, key="architectures"
        )
        source = ValueSource.CLI
    elif "architectures" in config:
        requested = _normalize_architecture_list(
            config["architectures"], key="architectures"
        )
        source = ValueSource.YAML
    elif builtins:
        requested = builtins
        source = ValueSource.LEGACY_DEFAULT
    else:
        requested = tuple(manifests)
        source = ValueSource.LEGACY_DEFAULT
        if not requested:
            raise ConfigError(
                "at least one architecture must be selected", key="architectures"
            )

    try:
        SandboxManager(root=".").validate_selection(
            list(requested),
            known_builtins=set(builtins),
            known_custom=set(manifests),
        )
    except ValueError as exc:
        raise ConfigError(str(exc), key="architectures") from exc

    selected_manifests = {
        name: manifests[name] for name in requested if name in manifests
    }
    return ResolvedArchitectureSelection(
        architectures=requested,
        source=source,
        known_builtins=builtins,
        custom_manifests=selected_manifests,
    )


def _cli_task_selection(
    *,
    cli_all_tasks: bool | None,
    cli_task_categories: Sequence[str] | None,
    cli_task_ids: Sequence[str] | None,
) -> TaskSelectionRequest | None:
    data: dict[str, Any] = {}
    if cli_all_tasks is not None:
        data["all"] = cli_all_tasks
    if cli_task_categories is not None:
        data["categories"] = list(cli_task_categories)
    if cli_task_ids is not None:
        data["task_ids"] = list(cli_task_ids)
    if not data:
        return None
    return parse_task_selection(data)


def resolve_experiment_selection(
    config: Mapping[str, Any],
    tasks: Iterable[Task],
    *,
    cli_mode: str | EvaluationMode | None = None,
    cli_runs: int | None = None,
    cli_limit: int | None = None,
    cli_architectures: Sequence[str] | None = None,
    cli_all_tasks: bool | None = None,
    cli_task_categories: Sequence[str] | None = None,
    cli_task_ids: Sequence[str] | None = None,
    cli_run_kinds: Sequence[str | RunKind] | None = None,
    custom_manifests: Mapping[str, ArchitectureManifest]
    | Sequence[ArchitectureManifest]
    | None = None,
    known_builtin_architectures: Sequence[str] | None = None,
    legacy_default_runs: int = 1,
) -> ResolvedExperimentSelection:
    """Resolve mode defaults and all user-controlled experiment selections.

    Precedence for each selectable area is explicit CLI selection, explicit
    YAML selection, evaluation-mode preset/default, then legacy behavior.
    Explicit task selections override the Quick mode three-task default, while
    an explicit CLI ``limit`` still caps the resolved selection.
    """

    task_list = tuple(tasks)
    task_ids = [task.id for task in task_list]
    if len(set(task_ids)) != len(task_ids):
        raise ConfigError("task ids must be unique", key="tasks")

    base_settings = resolve_experiment_settings(
        config,
        cli_mode=cli_mode,
        cli_runs=cli_runs,
        cli_limit=cli_limit,
        available_tasks=len(task_list),
        legacy_default_runs=legacy_default_runs,
    )
    available_categories = tuple(
        sorted({task.category for task in task_list})
    )

    yaml_selection = (
        parse_task_selection(config["task_selection"])
        if "task_selection" in config
        else None
    )
    cli_selection = _cli_task_selection(
        cli_all_tasks=cli_all_tasks,
        cli_task_categories=cli_task_categories,
        cli_task_ids=cli_task_ids,
    )
    requested_selection = (
        cli_selection if cli_selection is not None else yaml_selection
    )
    selection_source = (
        ValueSource.CLI
        if cli_selection is not None
        else ValueSource.YAML
        if yaml_selection is not None
        else None
    )

    if requested_selection is None:
        selected_tasks = (
            task_list[: base_settings.effective_task_limit]
            if base_settings.effective_task_limit is not None
            else task_list
        )
        resolved_settings = base_settings
        task_selection_source = base_settings.source_for("task_limit")
    else:
        category_set = {task.category for task in task_list}
        unknown_categories = [
            category
            for category in requested_selection.categories
            if category not in category_set
        ]
        if unknown_categories:
            raise ConfigError(
                "unknown task category(s): "
                + ", ".join(unknown_categories)
                + "; available categories: "
                + (", ".join(available_categories) if available_categories else "none"),
                key="task_selection.categories",
            )
        known_ids = set(task_ids)
        unknown_ids = [
            task_id
            for task_id in requested_selection.task_ids
            if task_id not in known_ids
        ]
        if unknown_ids:
            raise ConfigError(
                "unknown task id(s): " + ", ".join(unknown_ids),
                key="task_selection.task_ids",
            )

        if requested_selection.all_tasks:
            selected_tasks = list(task_list)
        else:
            chosen_categories = set(requested_selection.categories)
            chosen_ids = set(requested_selection.task_ids)
            selected_tasks = [
                task
                for task in task_list
                if task.category in chosen_categories or task.id in chosen_ids
            ]
        if not selected_tasks:
            raise ConfigError(
                "task selection matched no tasks", key="task_selection"
            )

        if cli_limit is not None:
            effective_limit: int | None = min(cli_limit, len(selected_tasks))
            selected_tasks = selected_tasks[:cli_limit]
            requested_limit: int | None = cli_limit
            task_limit_source = ValueSource.CLI
        else:
            effective_limit = None
            requested_limit = None
            task_limit_source = selection_source or ValueSource.LEGACY_DEFAULT
        if not selected_tasks:
            raise ConfigError(
                "task selection must include at least one task", key="task_selection"
            )
        if selection_source is None:
            raise ConfigError(
                "task selection source could not be determined", key="task_selection"
            )
        task_selection_source = selection_source
        resolved_settings = replace(
            base_settings,
            requested_task_limit=requested_limit,
            effective_task_limit=effective_limit,
            sources={
                **base_settings.sources,
                "task_limit": task_limit_source,
            },
        )

    if not selected_tasks:
        raise ConfigError(
            "at least one task must be selected", key="task_selection"
        )

    task_selection = ResolvedTaskSelection(
        tasks=tuple(selected_tasks),
        available_task_count=len(task_list),
        available_categories=available_categories,
        requested=requested_selection,
        source=task_selection_source,
    )
    architecture_selection = resolve_architecture_selection(
        config,
        cli_architectures=cli_architectures,
        custom_manifests=custom_manifests,
        known_builtins=known_builtin_architectures,
    )
    scenario_selection = resolve_scenario_selection(
        config,
        cli_run_kinds=cli_run_kinds,
        mode=base_settings.mode,
    )
    return ResolvedExperimentSelection(
        settings=resolved_settings,
        task_selection=task_selection,
        architecture_selection=architecture_selection,
        scenario_selection=scenario_selection,
    )

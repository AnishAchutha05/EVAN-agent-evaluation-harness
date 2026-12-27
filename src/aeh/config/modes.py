"""Evaluation mode definitions and experiment-setting resolution.

Evaluation modes are presets over the existing planner inputs. They do not
create a separate execution pipeline, modify run-kind semantics, or change
metric definitions.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from aeh.core.errors import ConfigError
from aeh.core.models import RunKind

ALL_RUN_KINDS: tuple[RunKind, ...] = (
    RunKind.CLEAN,
    RunKind.FAULT,
    RunKind.COUNTERFACTUAL,
    RunKind.INJECTION,
    RunKind.PROBE,
)


class EvaluationMode(str, Enum):
    """Supported named evaluation modes."""

    QUICK = "quick"
    FULL_RESEARCH = "full_research"


class ValueSource(str, Enum):
    """Where a resolved setting's value came from."""

    CLI = "cli"
    YAML = "yaml"
    MODE_PRESET = "mode_preset"
    LEGACY_DEFAULT = "legacy_default"


@dataclass(frozen=True)
class EvaluationModePreset:
    """Mode-specific defaults for planner inputs only."""

    mode: EvaluationMode
    label: str
    advisory: str
    task_count: int | None  # None means all available tasks
    repetitions: int
    run_kinds: tuple[RunKind, ...] = ALL_RUN_KINDS


MODE_PRESETS: dict[EvaluationMode, EvaluationModePreset] = {
    EvaluationMode.QUICK: EvaluationModePreset(
        mode=EvaluationMode.QUICK,
        label="Quick Evaluation (exploratory)",
        advisory=(
            "Exploratory only; not suitable for full research claims. "
            "Use evaluation_mode: full_research for research comparisons."
        ),
        task_count=3,
        repetitions=1,
    ),
    EvaluationMode.FULL_RESEARCH: EvaluationModePreset(
        mode=EvaluationMode.FULL_RESEARCH,
        label="Full Research Evaluation",
        advisory=(
            "Research-oriented preset; does not automatically establish "
            "or claim statistical conclusiveness."
        ),
        task_count=None,
        repetitions=3,
    ),
}

LEGACY_MODE_LABEL = "Unclassified (legacy configuration)"
# Version of the built-in mode presets. Stored in experiment metadata so that
# reports and manifests can identify which preset semantics were applied.
MODE_PRESET_VERSION = "1"


def parse_evaluation_mode(value: object) -> EvaluationMode:
    """Validate a configured evaluation_mode value."""

    if isinstance(value, EvaluationMode):
        return value
    try:
        return EvaluationMode(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            "config key 'evaluation_mode' must be 'quick' or 'full_research'",
            key="evaluation_mode",
        ) from exc


def validate_evaluation_mode(data: Mapping[str, Any]) -> EvaluationMode | None:
    """Return the configured mode, or None when the key is absent."""

    if "evaluation_mode" not in data:
        return None
    return parse_evaluation_mode(data["evaluation_mode"])


@dataclass(frozen=True)
class ResolvedExperimentSettings:
    """Effective mode-sensitive settings plus value provenance."""

    mode: EvaluationMode | None
    mode_label: str
    mode_advisory: str | None
    repetitions: int
    requested_task_limit: int | None
    effective_task_limit: int | None
    available_tasks: int | None
    run_kinds: tuple[RunKind, ...]
    sources: dict[str, ValueSource]

    @property
    def is_legacy(self) -> bool:
        return self.mode is None

    @property
    def preset_version(self) -> str:
        return MODE_PRESET_VERSION

    @property
    def mode_value(self) -> str:
        return self.mode.value if self.mode is not None else "unclassified"

    def source_for(self, field: str) -> ValueSource:
        return self.sources[field]

    @property
    def mode_source(self) -> ValueSource:
        return self.sources.get("evaluation_mode", ValueSource.LEGACY_DEFAULT)

    def is_explicit(self, field: str) -> bool:
        return self.sources.get(field) in {ValueSource.CLI, ValueSource.YAML}


def _validated_positive_int(value: object, *, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError(f"config key '{name}' must be an integer >= 1", key=name)
    return value


def _validated_limit(value: object, *, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ConfigError(f"{name} must be an integer >= 0", key=name)
    return value


def resolve_experiment_settings(
    config: Mapping[str, Any],
    *,
    cli_mode: str | EvaluationMode | None = None,
    cli_runs: int | None = None,
    cli_limit: int | None = None,
    available_tasks: int | None = None,
    legacy_default_runs: int = 1,
) -> ResolvedExperimentSettings:
    """Resolve effective repetitions/task limit for an experiment.

    Precedence is: explicit CLI argument, explicit YAML configuration,
    evaluation-mode preset (when configured), then legacy default when no
    evaluation_mode is specified. ``available_tasks`` is optional; when given
    it is used to clamp the effective task limit (e.g. Quick mode with fewer
    than three tasks) and reject an empty task set.
    """

    if available_tasks is not None:
        if (
            not isinstance(available_tasks, int)
            or isinstance(available_tasks, bool)
            or available_tasks < 0
        ):
            raise ConfigError(
                "available_tasks must be a non-negative integer", key="tasks"
            )
        if available_tasks == 0:
            raise ConfigError(
                "at least one task is required for an evaluation", key="tasks"
            )
    if cli_mode is not None:
        cli_mode_value: EvaluationMode | None = parse_evaluation_mode(cli_mode)
    else:
        cli_mode_value = None
    if cli_runs is not None:
        _validated_positive_int(cli_runs, name="runs")
    if cli_limit is not None:
        _validated_limit(cli_limit, name="limit")
    yaml_runs: int | None = None
    if "runs" in config:
        yaml_runs = _validated_positive_int(config["runs"], name="runs")
    yaml_mode = (
        parse_evaluation_mode(config["evaluation_mode"])
        if "evaluation_mode" in config
        else None
    )
    if cli_mode_value is not None:
        mode: EvaluationMode | None = cli_mode_value
        mode_source = ValueSource.CLI
    elif yaml_mode is not None:
        mode = yaml_mode
        mode_source = ValueSource.YAML
    else:
        mode = None
        mode_source = ValueSource.LEGACY_DEFAULT

    if mode is None:
        mode_label = LEGACY_MODE_LABEL
        advisory: str | None = None
        if cli_runs is not None:
            repetitions = cli_runs
            repetitions_source = ValueSource.CLI
        elif yaml_runs is not None:
            repetitions = yaml_runs
            repetitions_source = ValueSource.YAML
        else:
            repetitions = _validated_positive_int(
                legacy_default_runs, name="runs"
            )
            repetitions_source = ValueSource.LEGACY_DEFAULT
        if cli_limit is not None:
            requested_limit: int | None = cli_limit
            limit_source = ValueSource.CLI
        else:
            requested_limit = None
            limit_source = ValueSource.LEGACY_DEFAULT
        run_kinds = ALL_RUN_KINDS
    else:
        preset = MODE_PRESETS[mode]
        mode_label = preset.label
        advisory = preset.advisory
        if cli_runs is not None:
            repetitions = cli_runs
            repetitions_source = ValueSource.CLI
        elif yaml_runs is not None:
            repetitions = yaml_runs
            repetitions_source = ValueSource.YAML
        else:
            repetitions = preset.repetitions
            repetitions_source = ValueSource.MODE_PRESET
        if cli_limit is not None:
            requested_limit = cli_limit
            limit_source = ValueSource.CLI
        else:
            requested_limit = preset.task_count
            limit_source = ValueSource.MODE_PRESET
        run_kinds = ALL_RUN_KINDS

    effective_limit = requested_limit
    if effective_limit is not None and available_tasks is not None:
        effective_limit = min(effective_limit, available_tasks)

    return ResolvedExperimentSettings(
        mode=mode,
        mode_label=mode_label,
        mode_advisory=advisory,
        repetitions=repetitions,
        requested_task_limit=requested_limit,
        effective_task_limit=effective_limit,
        available_tasks=available_tasks,
        run_kinds=run_kinds,
        sources={
            "evaluation_mode": mode_source,
            "repetitions": repetitions_source,
            "task_limit": limit_source,
        },
    )

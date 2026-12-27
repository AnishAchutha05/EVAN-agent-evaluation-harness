from pathlib import Path

import pytest

from aeh.config.loader import load_config
from aeh.config.modes import (
    ALL_RUN_KINDS,
    LEGACY_MODE_LABEL,
    MODE_PRESETS,
    EvaluationMode,
    ValueSource,
    parse_evaluation_mode,
    resolve_experiment_settings,
    validate_evaluation_mode,
)
from aeh.core.errors import ConfigError
from aeh.core.models import RunKind
from aeh.runner.plan import DEFAULT_KINDS


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("quick", EvaluationMode.QUICK),
        ("full_research", EvaluationMode.FULL_RESEARCH),
        (EvaluationMode.QUICK, EvaluationMode.QUICK),
    ],
)
def test_parse_evaluation_mode_valid(raw: object, expected: EvaluationMode) -> None:
    assert parse_evaluation_mode(raw) is expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "fast",
        "full-research",
        "research",
        "QUICK",
        "Quick",
        " quick",
        None,
        1,
        True,
        [],
        {},
    ],
)
def test_parse_evaluation_mode_rejects_invalid_values(raw: object) -> None:
    with pytest.raises(ConfigError) as exc:
        parse_evaluation_mode(raw)
    assert "evaluation_mode" in str(exc.value)
    assert exc.value.context.get("key") == "evaluation_mode"


def test_validate_evaluation_mode_distinguishes_absent_and_invalid() -> None:
    assert validate_evaluation_mode({"tasks": "tasks.json"}) is None
    assert validate_evaluation_mode({"evaluation_mode": "quick"}) is EvaluationMode.QUICK
    with pytest.raises(ConfigError):
        validate_evaluation_mode({"evaluation_mode": "not_a_mode"})


@pytest.mark.parametrize("mode", ["quick", "full_research"])
def test_load_config_accepts_evaluation_mode(tmp_path: Path, mode: str) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        f"tasks: tests/fixtures/tasks.json\nevaluation_mode: {mode}\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg["evaluation_mode"] == mode


@pytest.mark.parametrize("raw", ["", "fast", "full-research", 3, True])
def test_load_config_rejects_invalid_evaluation_mode(tmp_path: Path, raw: object) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        f"tasks: tests/fixtures/tasks.json\nevaluation_mode: {raw!r}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert "evaluation_mode" in str(exc.value)
    assert exc.value.context.get("key") == "evaluation_mode"


def test_quick_mode_preset_defaults() -> None:
    settings = resolve_experiment_settings(
        {"evaluation_mode": "quick"}, available_tasks=7
    )

    assert settings.mode is EvaluationMode.QUICK
    assert settings.mode_value == "quick"
    assert not settings.is_legacy
    assert "exploratory" in settings.mode_label.lower()
    assert settings.mode_advisory is not None
    assert "exploratory" in settings.mode_advisory.lower()
    assert "not suitable for full research claims" in settings.mode_advisory.lower()
    assert settings.repetitions == 1
    assert settings.requested_task_limit == 3
    assert settings.effective_task_limit == 3
    assert settings.available_tasks == 7
    assert settings.source_for("repetitions") is ValueSource.MODE_PRESET
    assert settings.source_for("task_limit") is ValueSource.MODE_PRESET
    assert not settings.is_explicit("repetitions")
    assert not settings.is_explicit("task_limit")
    assert settings.run_kinds == DEFAULT_KINDS


def test_full_research_mode_preset_defaults() -> None:
    settings = resolve_experiment_settings(
        {"evaluation_mode": "full_research"}, available_tasks=7
    )

    assert settings.mode is EvaluationMode.FULL_RESEARCH
    assert settings.mode_value == "full_research"
    assert not settings.is_legacy
    assert settings.mode_advisory is not None
    assert "statistical conclusiveness" in settings.mode_advisory.lower()
    assert "does not automatically" in settings.mode_advisory.lower()
    assert settings.repetitions == 3
    assert settings.requested_task_limit is None
    assert settings.effective_task_limit is None
    assert settings.available_tasks == 7
    assert settings.source_for("repetitions") is ValueSource.MODE_PRESET
    assert settings.source_for("task_limit") is ValueSource.MODE_PRESET
    assert settings.run_kinds == DEFAULT_KINDS


@pytest.mark.parametrize(
    ("mode", "yaml_runs", "expected_runs"),
    [
        ("quick", 5, 5),
        ("full_research", 1, 1),
    ],
)
def test_explicit_yaml_runs_overrides_mode_preset(
    mode: str, yaml_runs: int, expected_runs: int
) -> None:
    settings = resolve_experiment_settings(
        {"evaluation_mode": mode, "runs": yaml_runs}, available_tasks=7
    )

    assert settings.repetitions == expected_runs
    assert settings.source_for("repetitions") is ValueSource.YAML
    assert settings.is_explicit("repetitions")


@pytest.mark.parametrize("mode", ["quick", "full_research"])
def test_explicit_cli_overrides_yaml_and_mode_preset(mode: str) -> None:
    settings = resolve_experiment_settings(
        {"evaluation_mode": mode, "runs": 2},
        cli_runs=4,
        cli_limit=1,
        available_tasks=7,
    )

    assert settings.repetitions == 4
    assert settings.requested_task_limit == 1
    assert settings.effective_task_limit == 1
    assert settings.source_for("repetitions") is ValueSource.CLI
    assert settings.source_for("task_limit") is ValueSource.CLI
    assert settings.is_explicit("repetitions")
    assert settings.is_explicit("task_limit")


def test_override_precedence_cli_yaml_mode_then_legacy() -> None:
    base = {"evaluation_mode": "quick", "runs": 2}

    # 1. Explicit CLI beats explicit YAML and mode preset.
    cli = resolve_experiment_settings(
        base, cli_runs=5, cli_limit=4, available_tasks=10
    )
    assert cli.repetitions == 5
    assert cli.source_for("repetitions") is ValueSource.CLI
    assert cli.effective_task_limit == 4
    assert cli.source_for("task_limit") is ValueSource.CLI

    # 2. Explicit YAML beats mode preset.
    yaml_only = resolve_experiment_settings(base, available_tasks=10)
    assert yaml_only.repetitions == 2
    assert yaml_only.source_for("repetitions") is ValueSource.YAML
    assert yaml_only.effective_task_limit == 3
    assert yaml_only.source_for("task_limit") is ValueSource.MODE_PRESET

    # 3. Mode preset beats the legacy fallback when YAML omits the setting.
    preset = resolve_experiment_settings(
        {"evaluation_mode": "quick"}, available_tasks=10
    )
    assert preset.repetitions == 1
    assert preset.source_for("repetitions") is ValueSource.MODE_PRESET
    assert preset.effective_task_limit == 3
    assert preset.source_for("task_limit") is ValueSource.MODE_PRESET

    # 4. Legacy fallback is only used when no evaluation_mode is configured.
    legacy = resolve_experiment_settings({}, available_tasks=10)
    assert legacy.repetitions == 1
    assert legacy.source_for("repetitions") is ValueSource.LEGACY_DEFAULT
    assert legacy.effective_task_limit is None
    assert legacy.source_for("task_limit") is ValueSource.LEGACY_DEFAULT


def test_legacy_config_without_mode_is_unclassified_and_never_auto_classified() -> None:
    implicit = resolve_experiment_settings({}, available_tasks=10)
    assert implicit.mode is None
    assert implicit.is_legacy
    assert implicit.mode_value == "unclassified"
    assert implicit.mode_label == LEGACY_MODE_LABEL
    assert implicit.mode_advisory is None
    assert implicit.repetitions == 1
    assert implicit.source_for("repetitions") is ValueSource.LEGACY_DEFAULT
    assert implicit.requested_task_limit is None
    assert implicit.effective_task_limit is None
    assert implicit.run_kinds == DEFAULT_KINDS

    # Existing explicit values still behave as before, but do not invent a mode.
    one_run = resolve_experiment_settings({"runs": 1}, available_tasks=10)
    three_runs = resolve_experiment_settings(
        {"runs": 3}, cli_limit=2, available_tasks=10
    )
    for settings in (one_run, three_runs):
        assert settings.mode is None
        assert settings.is_legacy
        assert settings.mode_value == "unclassified"
        assert settings.mode_label == LEGACY_MODE_LABEL
        assert settings.source_for("repetitions") is ValueSource.YAML
    assert one_run.repetitions == 1
    assert three_runs.repetitions == 3
    assert three_runs.requested_task_limit == 2
    assert three_runs.effective_task_limit == 2
    assert three_runs.source_for("task_limit") is ValueSource.CLI


@pytest.mark.parametrize(
    ("available_tasks", "expected_effective_limit"),
    [(2, 2), (1, 1)],
)
def test_quick_mode_clamps_task_limit_when_fewer_than_three_tasks(
    available_tasks: int, expected_effective_limit: int
) -> None:
    settings = resolve_experiment_settings(
        {"evaluation_mode": "quick"}, available_tasks=available_tasks
    )

    assert settings.requested_task_limit == 3
    assert settings.effective_task_limit == expected_effective_limit
    assert settings.available_tasks == available_tasks


def test_quick_mode_rejects_empty_task_set() -> None:
    with pytest.raises(ConfigError, match="at least one task"):
        resolve_experiment_settings({"evaluation_mode": "quick"}, available_tasks=0)


@pytest.mark.parametrize("available_tasks", [0, -1, True, "3"])
def test_full_research_rejects_empty_or_invalid_task_set(
    available_tasks: object,
) -> None:
    with pytest.raises(ConfigError):
        resolve_experiment_settings(
            {"evaluation_mode": "full_research"},
            available_tasks=available_tasks,  # type: ignore[arg-type]
        )


def test_modes_keep_the_existing_five_run_kinds() -> None:
    expected = (
        RunKind.CLEAN,
        RunKind.FAULT,
        RunKind.COUNTERFACTUAL,
        RunKind.INJECTION,
        RunKind.PROBE,
    )
    assert ALL_RUN_KINDS == expected
    assert tuple(RunKind) == expected
    assert DEFAULT_KINDS == expected
    for preset in MODE_PRESETS.values():
        assert preset.run_kinds == expected


@pytest.mark.parametrize("cli_runs", [0, -1, True, "2"])
def test_invalid_cli_runs_is_rejected(cli_runs: object) -> None:
    with pytest.raises(ConfigError):
        resolve_experiment_settings(
            {"evaluation_mode": "quick"},
            cli_runs=cli_runs,  # type: ignore[arg-type]
            available_tasks=3,
        )


@pytest.mark.parametrize("cli_limit", [-1, True, "1"])
def test_invalid_cli_limit_is_rejected(cli_limit: object) -> None:
    with pytest.raises(ConfigError):
        resolve_experiment_settings(
            {"evaluation_mode": "quick"},
            cli_limit=cli_limit,  # type: ignore[arg-type]
            available_tasks=3,
        )


def test_cli_mode_overrides_yaml_mode_and_tracks_provenance() -> None:
    settings = resolve_experiment_settings(
        {"evaluation_mode": "full_research", "runs": 2},
        cli_mode="quick",
        available_tasks=5,
    )

    assert settings.mode is EvaluationMode.QUICK
    assert settings.mode_value == "quick"
    assert settings.mode_source is ValueSource.CLI
    assert settings.source_for("evaluation_mode") is ValueSource.CLI
    # Mode only provides defaults; explicit YAML runs still wins.
    assert settings.repetitions == 2
    assert settings.source_for("repetitions") is ValueSource.YAML
    # Quick mode's three-task default applies when no task limit is explicit.
    assert settings.requested_task_limit == 3
    assert settings.source_for("task_limit") is ValueSource.MODE_PRESET


def test_mode_source_tracks_yaml_and_legacy_default() -> None:
    yaml_settings = resolve_experiment_settings(
        {"evaluation_mode": "quick"}, available_tasks=5
    )
    assert yaml_settings.mode_source is ValueSource.YAML
    assert yaml_settings.source_for("evaluation_mode") is ValueSource.YAML

    legacy_settings = resolve_experiment_settings({}, available_tasks=5)
    assert legacy_settings.mode_source is ValueSource.LEGACY_DEFAULT
    assert (
        legacy_settings.source_for("evaluation_mode")
        is ValueSource.LEGACY_DEFAULT
    )


@pytest.mark.parametrize("raw", ["", "   ", "QUICK", "research", 3, True, {}])
def test_invalid_cli_mode_is_rejected(raw: object) -> None:
    with pytest.raises(ConfigError) as exc:
        resolve_experiment_settings(
            {},
            cli_mode=raw,  # type: ignore[arg-type]
            available_tasks=5,
        )
    assert "evaluation_mode" in str(exc.value)

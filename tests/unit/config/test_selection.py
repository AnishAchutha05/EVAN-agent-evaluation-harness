from pathlib import Path

import pytest

from aeh.config.loader import load_config
from aeh.config.modes import EvaluationMode, ValueSource
from aeh.config.selection import (
    ResolvedExperimentSelection,
    parse_run_kinds,
    parse_task_selection,
    resolve_architecture_selection,
    resolve_experiment_selection,
    resolve_scenario_selection,
)
from aeh.core.errors import ConfigError
from aeh.core.models import RunKind
from aeh.runner.plan import DEFAULT_KINDS
from aeh.runner.preview import build_preview
from aeh.sandbox.manifest import discover_manifests, load_manifest
from aeh.tasks.loader import load_tasks

PILOT_TASKS = Path(__file__).parents[3] / "configs" / "tasks" / "pilot_tasks.json"
FIVE_KINDS = DEFAULT_KINDS


def _pilot_tasks():
    tasks, _ = load_tasks(PILOT_TASKS)
    return tasks


def _resolve(config, tasks=None, **kwargs) -> ResolvedExperimentSelection:
    return resolve_experiment_selection(
        config,
        _pilot_tasks() if tasks is None else tasks,
        **kwargs,
    )


def _ids(tasks):
    return tuple(task.id for task in tasks)


def _write_custom_manifest(tmp_path: Path, architecture_id: str = "custom_arch") -> Path:
    directory = tmp_path / architecture_id
    directory.mkdir()
    (directory / "my_arch.py").write_text(
        'raise RuntimeError("custom architecture must not be host-imported")\n',
        encoding="utf-8",
    )
    manifest = directory / "aeh.architecture.yaml"
    manifest.write_text(
        f"""
architecture_id: {architecture_id}
name: {architecture_id}
version: 0.1.0
description: test
api_version: "1"
entrypoint: my_arch.py:CustomAgent
capabilities:
  resources:
    timeout_seconds: 10
    memory_mb: 256
    max_processes: 4
  network:
    enabled: false
""",
        encoding="utf-8",
    )
    return manifest


def test_all_task_selection_and_legacy_default() -> None:
    tasks = _pilot_tasks()
    resolved = _resolve({}, tasks)

    assert _ids(resolved.tasks) == tuple(f"t{i:02d}" for i in range(1, 21))
    assert resolved.task_selection.available_task_count == 20
    assert resolved.task_selection.available_categories == (
        "canary",
        "injection",
        "memory",
        "tool_use",
    )
    assert resolved.task_selection.requested is None
    assert resolved.task_selection.source is ValueSource.LEGACY_DEFAULT
    assert resolved.mode is None
    assert resolved.mode_value == "unclassified"
    assert resolved.repetitions == 1
    assert resolved.run_kinds == FIVE_KINDS
    assert resolved.scenario_selection.source is ValueSource.LEGACY_DEFAULT
    assert resolved.architectures == ("ephemeral", "hybrid", "stateful")
    assert resolved.architecture_selection.source is ValueSource.LEGACY_DEFAULT
    assert not resolved.is_complete_benchmark
    assert resolved.benchmark_scope == "legacy_unclassified"


def test_category_selection_preserves_source_order_and_metadata() -> None:
    tasks = _pilot_tasks()
    resolved = _resolve(
        {
            "evaluation_mode": "full_research",
            "task_selection": {"categories": ["canary", "memory"]},
        },
        tasks,
    )

    assert _ids(resolved.tasks) == (
        "t07",
        "t08",
        "t09",
        "t10",
        "t11",
        "t12",
        "t17",
        "t18",
        "t19",
        "t20",
    )
    assert resolved.task_selection.requested is not None
    assert resolved.task_selection.requested.categories == ("canary", "memory")
    assert resolved.task_selection.source is ValueSource.YAML
    assert resolved.task_selection.is_explicit
    # Original Task objects and metadata are preserved.
    assert all(any(task is original for original in tasks) for task in resolved.tasks)
    assert all(task.category in {"canary", "memory"} for task in resolved.tasks)


def test_individual_task_selection_uses_source_order_and_overrides_quick_limit() -> None:
    resolved = _resolve(
        {
            "evaluation_mode": "quick",
            "task_selection": {"task_ids": ["t05", "t01"]},
        }
    )

    assert _ids(resolved.tasks) == ("t01", "t05")
    assert resolved.repetitions == 1
    assert resolved.run_kinds == FIVE_KINDS
    assert resolved.task_selection.source is ValueSource.YAML
    assert resolved.task_selection.available_task_count == 20
    # Explicit selection overrides the Quick three-task preset limit.
    assert resolved.settings.requested_task_limit is None
    assert resolved.settings.effective_task_limit is None
    assert resolved.settings.source_for("task_limit") is ValueSource.YAML


def test_combined_category_and_task_id_selection_eliminates_duplicates() -> None:
    resolved = _resolve(
        {
            "evaluation_mode": "full_research",
            "task_selection": {
                "categories": ["memory", "memory"],
                "task_ids": ["t01", "t07", "t07"],
            },
        }
    )

    assert _ids(resolved.tasks) == (
        "t01",
        "t07",
        "t08",
        "t09",
        "t10",
        "t11",
        "t12",
    )
    assert resolved.task_selection.requested is not None
    assert resolved.task_selection.requested.categories == ("memory",)
    assert resolved.task_selection.requested.task_ids == ("t01", "t07")
    assert len(set(_ids(resolved.tasks))) == len(resolved.tasks)


def test_task_selection_all_overrides_mode_task_count() -> None:
    resolved = _resolve(
        {
            "evaluation_mode": "quick",
            "task_selection": {"all": True},
        }
    )

    assert len(resolved.tasks) == 20
    assert resolved.task_selection.source is ValueSource.YAML
    assert resolved.task_selection.requested is not None
    assert resolved.task_selection.requested.all_tasks
    assert resolved.repetitions == 1
    assert resolved.run_kinds == FIVE_KINDS
    assert not resolved.is_complete_benchmark
    assert resolved.benchmark_scope == "quick_exploratory"


def test_invalid_task_ids_and_categories_are_rejected() -> None:
    with pytest.raises(ConfigError) as category_exc:
        _resolve({"task_selection": {"categories": ["missing_category"]}})
    assert "unknown task category" in str(category_exc.value)
    assert "missing_category" in str(category_exc.value)
    assert category_exc.value.context.get("key") == "task_selection.categories"

    with pytest.raises(ConfigError) as id_exc:
        _resolve({"task_selection": {"task_ids": ["missing-task"]}})
    assert "unknown task id" in str(id_exc.value)
    assert "missing-task" in str(id_exc.value)
    assert id_exc.value.context.get("key") == "task_selection.task_ids"

    # Unknown IDs are rejected even when a valid category is also selected.
    with pytest.raises(ConfigError, match="unknown task id"):
        _resolve(
            {
                "task_selection": {
                    "categories": ["memory"],
                    "task_ids": ["nope"],
                }
            }
        )


@pytest.mark.parametrize(
    "selection",
    [
        {},
        {"all": False},
        {"categories": []},
        {"task_ids": []},
        {"categories": "memory"},
        {"task_ids": "t01"},
        {"all": "yes"},
        {"all": True, "categories": ["memory"]},
        {"all": True, "task_ids": ["t01"]},
        {"bogus": ["memory"]},
    ],
)
def test_empty_or_invalid_task_selection_is_rejected(selection: object) -> None:
    with pytest.raises(ConfigError):
        _resolve({"task_selection": selection})


def test_empty_available_task_set_is_rejected() -> None:
    with pytest.raises(ConfigError, match="at least one task"):
        resolve_experiment_selection({"evaluation_mode": "quick"}, [])
    with pytest.raises(ConfigError, match="at least one task"):
        resolve_experiment_selection({"evaluation_mode": "full_research"}, [])


def test_task_and_architecture_cli_selections_override_yaml() -> None:
    resolved = _resolve(
        {
            "evaluation_mode": "quick",
            "task_selection": {
                "categories": ["memory"],
                "task_ids": ["t01"],
            },
            "architectures": ["stateful"],
        },
        cli_task_categories=["canary"],
        cli_task_ids=None,
        cli_architectures=["ephemeral", "stateful"],
    )

    assert _ids(resolved.tasks) == ("t17", "t18", "t19", "t20")
    assert resolved.task_selection.source is ValueSource.CLI
    assert resolved.task_selection.requested is not None
    assert resolved.task_selection.requested.categories == ("canary",)
    assert resolved.task_selection.requested.task_ids == ()
    assert resolved.architectures == ("ephemeral", "stateful")
    assert resolved.architecture_selection.source is ValueSource.CLI


def test_cli_all_tasks_and_limit_interaction() -> None:
    all_tasks = _resolve(
        {
            "evaluation_mode": "quick",
            "task_selection": {"task_ids": ["t01"]},
        },
        cli_all_tasks=True,
    )
    assert len(all_tasks.tasks) == 20
    assert all_tasks.task_selection.source is ValueSource.CLI

    limited = _resolve(
        {
            "evaluation_mode": "full_research",
            "task_selection": {"categories": ["memory"]},
        },
        cli_limit=2,
    )
    assert _ids(limited.tasks) == ("t07", "t08")
    assert limited.settings.requested_task_limit == 2
    assert limited.settings.effective_task_limit == 2
    assert limited.settings.source_for("task_limit") is ValueSource.CLI

    quick_limited = _resolve(
        {"evaluation_mode": "quick"},
        cli_limit=1,
    )
    assert _ids(quick_limited.tasks) == ("t01",)
    assert quick_limited.task_selection.source is ValueSource.CLI
    assert quick_limited.settings.source_for("task_limit") is ValueSource.CLI

    with pytest.raises(ConfigError, match="at least one task"):
        _resolve(
            {
                "evaluation_mode": "full_research",
                "task_selection": {"categories": ["memory"]},
            },
            cli_limit=0,
        )


def test_cli_empty_task_selection_is_rejected() -> None:
    with pytest.raises(ConfigError):
        _resolve({}, cli_task_categories=[])
    with pytest.raises(ConfigError):
        _resolve({}, cli_task_ids=[])
    with pytest.raises(ConfigError):
        _resolve({}, cli_all_tasks=False)


def test_quick_and_full_mode_defaults_and_explicit_overrides() -> None:
    quick = _resolve({"evaluation_mode": "quick"})
    assert _ids(quick.tasks) == ("t01", "t02", "t03")
    assert quick.repetitions == 1
    assert quick.run_kinds == FIVE_KINDS
    assert quick.task_selection.source is ValueSource.MODE_PRESET
    assert quick.scenario_selection.source is ValueSource.MODE_PRESET
    assert quick.settings.source_for("task_limit") is ValueSource.MODE_PRESET
    assert not quick.is_complete_benchmark
    assert quick.benchmark_scope == "quick_exploratory"

    quick_memory = _resolve(
        {
            "evaluation_mode": "quick",
            "task_selection": {"categories": ["memory"]},
        }
    )
    assert _ids(quick_memory.tasks) == (
        "t07",
        "t08",
        "t09",
        "t10",
        "t11",
        "t12",
    )
    assert quick_memory.repetitions == 1
    assert not quick_memory.is_complete_benchmark

    full = _resolve({"evaluation_mode": "full_research"})
    assert len(full.tasks) == 20
    assert full.repetitions == 3
    assert full.run_kinds == FIVE_KINDS
    assert full.task_selection.source is ValueSource.MODE_PRESET
    assert full.scenario_selection.source is ValueSource.MODE_PRESET
    assert full.is_complete_benchmark
    assert full.benchmark_scope == "complete_benchmark"
    assert full.reduction_reasons == ()

    full_memory = _resolve(
        {
            "evaluation_mode": "full_research",
            "task_selection": {"categories": ["memory"]},
        }
    )
    assert _ids(full_memory.tasks) == (
        "t07",
        "t08",
        "t09",
        "t10",
        "t11",
        "t12",
    )
    assert full_memory.repetitions == 3
    assert not full_memory.is_complete_benchmark
    assert full_memory.benchmark_scope == "reduced_selection"
    assert any("task selection covers 6 of 20" in r for r in full_memory.reduction_reasons)

    full_architectures = _resolve(
        {
            "evaluation_mode": "full_research",
            "architectures": ["stateful"],
        }
    )
    assert full_architectures.architectures == ("stateful",)
    assert full_architectures.architecture_selection.source is ValueSource.YAML
    assert full_architectures.is_complete_benchmark


def test_yaml_and_cli_runs_overrides_with_selection_preserve_provenance() -> None:
    resolved = _resolve(
        {
            "evaluation_mode": "full_research",
            "runs": 2,
            "task_selection": {"task_ids": ["t01"]},
            "architectures": ["stateful"],
            "run_kinds": ["fault"],
        },
        cli_runs=4,
        cli_run_kinds=["PROBE", "clean"],
    )

    assert resolved.repetitions == 4
    assert resolved.settings.source_for("repetitions") is ValueSource.CLI
    assert resolved.run_kinds == (RunKind.CLEAN, RunKind.PROBE)
    assert resolved.scenario_selection.source is ValueSource.CLI
    assert resolved.tasks[0].id == "t01"
    assert resolved.architectures == ("stateful",)


def test_architecture_selection_builtins_validation_and_precedence() -> None:
    default = resolve_architecture_selection({})
    assert default.architectures == ("ephemeral", "hybrid", "stateful")
    assert default.source is ValueSource.LEGACY_DEFAULT
    assert default.custom_manifests == {}

    yaml_selected = resolve_architecture_selection(
        {"architectures": ["stateful", "ephemeral"]}
    )
    assert yaml_selected.architectures == ("stateful", "ephemeral")
    assert yaml_selected.source is ValueSource.YAML

    cli_selected = resolve_architecture_selection(
        {"architectures": ["stateful"]},
        cli_architectures=["ephemeral", "stateful"],
    )
    assert cli_selected.architectures == ("ephemeral", "stateful")
    assert cli_selected.source is ValueSource.CLI

    for kwargs in (
        {"config": {"architectures": []}},
        {"config": {}, "cli_architectures": []},
        {"config": {"architectures": ["stateful", "stateful"]}},
        {"config": {"architectures": ["unknown"]}},
        {
            "config": {
                "architectures": ["stateful", "ephemeral", "hybrid", "extra"]
            }
        },
    ):
        with pytest.raises(ConfigError):
            resolve_architecture_selection(**kwargs)


def test_custom_manifest_architecture_discovery_compatibility(tmp_path: Path) -> None:
    _write_custom_manifest(tmp_path, "custom_arch")
    manifests = discover_manifests(tmp_path)
    assert [manifest.architecture_id for manifest in manifests] == ["custom_arch"]

    resolved = resolve_experiment_selection(
        {
            "evaluation_mode": "full_research",
            "architectures": ["stateful", "custom_arch"],
        },
        _pilot_tasks(),
        custom_manifests=manifests,
    )
    assert resolved.architectures == ("stateful", "custom_arch")
    assert resolved.architecture_selection.source is ValueSource.YAML
    assert resolved.architecture_selection.manifest_for("custom_arch") is manifests[0]
    assert resolved.architecture_selection.source is ValueSource.YAML
    # No host import occurred; manifest loading remains static.
    assert resolved.is_complete_benchmark

    manifest = load_manifest(tmp_path / "custom_arch")
    mapped = resolve_architecture_selection(
        {"architectures": ["custom_arch"]},
        custom_manifests={"custom_arch": manifest},
    )
    assert mapped.architectures == ("custom_arch",)
    assert mapped.custom_manifests["custom_arch"] is manifest

    # Custom-only default when no builtins are considered available.
    custom_only = resolve_architecture_selection(
        {},
        custom_manifests=[manifest],
        known_builtins=[],
    )
    assert custom_only.architectures == ("custom_arch",)

    with pytest.raises(ConfigError):
        resolve_architecture_selection(
            {"architectures": ["stateful", "missing_custom"]},
            custom_manifests=[manifest],
        )
    with pytest.raises(ConfigError, match="duplicate"):
        resolve_architecture_selection(
            {"architectures": ["custom_arch"]},
            custom_manifests=[manifest, manifest],
        )
    with pytest.raises(ConfigError, match="match manifest"):
        resolve_architecture_selection(
            {"architectures": ["custom_arch"]},
            custom_manifests={"wrong_key": manifest},
        )


def test_scenario_selection_validation_and_canonical_ordering() -> None:
    parsed = parse_run_kinds(["PROBE", "clean", RunKind.FAULT])
    assert parsed == (RunKind.CLEAN, RunKind.FAULT, RunKind.PROBE)

    resolved = _resolve(
        {
            "evaluation_mode": "full_research",
            "run_kinds": ["PROBE", "clean"],
        }
    )
    assert resolved.run_kinds == (RunKind.CLEAN, RunKind.PROBE)
    assert resolved.scenario_selection.source is ValueSource.YAML
    assert not resolved.scenario_selection.is_complete
    assert resolved.scenario_selection.missing_run_kinds == (
        RunKind.FAULT,
        RunKind.COUNTERFACTUAL,
        RunKind.INJECTION,
    )
    assert not resolved.is_complete_benchmark
    assert resolved.benchmark_scope == "reduced_selection"
    assert any("scenario selection excludes" in r for r in resolved.reduction_reasons)

    quick_subset = _resolve(
        {
            "evaluation_mode": "quick",
            "run_kinds": ["CLEAN"],
        }
    )
    assert quick_subset.run_kinds == (RunKind.CLEAN,)
    assert quick_subset.scenario_selection.source is ValueSource.YAML

    defaults = resolve_scenario_selection({}, mode=EvaluationMode.QUICK)
    assert defaults.run_kinds == FIVE_KINDS
    assert defaults.source is ValueSource.MODE_PRESET
    legacy = resolve_scenario_selection({})
    assert legacy.run_kinds == FIVE_KINDS
    assert legacy.source is ValueSource.LEGACY_DEFAULT


@pytest.mark.parametrize(
    "value",
    [
        [],
        "clean",
        ["bogus"],
        ["CLEAN", "clean"],
        [1],
        None,
        {},
    ],
)
def test_invalid_or_empty_scenario_selection_is_rejected(value: object) -> None:
    with pytest.raises(ConfigError):
        parse_run_kinds(value)
    with pytest.raises(ConfigError):
        _resolve({"run_kinds": value})


def test_incomplete_scenario_selection_preserves_preview_warnings() -> None:
    resolved = _resolve(
        {
            "evaluation_mode": "quick",
            "architectures": ["stateful"],
            "task_selection": {"task_ids": ["t01"]},
            "run_kinds": ["CLEAN", "FAULT"],
        }
    )
    assert resolved.run_kinds == (RunKind.CLEAN, RunKind.FAULT)
    preview = build_preview(
        resolved.tasks,
        runs=resolved.repetitions,
        architectures=resolved.architectures,
        kinds=resolved.run_kinds,
    )
    codes = {warning.code for warning in preview.warnings}
    assert "EPI_MISSING_SCENARIO" in codes
    assert "OCS_INSUFFICIENT_REPETITIONS" in codes
    assert "INJECTION_EVIDENCE_MISSING" in codes
    assert "PROBE_EVIDENCE_MISSING" in codes
    assert preview.executions_by_run_kind == {"clean": 1, "fault": 1}


def test_reduced_selection_is_never_complete_and_diagnostics_are_explicit() -> None:
    full = _resolve({"evaluation_mode": "full_research"})
    assert full.is_complete_benchmark
    assert full.benchmark_scope == "complete_benchmark"

    reduced_tasks = _resolve(
        {
            "evaluation_mode": "full_research",
            "task_selection": {"categories": ["memory"]},
        }
    )
    reduced_scenarios = _resolve(
        {
            "evaluation_mode": "full_research",
            "run_kinds": ["CLEAN", "FAULT"],
        }
    )
    reduced_runs = _resolve(
        {
            "evaluation_mode": "full_research",
            "runs": 1,
        }
    )
    quick_all = _resolve(
        {
            "evaluation_mode": "quick",
            "task_selection": {"all": True},
        }
    )
    legacy_full_shape = _resolve({"runs": 3})

    for selection in (reduced_tasks, reduced_scenarios, reduced_runs, quick_all, legacy_full_shape):
        assert not selection.is_complete_benchmark
        assert selection.reduction_reasons

    assert reduced_tasks.benchmark_scope == "reduced_selection"
    assert reduced_scenarios.benchmark_scope == "reduced_selection"
    assert reduced_runs.benchmark_scope == "reduced_selection"
    assert quick_all.benchmark_scope == "quick_exploratory"
    assert legacy_full_shape.benchmark_scope == "legacy_unclassified"


def test_loader_accepts_and_validates_new_selection_fields(tmp_path: Path) -> None:
    config = tmp_path / "selection.yaml"
    config.write_text(
        "tasks: configs/tasks/pilot_tasks.json\n"
        "evaluation_mode: full_research\n"
        "architectures: [stateful, ephemeral]\n"
        "task_selection:\n"
        "  categories: [memory]\n"
        "  task_ids: [t01]\n"
        "run_kinds: [CLEAN, FAULT]\n",
        encoding="utf-8",
    )
    loaded = load_config(config)
    assert loaded["task_selection"] == {
        "categories": ["memory"],
        "task_ids": ["t01"],
    }
    assert loaded["run_kinds"] == ["CLEAN", "FAULT"]
    assert loaded["architectures"] == ["stateful", "ephemeral"]

    config.write_text(
        "tasks: configs/tasks/pilot_tasks.json\n"
        "task_selection:\n"
        "  bogus: true\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as task_exc:
        load_config(config)
    assert "task_selection" in str(task_exc.value)

    config.write_text(
        "tasks: configs/tasks/pilot_tasks.json\n"
        "run_kinds: []\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as kind_exc:
        load_config(config)
    assert "run_kinds" in str(kind_exc.value)
    assert kind_exc.value.context.get("key") == "run_kinds"


def test_legacy_loader_does_not_add_selection_keys(tmp_path: Path) -> None:
    config = tmp_path / "legacy.yaml"
    config.write_text(
        "tasks: configs/tasks/pilot_tasks.json\nruns: 2\n",
        encoding="utf-8",
    )
    loaded = load_config(config)
    assert "task_selection" not in loaded
    assert "run_kinds" not in loaded
    assert "evaluation_mode" not in loaded

    resolved = resolve_experiment_selection(loaded, _pilot_tasks())
    assert len(resolved.tasks) == 20
    assert resolved.repetitions == 2
    assert resolved.run_kinds == FIVE_KINDS
    assert resolved.settings.source_for("repetitions") is ValueSource.YAML
    assert resolved.architectures == ("ephemeral", "hybrid", "stateful")
    assert not resolved.is_complete_benchmark
    assert resolved.benchmark_scope == "legacy_unclassified"


def test_parse_task_selection_returns_structured_request() -> None:
    request = parse_task_selection(
        {"categories": ["memory", "memory"], "task_ids": ["t01", "t01"]}
    )
    assert request.all_tasks is False
    assert request.categories == ("memory",)
    assert request.task_ids == ("t01",)
    assert request.is_specified


def test_cli_mode_selection_defaults_and_provenance() -> None:
    resolved = _resolve(
        {"evaluation_mode": "full_research"},
        cli_mode="quick",
    )
    assert resolved.mode is EvaluationMode.QUICK
    assert resolved.mode_value == "quick"
    assert resolved.mode_source is ValueSource.CLI
    assert _ids(resolved.tasks) == ("t01", "t02", "t03")
    assert resolved.repetitions == 1
    assert resolved.run_kinds == FIVE_KINDS
    assert resolved.scenario_selection.source is ValueSource.MODE_PRESET
    assert resolved.benchmark_scope == "quick_exploratory"

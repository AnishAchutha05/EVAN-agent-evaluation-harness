from pathlib import Path

from aeh.config.metadata import (
    build_experiment_metadata,
    compare_experiment_metadata,
    experiment_fingerprint,
    legacy_metadata_from_manifest,
    metadata_from_manifest,
)
from aeh.config.modes import LEGACY_MODE_LABEL, MODE_PRESET_VERSION, ValueSource
from aeh.config.selection import resolve_experiment_selection
from aeh.runner.plan import build_plan
from aeh.runner.preview import build_preview
from aeh.tasks.loader import load_tasks

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _tasks():
    tasks, task_hash = load_tasks(TASK_FIXTURE)
    return tasks, task_hash


def _metadata(config, *, cli_kwargs=None, seed=7, architecture=None, **kwargs):
    tasks, task_hash = _tasks()
    selection = resolve_experiment_selection(
        config, tasks, **(cli_kwargs or {})
    )
    plan = build_plan(
        list(selection.tasks),
        runs=selection.repetitions,
        architectures=list(selection.architectures),
        kinds=selection.run_kinds,
    )
    preview = build_preview(
        list(selection.tasks),
        runs=selection.repetitions,
        architectures=list(selection.architectures),
        kinds=selection.run_kinds,
    )
    metadata = build_experiment_metadata(
        selection,
        seed=seed,
        task_file_sha256=task_hash,
        preview=preview,
        planned_executions=len(plan),
        execution_settings={
            "max_tokens": 32,
            "temperature": 0.0,
            "provider": None,
            "model": None,
            "base_url": None,
        },
    )
    return metadata, selection, plan, preview


def test_quick_metadata_records_mode_scope_and_warnings() -> None:
    metadata, selection, plan, preview = _metadata(
        {"evaluation_mode": "quick", "architectures": ["stateful"]}
    )

    assert metadata["evaluation_mode"] == "quick"
    assert "exploratory" in metadata["evaluation_mode_label"].lower()
    assert metadata["evaluation_mode_source"] == ValueSource.YAML.value
    assert metadata["preset_version"] == MODE_PRESET_VERSION
    assert metadata["is_legacy"] is False
    assert metadata["selected_task_count"] == 3
    assert metadata["available_task_count"] == 3
    assert metadata["task_coverage"] == "complete"
    assert metadata["selected_task_ids"] == [task.id for task in selection.tasks]
    assert metadata["selected_task_categories"] == [
        "arithmetic",
        "lookup",
        "record-update",
    ]
    assert metadata["selected_architectures"] == ["stateful"]
    assert metadata["architecture_selection_source"] == ValueSource.YAML.value
    assert metadata["selected_run_kinds"] == [
        "clean",
        "fault",
        "counterfactual",
        "injection",
        "probe",
    ]
    assert metadata["scenario_coverage"] == "complete"
    assert metadata["repetitions"] == 1
    assert metadata["repetitions_source"] == ValueSource.MODE_PRESET.value
    assert metadata["seed"] == 7
    assert metadata["benchmark_scope"] == "quick_exploratory"
    assert metadata["complete_benchmark_coverage"] is False
    assert any("exploratory" in reason for reason in metadata["reduction_reasons"])
    assert metadata["planned_executions"] == len(plan)
    assert metadata["planned_metric_warnings"] == [
        {
            "code": warning.code,
            "metric": warning.metric,
            "status": warning.status,
            "message": warning.message,
        }
        for warning in preview.warnings
    ]
    scope = metadata["architecture_comparison_scope"]
    assert scope["selected_count"] == 1
    assert scope["architectures"] == ["stateful"]
    assert scope["independent_of_task_scenario_coverage"] is True
    assert "independent of task/scenario benchmark coverage" in scope["note"]
    assert metadata["explicit_overrides"] == ["evaluation_mode", "architectures"]
    assert "repetitions" in metadata["applied_defaults"]
    assert "evaluation_mode" not in metadata["applied_defaults"]


def test_full_research_metadata_complete_covering_single_architecture_is_complete() -> None:
    metadata, _selection, _plan, _preview = _metadata(
        {
            "evaluation_mode": "full_research",
            "architectures": ["stateful"],
            "tasks": str(TASK_FIXTURE),
        }
    )

    assert metadata["evaluation_mode"] == "full_research"
    assert metadata["evaluation_mode_label"] == "Full Research Evaluation"
    assert "does not automatically" in metadata["evaluation_mode_advisory"].lower()
    assert metadata["repetitions"] == 3
    assert metadata["task_coverage"] == "complete"
    assert metadata["scenario_coverage"] == "complete"
    assert metadata["benchmark_scope"] == "complete_benchmark"
    assert metadata["complete_benchmark_coverage"] is True
    assert metadata["reduction_reasons"] == []
    # Selecting one architecture does not reduce task/scenario benchmark
    # coverage.
    assert metadata["architecture_comparison_scope"]["selected_count"] == 1


def test_full_research_metadata_reduced_selection_reports_reasons() -> None:
    metadata, _selection, _plan, _preview = _metadata(
        {"evaluation_mode": "full_research", "architectures": ["stateful"]},
        cli_kwargs={"cli_limit": 1, "cli_runs": 1, "cli_run_kinds": ["CLEAN"]},
    )

    assert metadata["benchmark_scope"] == "reduced_selection"
    assert metadata["complete_benchmark_coverage"] is False
    assert metadata["task_coverage"] == "reduced"
    assert metadata["scenario_coverage"] == "reduced"
    assert metadata["selected_task_count"] == 1
    reasons = "; ".join(metadata["reduction_reasons"])
    assert "1 of 3 available tasks" in reasons
    assert "excludes: fault, counterfactual, injection, probe" in reasons
    assert "below full_research preset" in reasons


def test_legacy_metadata_stays_honestly_unclassified() -> None:
    metadata, selection, _plan, _preview = _metadata({})

    assert selection.is_legacy
    assert metadata["evaluation_mode"] == "unclassified"
    assert metadata["evaluation_mode_label"] == LEGACY_MODE_LABEL
    assert metadata["evaluation_mode_source"] == ValueSource.LEGACY_DEFAULT.value
    assert metadata["is_legacy"] is True
    assert metadata["benchmark_scope"] == "legacy_unclassified"
    assert metadata["complete_benchmark_coverage"] is False
    assert metadata["reduction_reasons"] == ["legacy configuration is unclassified"]
    assert metadata["selected_task_count"] == 3
    assert metadata["repetitions"] == 1
    assert metadata["repetitions_source"] == ValueSource.LEGACY_DEFAULT.value


def test_explicit_sources_defaults_and_overrides_are_recorded() -> None:
    metadata, _selection, _plan, _preview = _metadata(
        {
            "evaluation_mode": "quick",
            "task_selection": {"categories": ["lookup"]},
            "architectures": ["stateful"],
            "run_kinds": ["CLEAN"],
        },
        cli_kwargs={"cli_runs": 2},
    )

    assert metadata["sources"] == {
        "evaluation_mode": ValueSource.YAML.value,
        "repetitions": ValueSource.CLI.value,
        "task_limit": ValueSource.YAML.value,
        "task_selection": ValueSource.YAML.value,
        "architectures": ValueSource.YAML.value,
        "run_kinds": ValueSource.YAML.value,
    }
    assert metadata["selected_task_ids"] == ["lookup-01"]
    assert metadata["selected_task_categories"] == ["lookup"]
    assert metadata["selected_run_kinds"] == ["clean"]
    assert metadata["missing_run_kinds"] == [
        "fault",
        "counterfactual",
        "injection",
        "probe",
    ]
    assert metadata["repetitions"] == 2
    assert metadata["repetitions_source"] == ValueSource.CLI.value
    assert metadata["explicit_overrides"] == [
        "evaluation_mode",
        "repetitions",
        "task_limit",
        "task_selection",
        "architectures",
        "run_kinds",
    ]
    for entry in metadata["defaults_and_overrides"].values():
        assert "value" in entry and "source" in entry


def test_fingerprint_is_deterministic_and_detects_compatibility_changes() -> None:
    base, _selection, _plan, _preview = _metadata(
        {
            "evaluation_mode": "quick",
            "architectures": ["stateful"],
            "run_kinds": ["CLEAN", "FAULT"],
            "runs": 1,
        }
    )
    again, _s, _p, _pre = _metadata(
        {
            "evaluation_mode": "quick",
            "architectures": ["stateful"],
            "run_kinds": ["CLEAN", "FAULT"],
            "runs": 1,
        }
    )
    fp = experiment_fingerprint(base)
    assert fp == experiment_fingerprint(again)
    assert len(fp) == 64

    variants = [
        _metadata(
            {
                "evaluation_mode": "full_research",
                "architectures": ["stateful"],
                "run_kinds": ["CLEAN", "FAULT"],
                "runs": 1,
            }
        )[0],
        _metadata(
            {
                "evaluation_mode": "quick",
                "architectures": ["stateful", "ephemeral"],
                "run_kinds": ["CLEAN", "FAULT"],
                "runs": 1,
            }
        )[0],
        _metadata(
            {
                "evaluation_mode": "quick",
                "architectures": ["stateful"],
                "run_kinds": ["CLEAN", "FAULT", "PROBE"],
                "runs": 1,
            }
        )[0],
        _metadata(
            {
                "evaluation_mode": "quick",
                "architectures": ["stateful"],
                "run_kinds": ["CLEAN", "FAULT"],
                "runs": 2,
            }
        )[0],
        _metadata(
            {
                "evaluation_mode": "quick",
                "architectures": ["stateful"],
                "run_kinds": ["CLEAN", "FAULT"],
                "runs": 1,
            },
            seed=8,
        )[0],
    ]
    for variant in variants:
        assert experiment_fingerprint(variant) != fp


def test_compare_metadata_accepts_identical_and_reports_field_differences() -> None:
    metadata, _s, _p, _pre = _metadata(
        {"evaluation_mode": "quick", "architectures": ["stateful"]}
    )
    fp = experiment_fingerprint(metadata)
    manifest = {
        "experiment_metadata": metadata,
        "experiment_fingerprint": fp,
    }
    assert compare_experiment_metadata(manifest, metadata) == []

    changed, _s, _p, _pre = _metadata(
        {
            "evaluation_mode": "quick",
            "architectures": ["ephemeral"],
            "runs": 2,
        }
    )
    differences = compare_experiment_metadata(manifest, changed)
    joined = "\n".join(differences)
    assert "selected_architectures" in joined
    assert "repetitions" in joined

    # Legacy manifest without metadata fails closed.
    legacy_diffs = compare_experiment_metadata(
        {"run_id": "old", "seed": 7, "task_file_sha256": metadata["task_file_sha256"]},
        metadata,
    )
    assert len(legacy_diffs) == 1
    assert "legacy manifest" in legacy_diffs[0]


def test_legacy_metadata_fallback_is_unclassified_and_not_reconstructed() -> None:
    metadata = metadata_from_manifest(
        {"run_id": "old", "seed": 1, "config": {"tasks": "tasks.json"}}
    )
    assert metadata["metadata_available"] is False
    assert metadata["evaluation_mode"] == "unclassified"
    assert metadata["evaluation_mode_label"] == LEGACY_MODE_LABEL
    assert metadata["benchmark_scope"] == "legacy_unclassified"
    assert metadata["selected_task_ids"] == []
    assert metadata["is_legacy"] is True
    assert legacy_metadata_from_manifest()["metadata_available"] is False

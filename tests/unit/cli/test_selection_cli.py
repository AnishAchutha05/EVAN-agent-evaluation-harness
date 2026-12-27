"""CLI integration tests for Phase 2 Stage 3 selection wiring."""

from __future__ import annotations

import json
import re
from pathlib import Path

from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.core.models import RunKind
from aeh.runner.plan import build_plan
from aeh.tasks.loader import load_tasks

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
PILOT_TASKS = Path(__file__).parents[3] / "configs" / "tasks" / "pilot_tasks.json"


def _dry_run_field(stdout: str, field: str) -> str:
    match = re.search(rf"│\s*{re.escape(field)}\s*│\s*([^│]*?)\s*│", stdout)
    assert match is not None, f"missing dry-run field {field!r} in:\n{stdout}"
    return match.group(1).strip()


def _write_config(
    tmp_path: Path,
    *,
    extra: str = "",
    tasks: Path = TASK_FIXTURE,
    results_root: Path | None = None,
    include_runs: bool = True,
) -> Path:
    config = tmp_path / "config.yaml"
    root = results_root or (tmp_path / "results")
    lines = [
        "seed: 0",
        "architectures: [stateful]",
        f"tasks: {tasks}",
        "max_tokens: 32",
        "temperature: 0.0",
        f"results_root: {root}",
    ]
    if include_runs:
        lines.append("runs: 1")
    lines.append(extra)
    config.write_text("\n".join(lines), encoding="utf-8")
    return config


def _invoke_dry_run(config: Path, *args: str):
    return runner.invoke(app, ["run", "--config", str(config), "--dry-run", *args])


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


def test_yaml_task_selection_drives_dry_run_preview(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path,
        extra=(
            "runs: 2\n"
            "evaluation_mode: full_research\n"
            "task_selection:\n"
            "  categories: [lookup]\n"
            "  task_ids: [arithmetic-01]\n"
            "run_kinds: [CLEAN, FAULT]\n"
        ),
        results_root=results_root,
    )
    result = _invoke_dry_run(config)
    assert result.exit_code == 0, result.stdout
    out = result.stdout

    assert _dry_run_field(out, "evaluation_mode") == "full_research"
    assert _dry_run_field(out, "evaluation_mode_source") == "yaml"
    assert _dry_run_field(out, "runs_per_task_source") == "yaml"
    assert _dry_run_field(out, "runs_per_task") == "2"
    assert _dry_run_field(out, "task_selection_source") == "yaml"
    assert _dry_run_field(out, "task_coverage") == "reduced (2/3)"
    # Source task order is preserved even though task_ids were listed first.
    assert _dry_run_field(out, "task_ids") == "arithmetic-01, lookup-01"
    assert _dry_run_field(out, "scenario_selection_source") == "yaml"
    assert _dry_run_field(out, "kinds") == "clean, fault"
    assert _dry_run_field(out, "scenario_coverage") == "reduced (2/5)"
    assert (
        _dry_run_field(out, "missing_run_kinds")
        == "counterfactual, injection, probe"
    )
    assert _dry_run_field(out, "benchmark_scope") == "reduced_selection"
    assert _dry_run_field(out, "complete_benchmark_coverage") == "no"
    # 2 tasks * 2 runs * 2 kinds * 1 architecture.
    assert _dry_run_field(out, "total_executions") == "8"
    assert _dry_run_field(out, "executions.task.arithmetic-01") == "4"
    assert _dry_run_field(out, "executions.task.lookup-01") == "4"
    assert _dry_run_field(out, "executions.kind.clean") == "4"
    assert _dry_run_field(out, "executions.kind.fault") == "4"
    assert "EPI_MISSING_SCENARIO" in out
    assert "INJECTION_EVIDENCE_MISSING" in out
    assert "PROBE_EVIDENCE_MISSING" in out
    assert not results_root.exists()


def test_cli_category_selection(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _invoke_dry_run(config, "--task-category", "lookup")
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "task_selection_source") == "cli"
    assert _dry_run_field(out, "task_coverage") == "reduced (1/3)"
    assert _dry_run_field(out, "tasks") == "1"
    assert _dry_run_field(out, "task_ids") == "lookup-01"
    assert _dry_run_field(out, "total_executions") == "5"


def test_cli_repeatable_categories_and_individual_task_ids(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    category_result = _invoke_dry_run(
        config, "--task-category", "lookup", "--task-category", "arithmetic"
    )
    assert category_result.exit_code == 0, category_result.stdout
    assert (
        _dry_run_field(category_result.stdout, "task_ids")
        == "arithmetic-01, lookup-01"
    )

    id_result = _invoke_dry_run(
        config, "--task-id", "lookup-01", "--task-id", "arithmetic-01"
    )
    assert id_result.exit_code == 0, id_result.stdout
    out = id_result.stdout
    assert _dry_run_field(out, "task_selection_source") == "cli"
    assert _dry_run_field(out, "tasks") == "2"
    assert _dry_run_field(out, "task_ids") == "arithmetic-01, lookup-01"
    assert _dry_run_field(out, "total_executions") == "10"


def test_cli_combined_category_and_id_selection_eliminates_duplicates(
    tmp_path: Path,
) -> None:
    config = _write_config(tmp_path)
    result = _invoke_dry_run(
        config,
        "--task-category",
        "lookup",
        "--task-id",
        "lookup-01",
        "--task-id",
        "arithmetic-01",
    )
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "tasks") == "2"
    assert _dry_run_field(out, "task_ids") == "arithmetic-01, lookup-01"
    assert _dry_run_field(out, "task_coverage") == "reduced (2/3)"
    assert _dry_run_field(out, "total_executions") == "10"


def test_cli_limit_caps_explicit_task_selection(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _invoke_dry_run(
        config,
        "--task-category",
        "lookup",
        "--task-id",
        "arithmetic-01",
        "--limit",
        "1",
    )
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "task_selection_source") == "cli"
    assert _dry_run_field(out, "task_limit_requested") == "1"
    assert _dry_run_field(out, "task_limit_effective") == "1"
    assert _dry_run_field(out, "task_limit_source") == "cli"
    assert _dry_run_field(out, "tasks") == "1"
    assert _dry_run_field(out, "task_ids") == "arithmetic-01"
    assert _dry_run_field(out, "total_executions") == "5"


def test_cli_architecture_selection_and_custom_manifest(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _invoke_dry_run(config, "--only", "hybrid,stateful")
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "architectures") == "hybrid, stateful"
    assert _dry_run_field(out, "architecture_selection_source") == "cli"
    # 3 tasks * 1 run * 5 kinds * 2 architectures.
    assert _dry_run_field(out, "total_executions") == "30"
    flattened = " ".join(out.replace("│", " ").split())
    assert "independent of task/scenario benchmark coverage" in flattened

    custom_config = tmp_path / "custom.yaml"
    results_root = tmp_path / "custom_results"
    custom_config.write_text(
        "\n".join(
            [
                "seed: 0",
                "runs: 1",
                f"tasks: {TASK_FIXTURE}",
                f"results_root: {results_root}",
            ]
        ),
        encoding="utf-8",
    )
    manifest = _write_custom_manifest(tmp_path, "custom_arch")
    custom_result = _invoke_dry_run(
        custom_config,
        "--custom-arch",
        str(manifest),
        "--only",
        "custom_arch,stateful",
    )
    assert custom_result.exit_code == 0, custom_result.stdout
    assert (
        _dry_run_field(custom_result.stdout, "architectures")
        == "custom_arch, stateful"
    )
    assert "Discovered custom architecture manifest: custom_arch" in custom_result.stdout
    assert not results_root.exists()

    # Existing manifest-discovery fallback still selects the discovered custom
    # architecture when no explicit --only/YAML architectures are provided.
    fallback_result = _invoke_dry_run(custom_config, "--custom-arch", str(manifest))
    assert fallback_result.exit_code == 0, fallback_result.stdout
    assert _dry_run_field(fallback_result.stdout, "architectures") == "custom_arch"
    assert not results_root.exists()


def test_cli_run_kind_selection_and_warnings(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _invoke_dry_run(
        config, "--run-kind", "PROBE", "--run-kind", "CLEAN", "--runs", "1"
    )
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "scenario_selection_source") == "cli"
    assert _dry_run_field(out, "kinds") == "clean, probe"
    assert _dry_run_field(out, "scenario_coverage") == "reduced (2/5)"
    assert (
        _dry_run_field(out, "missing_run_kinds")
        == "fault, counterfactual, injection"
    )
    # 3 tasks * 1 run * 2 kinds * 1 architecture.
    assert _dry_run_field(out, "total_executions") == "6"
    assert "EPI_MISSING_SCENARIO" in out
    assert "OCS_INSUFFICIENT_REPETITIONS" in out
    assert "INJECTION_EVIDENCE_MISSING" in out


def test_cli_mode_overrides_yaml_mode_and_uses_preset_defaults(
    tmp_path: Path,
) -> None:
    config = _write_config(
        tmp_path,
        extra="evaluation_mode: full_research",
        include_runs=False,
    )
    yaml_result = _invoke_dry_run(config)
    assert yaml_result.exit_code == 0, yaml_result.stdout
    yaml_out = yaml_result.stdout
    assert _dry_run_field(yaml_out, "evaluation_mode") == "full_research"
    assert _dry_run_field(yaml_out, "evaluation_mode_source") == "yaml"
    assert _dry_run_field(yaml_out, "runs_per_task_source") == "mode_preset"
    assert _dry_run_field(yaml_out, "runs_per_task") == "3"
    assert _dry_run_field(yaml_out, "total_executions") == "45"
    assert _dry_run_field(yaml_out, "benchmark_scope") == "complete_benchmark"
    assert _dry_run_field(yaml_out, "complete_benchmark_coverage") == "yes"
    assert _dry_run_field(yaml_out, "reduction_reasons") == "none"

    cli_result = _invoke_dry_run(config, "--mode", "quick")
    assert cli_result.exit_code == 0, cli_result.stdout
    cli_out = cli_result.stdout
    assert _dry_run_field(cli_out, "evaluation_mode") == "quick"
    assert _dry_run_field(cli_out, "evaluation_mode_source") == "cli"
    assert "exploratory" in _dry_run_field(cli_out, "evaluation_mode_label").lower()
    assert _dry_run_field(cli_out, "runs_per_task_source") == "mode_preset"
    assert _dry_run_field(cli_out, "runs_per_task") == "1"
    assert _dry_run_field(cli_out, "total_executions") == "15"
    assert _dry_run_field(cli_out, "benchmark_scope") == "quick_exploratory"
    assert _dry_run_field(cli_out, "complete_benchmark_coverage") == "no"

    legacy_config = tmp_path / "legacy_mode.yaml"
    legacy_config.write_text(
        "\n".join(
            [
                "seed: 0",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                f"results_root: {tmp_path / 'legacy_results'}",
            ]
        ),
        encoding="utf-8",
    )
    legacy_result = _invoke_dry_run(legacy_config, "--mode", "full_research")
    assert legacy_result.exit_code == 0, legacy_result.stdout
    legacy_out = legacy_result.stdout
    assert _dry_run_field(legacy_out, "evaluation_mode") == "full_research"
    assert _dry_run_field(legacy_out, "evaluation_mode_source") == "cli"
    assert _dry_run_field(legacy_out, "runs_per_task_source") == "mode_preset"
    assert _dry_run_field(legacy_out, "runs_per_task") == "3"
    assert _dry_run_field(legacy_out, "total_executions") == "45"
    assert _dry_run_field(legacy_out, "benchmark_scope") == "complete_benchmark"


def test_cli_all_tasks_override_quick_mode_with_pilot_categories(
    tmp_path: Path,
) -> None:
    config = _write_config(tmp_path, tasks=PILOT_TASKS)
    default_quick = _invoke_dry_run(config, "--mode", "quick")
    assert default_quick.exit_code == 0, default_quick.stdout
    assert _dry_run_field(default_quick.stdout, "task_limit_requested") == "3"
    assert _dry_run_field(default_quick.stdout, "tasks") == "3"
    assert _dry_run_field(default_quick.stdout, "total_executions") == "15"

    all_tasks = _invoke_dry_run(config, "--mode", "quick", "--all-tasks")
    assert all_tasks.exit_code == 0, all_tasks.stdout
    all_out = all_tasks.stdout
    assert _dry_run_field(all_out, "task_selection_source") == "cli"
    assert _dry_run_field(all_out, "task_coverage") == "complete (20/20)"
    assert _dry_run_field(all_out, "tasks") == "20"
    assert _dry_run_field(all_out, "task_limit_effective") == "all"
    assert _dry_run_field(all_out, "total_executions") == "100"
    assert _dry_run_field(all_out, "benchmark_scope") == "quick_exploratory"
    assert _dry_run_field(all_out, "complete_benchmark_coverage") == "no"

    memory = _invoke_dry_run(config, "--task-category", "memory")
    assert memory.exit_code == 0, memory.stdout
    memory_out = memory.stdout
    assert _dry_run_field(memory_out, "task_coverage") == "reduced (6/20)"
    assert _dry_run_field(memory_out, "tasks") == "6"
    assert _dry_run_field(memory_out, "total_executions") == "30"


def test_cli_legacy_configuration_remains_compatible_and_unclassified(
    tmp_path: Path,
) -> None:
    config = _write_config(tmp_path, extra="runs: 2")
    result = _invoke_dry_run(config)
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "evaluation_mode") == "unclassified"
    assert _dry_run_field(out, "evaluation_mode_source") == "legacy_default"
    assert _dry_run_field(out, "runs_per_task_source") == "yaml"
    assert _dry_run_field(out, "runs_per_task") == "2"
    assert _dry_run_field(out, "task_coverage") == "complete (3/3)"
    assert _dry_run_field(out, "scenario_coverage") == "complete (5/5)"
    assert _dry_run_field(out, "benchmark_scope") == "legacy_unclassified"
    assert _dry_run_field(out, "complete_benchmark_coverage") == "no"
    assert _dry_run_field(out, "tasks") == "3"
    assert _dry_run_field(out, "total_executions") == "30"


def test_cli_invalid_and_empty_selections_are_rejected(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    invalid_cases = [
        ("--task-category", "missing"),
        ("--task-id", "missing-task"),
        ("--task-category", ""),
        ("--run-kind", ""),
        ("--run-kind", "BOGUS"),
        ("--run-kind", "CLEAN", "--run-kind", "clean"),
        ("--only", ""),
        ("--only", "missing_arch"),
        ("--only", "stateful,stateful"),
        ("--only", "stateful,ephemeral,hybrid,extra"),
        ("--all-tasks", "--task-id", "arithmetic-01"),
        ("--mode", "research"),
        ("--limit", "0"),
    ]
    for args in invalid_cases:
        result = _invoke_dry_run(config, *args)
        assert result.exit_code == 1, (args, result.stdout)
        output = result.stdout + (result.stderr or "")
        assert "Config error" in output, (args, output)

    unknown_yaml = _write_config(
        tmp_path,
        extra="task_selection:\n  categories: [does-not-exist]",
    )
    yaml_result = _invoke_dry_run(unknown_yaml)
    assert yaml_result.exit_code == 1
    yaml_output = yaml_result.stdout + (yaml_result.stderr or "")
    assert "Config error" in yaml_output
    assert "unknown task category" in yaml_output

    empty_yaml = _write_config(
        tmp_path,
        extra="run_kinds: []",
    )
    empty_result = _invoke_dry_run(empty_yaml)
    assert empty_result.exit_code == 1
    assert "Config error" in (
        empty_result.stdout + (empty_result.stderr or "")
    )


def test_preview_matches_actual_plan_and_execution_uses_same_selection(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    selection_args = [
        "--mode",
        "quick",
        "--task-category",
        "lookup",
        "--task-id",
        "arithmetic-01",
        "--run-kind",
        "CLEAN",
        "--run-kind",
        "FAULT",
        "--runs",
        "2",
        "--only",
        "stateful",
    ]

    # Build the same resolved plan independently to cross-check preview counts.
    tasks, _ = load_tasks(TASK_FIXTURE)
    selected_tasks = [task for task in tasks if task.id in {"arithmetic-01", "lookup-01"}]
    expected_plan = build_plan(
        selected_tasks,
        runs=2,
        architectures=["stateful"],
        kinds=[RunKind.CLEAN, RunKind.FAULT],
    )
    assert len(expected_plan) == 8

    dry_run = _invoke_dry_run(config, *selection_args)
    assert dry_run.exit_code == 0, dry_run.stdout
    dry_out = dry_run.stdout
    assert _dry_run_field(dry_out, "tasks") == "2"
    assert _dry_run_field(dry_out, "task_ids") == "arithmetic-01, lookup-01"
    assert _dry_run_field(dry_out, "architectures") == "stateful"
    assert _dry_run_field(dry_out, "kinds") == "clean, fault"
    assert _dry_run_field(dry_out, "runs_per_task") == "2"
    assert _dry_run_field(dry_out, "total_executions") == str(len(expected_plan))
    assert _dry_run_field(dry_out, "benchmark_scope") == "quick_exploratory"
    assert not results_root.exists()

    # Actual execution via the existing orchestration path, using a local port.
    run_result = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            "tests.support.dummy_port:DummyPort",
            "--run-id",
            "selection-match",
            *selection_args,
        ],
    )
    assert run_result.exit_code == 0, run_result.stdout
    run_out = run_result.stdout
    assert "Run kinds: clean, fault" in run_out
    assert "Total executions: 8 (model calls will be made)" in run_out
    assert "│ planned               │ 8" in run_out
    assert "│ completed             │ 8" in run_out

    trace_paths = sorted(
        (results_root / "selection-match" / "traces").rglob("run*.json")
    )
    assert len(trace_paths) == len(expected_plan) == 8
    payloads = [
        json.loads(path.read_text(encoding="utf-8")) for path in trace_paths
    ]
    assert {(data["task_id"], data["architecture"], data["run_idx"], data["run_kind"]) for data in payloads} == {
        (spec.task.id, spec.architecture, spec.run_idx, spec.run_kind.value)
        for spec in expected_plan
    }
    assert {data["task_id"] for data in payloads} == {
        "arithmetic-01",
        "lookup-01",
    }
    assert {data["run_kind"] for data in payloads} == {"clean", "fault"}
    assert {data["architecture"] for data in payloads} == {"stateful"}
    assert {data["run_idx"] for data in payloads} == {0, 1}

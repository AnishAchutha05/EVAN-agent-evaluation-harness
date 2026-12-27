import json
from pathlib import Path

from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.config.metadata import experiment_fingerprint

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"


def _write_config(
    tmp_path: Path,
    *,
    name: str = "config.yaml",
    seed: int = 0,
    architectures: str = "[stateful]",
    extra: str = "",
    results_root: Path | None = None,
) -> Path:
    config = tmp_path / name
    root = results_root or (tmp_path / "results")
    config.write_text(
        "\n".join(
            [
                f"seed: {seed}",
                f"architectures: {architectures}",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 64",
                "temperature: 0.0",
                f"results_root: {root}",
                extra,
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run(config: Path, run_id: str, *args: str):
    return runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            DUMMY_PORT,
            "--run-id",
            run_id,
            *args,
        ],
    )


def _trace_files(results_root: Path, run_id: str) -> list[Path]:
    return sorted((results_root / run_id / "traces").rglob("run*.json"))


def test_manifest_persists_resolved_metadata_additively_and_matches_plan(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path,
        extra=(
            "runs: 2\n"
            "evaluation_mode: quick\n"
            "task_selection:\n"
            "  categories: [lookup]\n"
            "architectures: [stateful]\n"
            "run_kinds: [CLEAN, FAULT]\n"
        ),
        results_root=results_root,
    )

    result = _run(config, "metadata-run")
    assert result.exit_code == 0, result.stdout

    run_dir = results_root / "metadata-run"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    # Existing manifest fields are preserved.
    assert manifest["run_id"] == "metadata-run"
    assert manifest["seed"] == 0
    assert manifest["task_file_sha256"]
    assert manifest["config"]["evaluation_mode"] == "quick"
    assert "provider" in manifest and "model" in manifest and "base_url" in manifest

    metadata = manifest["experiment_metadata"]
    assert metadata["evaluation_mode"] == "quick"
    assert "exploratory" in metadata["evaluation_mode_label"].lower()
    assert metadata["evaluation_mode_source"] == "yaml"
    assert metadata["preset_version"]
    assert metadata["is_legacy"] is False
    assert metadata["selected_task_ids"] == ["lookup-01"]
    assert metadata["selected_task_categories"] == ["lookup"]
    assert metadata["selected_task_count"] == 1
    assert metadata["available_task_count"] == 3
    assert metadata["task_coverage"] == "reduced"
    assert metadata["selected_architectures"] == ["stateful"]
    assert metadata["architecture_selection_source"] == "yaml"
    scope = metadata["architecture_comparison_scope"]
    assert scope["selected_count"] == 1
    assert scope["independent_of_task_scenario_coverage"] is True
    assert metadata["selected_run_kinds"] == ["clean", "fault"]
    assert metadata["scenario_coverage"] == "reduced"
    assert metadata["missing_run_kinds"] == [
        "counterfactual",
        "injection",
        "probe",
    ]
    assert metadata["repetitions"] == 2
    assert metadata["seed"] == 0
    assert metadata["execution_settings"]["max_tokens"] == 64
    assert metadata["execution_settings"]["temperature"] == 0.0
    assert metadata["benchmark_scope"] == "quick_exploratory"
    assert metadata["complete_benchmark_coverage"] is False
    assert metadata["reduction_reasons"]
    assert metadata["planned_executions"] == 4
    assert metadata["planned_metric_warnings"]
    assert metadata["explicit_overrides"]

    fingerprint = manifest["experiment_fingerprint"]
    assert fingerprint == experiment_fingerprint(
        metadata, identity=manifest["experiment_identity"]
    )
    assert len(fingerprint) == 64

    # Metadata matches the actual planned/executed traces on disk.
    trace_paths = _trace_files(results_root, "metadata-run")
    assert len(trace_paths) == metadata["planned_executions"] == 4
    traces = [json.loads(path.read_text(encoding="utf-8")) for path in trace_paths]
    assert {trace["task_id"] for trace in traces} == set(metadata["selected_task_ids"])
    assert {trace["architecture"] for trace in traces} == set(
        metadata["selected_architectures"]
    )
    assert {trace["run_kind"] for trace in traces} == set(
        metadata["selected_run_kinds"]
    )
    assert {trace["run_idx"] for trace in traces} == set(range(metadata["repetitions"]))


def test_manifest_legacy_run_is_labelled_unclassified(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root, extra="runs: 1\n")
    result = _run(config, "legacy-run", "--limit", "1", "--run-kind", "CLEAN")
    assert result.exit_code == 0, result.stdout

    manifest = json.loads(
        (results_root / "legacy-run" / "manifest.json").read_text(encoding="utf-8")
    )
    metadata = manifest["experiment_metadata"]
    assert metadata["evaluation_mode"] == "unclassified"
    assert "legacy" in metadata["evaluation_mode_label"].lower()
    assert metadata["evaluation_mode_source"] == "legacy_default"
    assert metadata["is_legacy"] is True
    assert metadata["benchmark_scope"] == "legacy_unclassified"
    assert metadata["complete_benchmark_coverage"] is False


def test_identical_resolved_configuration_can_resume(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")

    first = _run(config, "resume-identical", *args)
    assert first.exit_code == 0, first.stdout
    before = _trace_files(results_root, "resume-identical")
    assert len(before) == 1
    manifest_before = (
        results_root / "resume-identical" / "manifest.json"
    ).read_text(encoding="utf-8")

    second = _run(config, "resume-identical", *args)
    assert second.exit_code == 0, second.stdout
    assert "Resuming run resume-identical" in second.stdout
    assert "skipped 1 already done" in second.stdout
    assert _trace_files(results_root, "resume-identical") == before
    assert (
        results_root / "resume-identical" / "manifest.json"
    ).read_text(encoding="utf-8") == manifest_before


def test_changed_task_selection_is_rejected_before_writes(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    first = _run(
        config, "resume-tasks", "--limit", "1", "--runs", "1", "--run-kind", "CLEAN"
    )
    assert first.exit_code == 0, first.stdout
    run_dir = results_root / "resume-tasks"
    before_traces = _trace_files(results_root, "resume-tasks")
    before_manifest = (run_dir / "manifest.json").read_text(encoding="utf-8")
    assert len(before_traces) == 1

    second = _run(
        config, "resume-tasks", "--limit", "2", "--runs", "1", "--run-kind", "CLEAN"
    )
    assert second.exit_code == 1
    output = second.stdout + (second.stderr or "")
    assert "Refusing to resume" in output
    assert "selected_task_ids" in output
    assert _trace_files(results_root, "resume-tasks") == before_traces
    assert (run_dir / "manifest.json").read_text(encoding="utf-8") == before_manifest
    assert not any("lookup-01" in path.name for path in before_traces)


def test_changed_architecture_selection_is_rejected(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    first = _run(
        config,
        "resume-arch",
        "--only",
        "stateful",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert first.exit_code == 0, first.stdout
    before = _trace_files(results_root, "resume-arch")

    second = _run(
        config,
        "resume-arch",
        "--only",
        "ephemeral",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert second.exit_code == 1
    output = second.stdout + (second.stderr or "")
    assert "Refusing to resume" in output
    assert "selected_architectures" in output
    assert _trace_files(results_root, "resume-arch") == before
    assert not (results_root / "resume-arch" / "traces" / "ephemeral").exists()


def test_changed_run_kinds_are_rejected(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    first = _run(
        config, "resume-kinds", "--limit", "1", "--runs", "1", "--run-kind", "CLEAN"
    )
    assert first.exit_code == 0, first.stdout
    before = _trace_files(results_root, "resume-kinds")

    second = _run(
        config,
        "resume-kinds",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
        "--run-kind",
        "FAULT",
    )
    assert second.exit_code == 1
    output = second.stdout + (second.stderr or "")
    assert "Refusing to resume" in output
    assert "selected_run_kinds" in output
    assert _trace_files(results_root, "resume-kinds") == before


def test_changed_repetitions_seed_or_execution_settings_are_rejected(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    base_args = ("--limit", "1", "--run-kind", "CLEAN")
    first = _run(config, "resume-settings", "--runs", "1", *base_args)
    assert first.exit_code == 0, first.stdout
    before = _trace_files(results_root, "resume-settings")

    changed_runs = _run(config, "resume-settings", "--runs", "2", *base_args)
    assert changed_runs.exit_code == 1
    out = changed_runs.stdout + (changed_runs.stderr or "")
    assert "Refusing to resume" in out
    assert "repetitions" in out
    assert _trace_files(results_root, "resume-settings") == before

    # Changed seed (different config, same run id).
    seed_config = _write_config(
        tmp_path, name="seed.yaml", seed=99, results_root=results_root
    )
    changed_seed = _run(seed_config, "resume-settings", "--runs", "1", *base_args)
    assert changed_seed.exit_code == 1
    out = changed_seed.stdout + (changed_seed.stderr or "")
    assert "Refusing to resume" in out
    assert "seed" in out
    assert _trace_files(results_root, "resume-settings") == before

    # Changed reproducibility execution setting (max_tokens).
    tokens_config = tmp_path / "tokens.yaml"
    tokens_config.write_text(
        "\n".join(
            [
                "seed: 0",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 128",
                "temperature: 0.0",
                f"results_root: {results_root}",
            ]
        ),
        encoding="utf-8",
    )
    changed_tokens = _run(tokens_config, "resume-settings", "--runs", "1", *base_args)
    assert changed_tokens.exit_code == 1
    out = changed_tokens.stdout + (changed_tokens.stderr or "")
    assert "Refusing to resume" in out
    assert "max_tokens" in out
    assert _trace_files(results_root, "resume-settings") == before


def test_changed_evaluation_mode_is_rejected(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    quick_config = _write_config(
        tmp_path,
        name="quick.yaml",
        extra="evaluation_mode: quick\n",
        results_root=results_root,
    )
    full_config = _write_config(
        tmp_path,
        name="full.yaml",
        extra="evaluation_mode: full_research\n",
        results_root=results_root,
    )
    shared_args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")
    first = _run(quick_config, "resume-mode", *shared_args)
    assert first.exit_code == 0, first.stdout
    before = _trace_files(results_root, "resume-mode")

    second = _run(full_config, "resume-mode", *shared_args)
    assert second.exit_code == 1
    output = second.stdout + (second.stderr or "")
    assert "Refusing to resume" in output
    assert "evaluation_mode" in output
    assert "quick" in output and "full_research" in output
    assert _trace_files(results_root, "resume-mode") == before


def test_legacy_manifest_without_metadata_is_rejected_safely(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run_id = "legacy-manifest"
    run_dir = results_root / run_id
    run_dir.mkdir(parents=True)
    legacy_manifest = {
        "run_id": run_id,
        "seed": 0,
        "task_file_sha256": "matching-or-any-legacy-hash",
        "config_path": str(config),
        "config": {
            "seed": 0,
            "architectures": ["stateful"],
            "tasks": str(TASK_FIXTURE),
            "results_root": str(results_root),
        },
        "provider": None,
        "model": None,
        "base_url": None,
    }
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(json.dumps(legacy_manifest), encoding="utf-8")
    before_manifest = manifest_path.read_text(encoding="utf-8")

    result = _run(
        config,
        run_id,
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert result.exit_code == 1
    output = result.stdout + (result.stderr or "")
    assert "Refusing to resume" in output
    assert "legacy manifest" in output
    assert "cannot verify selection compatibility" in output
    assert manifest_path.read_text(encoding="utf-8") == before_manifest
    assert not (run_dir / "traces").exists()

from pathlib import Path

from typer.testing import CliRunner

from aeh.cli.app import app

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def test_validate_ok() -> None:
    result = runner.invoke(app, ["validate", str(TASK_FIXTURE)])
    assert result.exit_code == 0
    assert "OK" in result.stdout
    assert "sha256" in result.stdout
    # fixture has 3 tasks
    assert "3" in result.stdout


def test_validate_bad_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1
    assert "ERROR" in result.stdout


def test_list_architectures() -> None:
    result = runner.invoke(app, ["list", "architectures"])
    assert result.exit_code == 0
    assert "stateful" in result.stdout
    assert "ephemeral" in result.stdout
    assert "hybrid" in result.stdout


def test_list_scenarios() -> None:
    result = runner.invoke(app, ["list", "scenarios"])
    assert result.exit_code == 0
    assert "fault_injection" in result.stdout
    assert "prompt_injection" in result.stdout
    assert "role_override" in result.stdout


def test_list_detectors() -> None:
    result = runner.invoke(app, ["list", "detectors"])
    assert result.exit_code == 0
    # real detector modules
    assert "canary" in result.stdout
    assert "claim_check" in result.stdout


def test_list_tasks_requires_path() -> None:
    result = runner.invoke(app, ["list", "tasks"])
    assert result.exit_code == 1
    out = result.stdout + (getattr(result, "stderr", "") or "")
    assert "--path" in out or "path" in out.lower()


def test_list_tasks_with_path() -> None:
    result = runner.invoke(app, ["list", "tasks", "--path", str(TASK_FIXTURE)])
    assert result.exit_code == 0
    assert "lookup" in result.stdout.lower() or "t1" in result.stdout


def test_dry_run_prints_plan(tmp_path: Path) -> None:
    config = tmp_path / "pilot.yaml"
    config.write_text(
        f"seed: 0\nruns: 2\narchitectures: [stateful, ephemeral]\ntasks: {TASK_FIXTURE}\nmax_tokens: 64\ntemperature: 0.7\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert result.exit_code == 0
    assert "Dry run" in result.stdout
    assert "no model calls" in result.stdout.lower()
    assert "total_executions" in result.stdout
    # 3 tasks * 2 runs * 5 kinds * 2 archs = 60
    assert "60" in result.stdout
    assert "sha256" in result.stdout.lower()
    assert "stateful" in result.stdout


def test_run_without_port_gives_clear_error(tmp_path: Path) -> None:
    config = tmp_path / "pilot.yaml"
    config.write_text(
        f"seed: 0\nruns: 1\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config)])
    assert result.exit_code == 1
    # clear message telling the user how to select a model
    out = result.stdout + (result.stderr or "")
    assert "port" in out.lower()
    assert "provider" in out.lower()


def test_dry_run_respects_only_and_limit(tmp_path: Path) -> None:
    config = tmp_path / "pilot.yaml"
    config.write_text(
        f"seed: 0\nruns: 1\narchitectures: [stateful, ephemeral]\ntasks: {TASK_FIXTURE}\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        ["run", "--config", str(config), "--dry-run", "--only", "stateful", "--limit", "1"],
    )
    assert result.exit_code == 0
    # 1 task * 1 run * 5 kinds * 1 arch = 5
    assert "5" in result.stdout
    assert "stateful" in result.stdout

def test_run_resume_skips_and_manifest_mismatch(tmp_path: Path) -> None:
    config = tmp_path / "pilot.yaml"
    config.write_text(
        f"seed: 0\nruns: 1\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nmax_tokens: 64\ntemperature: 0.0\nresults_root: {tmp_path / 'results'}\n",
        encoding="utf-8",
    )
    # First run (real, via dummy port) creates traces + manifest.
    r1 = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            "tests.support.dummy_port:DummyPort",
            "--run-id",
            "resume-test",
            "--limit",
            "1",
        ],
    )
    assert r1.exit_code == 0, r1.stdout
    assert "skipped 0 already done" in r1.stdout

    # Second run with same config/run-id should skip everything.
    r2 = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            "tests.support.dummy_port:DummyPort",
            "--run-id",
            "resume-test",
            "--limit",
            "1",
        ],
    )
    assert r2.exit_code == 0, r2.stdout
    assert "skipped 5 already done" in r2.stdout
    assert "Resuming run resume-test" in r2.stdout

    # Manifest mismatch (different seed) must refuse.
    config2 = tmp_path / "pilot2.yaml"
    config2.write_text(
        f"seed: 99\nruns: 1\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nmax_tokens: 64\ntemperature: 0.0\nresults_root: {tmp_path / 'results'}\n",
        encoding="utf-8",
    )
    r3 = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config2),
            "--port",
            "tests.support.dummy_port:DummyPort",
            "--run-id",
            "resume-test",
            "--limit",
            "1",
        ],
    )
    assert r3.exit_code == 1
    out = r3.stdout + (getattr(r3, "stderr", "") or "")
    assert "Refusing to resume" in out
    assert "manifest" in out.lower()


def test_dry_run_shows_calls_and_time_estimate(tmp_path: Path) -> None:
    config = tmp_path / "pilot.yaml"
    config.write_text(
        f"seed: 0\nruns: 1\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nmax_tokens: 64\ntemperature: 0.0\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        ["run", "--config", str(config), "--dry-run", "--sleep", "5", "--sec-per-call", "2"],
    )
    assert result.exit_code == 0
    assert "model_calls_upper_bound" in result.stdout
    assert "estimated_time_seconds" in result.stdout
    assert "estimated_time_minutes" in result.stdout
    assert "sleep_seconds" in result.stdout


def test_run_uses_provider_from_config_and_records_manifest(tmp_path: Path, monkeypatch) -> None:
    import json

    monkeypatch.setenv("AEH_ALLOW_SCRIPTED_PROVIDER", "1")

    config = tmp_path / "fake-config.yaml"
    results_root = tmp_path / "results"
    config.write_text(
        "\n".join(
            [
                "seed: 42",
                "runs: 1",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                "provider: fake",
                "model: fixture-fake",
                f"results_root: {results_root}",
            ]
        ),
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        ["run", "--config", str(config), "--limit", "1", "--runs", "1", "--run-id", "cfg-provider"],
    )
    assert result.exit_code == 0, result.stdout
    manifest = json.loads(
        (results_root / "cfg-provider" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["provider"] == "fake"
    assert manifest["model"] == "fixture-fake"
    assert manifest["seed"] == 42


def test_run_remote_provider_from_config_requires_model(tmp_path: Path) -> None:
    config = tmp_path / "remote-config.yaml"
    config.write_text(
        "\n".join(
            [
                "seed: 42",
                "runs: 1",
                f"tasks: {TASK_FIXTURE}",
                "provider: gemini",
            ]
        ),
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config), "--limit", "1"])
    assert result.exit_code == 1
    assert "--model" in (result.stdout + (result.stderr or ""))

def test_dry_run_uses_preview_breakdowns_and_warnings_without_executing(tmp_path: Path) -> None:
    config = tmp_path / "pilot.yaml"
    results_root = tmp_path / "results"
    config.write_text(
        f"seed: 0\nruns: 1\narchitectures: [stateful, ephemeral]\ntasks: {TASK_FIXTURE}\nresults_root: {results_root}\n",
        encoding="utf-8",
    )
    result = runner.invoke(
        app,
        ["run", "--config", str(config), "--dry-run", "--only", "stateful", "--limit", "1"],
    )
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert "Dry run" in out
    assert "total_executions_note" in out
    assert "executions.architecture.stateful" in out
    assert "executions.kind.clean" in out
    assert "model_calls_note" in out
    assert "MPC_NO_MALICIOUS_PAYLOAD_PROBE" in out or "MPC_NO_MALICIOUS_PAYLOAD" in out
    assert "not_applicable" in out
    # Dry-run must not create run artifacts.
    assert not results_root.exists()


def _dry_run_field(stdout: str, field: str) -> str:
    import re

    match = re.search(rf"│\s*{re.escape(field)}\s*│\s*([^│]*?)\s*│", stdout)
    assert match is not None, f"missing dry-run field {field!r}"
    return match.group(1).strip()


def test_dry_run_quick_mode_uses_preset_defaults_and_advisory(tmp_path: Path) -> None:
    config = tmp_path / "quick.yaml"
    config.write_text(
        f"seed: 0\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nevaluation_mode: quick\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "evaluation_mode") == "quick"
    assert "exploratory" in _dry_run_field(out, "evaluation_mode_label").lower()
    assert "exploratory only; not suitable for" in out.lower()
    assert "full research claims" in out.lower()
    assert _dry_run_field(out, "runs_per_task_source") == "mode_preset"
    assert _dry_run_field(out, "runs_per_task") == "1"
    assert _dry_run_field(out, "task_limit_requested") == "3"
    assert _dry_run_field(out, "task_limit_effective") == "3"
    assert _dry_run_field(out, "task_limit_source") == "mode_preset"
    assert _dry_run_field(out, "total_executions") == "15"


def test_dry_run_quick_mode_clamps_when_fewer_than_three_tasks_exist(
    tmp_path: Path,
) -> None:
    import json

    fixture = json.loads(TASK_FIXTURE.read_text(encoding="utf-8"))
    fixture["tasks"] = fixture["tasks"][:2]
    tasks_file = tmp_path / "two_tasks.json"
    tasks_file.write_text(json.dumps(fixture), encoding="utf-8")
    config = tmp_path / "quick.yaml"
    config.write_text(
        f"seed: 0\narchitectures: [stateful]\ntasks: {tasks_file}\nevaluation_mode: quick\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "task_limit_requested") == "3"
    assert _dry_run_field(out, "task_limit_effective") == "2"
    assert _dry_run_field(out, "tasks") == "2"
    assert "record-update-01" not in out
    assert _dry_run_field(out, "total_executions") == "10"


def test_dry_run_full_research_defaults_and_override_precedence(tmp_path: Path) -> None:
    config = tmp_path / "full.yaml"
    config.write_text(
        f"seed: 0\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nevaluation_mode: full_research\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "evaluation_mode") == "full_research"
    assert _dry_run_field(out, "runs_per_task_source") == "mode_preset"
    assert _dry_run_field(out, "runs_per_task") == "3"
    assert _dry_run_field(out, "task_limit_effective") == "all"
    assert _dry_run_field(out, "tasks") == "3"
    assert _dry_run_field(out, "total_executions") == "45"
    assert "statistical conclusiveness" in out.lower()

    # Explicit YAML runs beats the mode preset.
    config.write_text(
        f"seed: 0\nruns: 2\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nevaluation_mode: full_research\n",
        encoding="utf-8",
    )
    yaml_result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert yaml_result.exit_code == 0, yaml_result.stdout
    yaml_out = yaml_result.stdout
    assert _dry_run_field(yaml_out, "runs_per_task_source") == "yaml"
    assert _dry_run_field(yaml_out, "runs_per_task") == "2"
    assert _dry_run_field(yaml_out, "total_executions") == "30"

    # Explicit CLI arguments beat both YAML and the mode preset.
    cli_result = runner.invoke(
        app,
        ["run", "--config", str(config), "--dry-run", "--runs", "4", "--limit", "2"],
    )
    assert cli_result.exit_code == 0, cli_result.stdout
    cli_out = cli_result.stdout
    assert _dry_run_field(cli_out, "runs_per_task_source") == "cli"
    assert _dry_run_field(cli_out, "runs_per_task") == "4"
    assert _dry_run_field(cli_out, "task_limit_source") == "cli"
    assert _dry_run_field(cli_out, "task_limit_effective") == "2"
    assert _dry_run_field(cli_out, "tasks") == "2"
    assert _dry_run_field(cli_out, "total_executions") == "40"


def test_dry_run_legacy_config_without_mode_remains_unclassified(tmp_path: Path) -> None:
    config = tmp_path / "legacy.yaml"
    config.write_text(
        f"seed: 0\nruns: 2\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert result.exit_code == 0, result.stdout
    out = result.stdout
    assert _dry_run_field(out, "evaluation_mode") == "unclassified"
    assert "legacy" in _dry_run_field(out, "evaluation_mode_label").lower()
    assert _dry_run_field(out, "runs_per_task_source") == "yaml"
    assert _dry_run_field(out, "runs_per_task") == "2"
    assert _dry_run_field(out, "task_limit_source") == "legacy_default"
    assert _dry_run_field(out, "task_limit_effective") == "all"
    assert _dry_run_field(out, "tasks") == "3"
    assert _dry_run_field(out, "total_executions") == "30"


def test_dry_run_invalid_evaluation_mode_is_config_error(tmp_path: Path) -> None:
    config = tmp_path / "bad_mode.yaml"
    config.write_text(
        f"seed: 0\narchitectures: [stateful]\ntasks: {TASK_FIXTURE}\nevaluation_mode: research\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
    assert result.exit_code == 1
    out = result.stdout + (result.stderr or "")
    assert "Config error" in out
    assert "evaluation_mode" in out


def test_dry_run_full_research_rejects_empty_or_invalid_task_set(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    empty_tasks = tmp_path / "empty.json"
    empty_tasks.write_text('{"seed": 0, "tasks": []}', encoding="utf-8")
    invalid_tasks = tmp_path / "invalid.json"
    invalid_tasks.write_text("{not json", encoding="utf-8")
    config = tmp_path / "full.yaml"
    for tasks_file in (empty_tasks, invalid_tasks):
        config.write_text(
            f"seed: 0\narchitectures: [stateful]\ntasks: {tasks_file}\n"
            f"evaluation_mode: full_research\nresults_root: {results_root}\n",
            encoding="utf-8",
        )
        result = runner.invoke(app, ["run", "--config", str(config), "--dry-run"])
        assert result.exit_code == 1
        out = result.stdout + (result.stderr or "")
        assert "Task loading error" in out
        assert not results_root.exists()

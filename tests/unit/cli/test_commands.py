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
    # clear message about providers not merged
    out = result.stdout + (result.stderr or "")
    assert "port" in out.lower()
    assert "not merged" in out.lower()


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

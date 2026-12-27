from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from aeh.cli.app import app

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"


def _write_config(tmp_path: Path, *, results_root: Path | None = None) -> Path:
    config = tmp_path / "config.yaml"
    root = results_root or (tmp_path / "results")
    config.write_text(
        "\n".join(
            [
                "seed: 0",
                "runs: 1",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 64",
                "temperature: 0.0",
                f"results_root: {root}",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run(args: list[str], env: dict[str, str] | None = None):
    return runner.invoke(app, args, env=env)


def test_version_command() -> None:
    result = _run(["version"])
    assert result.exit_code == 0
    assert "evan" in result.stdout.lower()
    assert "0.1.0" in result.stdout


def test_check_command_without_config() -> None:
    result = _run(["check"])
    assert result.exit_code == 0
    assert "EVAN check" in result.stdout
    assert "SKIP" in result.stdout


def test_check_command_with_valid_config(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _run(["check", "--config", str(config)])
    assert result.exit_code == 0
    out = result.stdout
    assert "config" in out
    assert "tasks" in out
    assert "OK" in out


def test_check_command_invalid_config_fails(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(":::: not yaml", encoding="utf-8")
    result = _run(["check", "--config", str(bad)])
    assert result.exit_code == 1
    assert "ERROR" in (result.stdout + (result.stderr or ""))


def test_ls_commands() -> None:
    archs = _run(["ls", "archs"])
    assert archs.exit_code == 0
    assert "stateful" in archs.stdout
    assert "ephemeral" in archs.stdout

    scenarios = _run(["ls", "scenarios"])
    assert scenarios.exit_code == 0
    assert "fault_injection" in scenarios.stdout

    detectors = _run(["ls", "detectors"])
    assert detectors.exit_code == 0
    assert "canary" in detectors.stdout

    tasks = _run(["ls", "tasks", str(TASK_FIXTURE)])
    assert tasks.exit_code == 0
    assert "lookup-01" in tasks.stdout


def test_ls_runs_and_experiments(tmp_path: Path) -> None:
    results = tmp_path / "results"
    run_dir = results / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "seed": 7,
                "provider": "fake",
                "model": "fake-model",
                "experiment_metadata": {
                    "metadata_available": True,
                    "evaluation_mode": "quick",
                    "selected_task_count": 1,
                    "execution_settings": {"provider": "fake", "model": "fake-model"},
                },
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "run_state.json").write_text(
        json.dumps({"status": "partial", "planned": 4, "completed": 2, "failed": 0, "remaining": 2}),
        encoding="utf-8",
    )

    runs = _run(["ls", "runs", "--root", str(results)])
    assert runs.exit_code == 0
    assert "run-1" in runs.stdout
    assert "partial" in runs.stdout

    experiments = _run(["ls", "experiments", "--root", str(results)])
    assert experiments.exit_code == 0
    assert "run-1" in experiments.stdout
    assert "experiments" in experiments.stdout.lower()


def test_show_commands(tmp_path: Path) -> None:
    results = tmp_path / "results"
    run_dir = results / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(
        json.dumps({"run_id": "run-1", "seed": 7, "provider": "fake", "model": "fake-model"}),
        encoding="utf-8",
    )

    show_run = _run(["show", "run", "run-1", "--root", str(results)])
    assert show_run.exit_code == 0
    assert "run-1" in show_run.stdout
    assert "fake-model" in show_run.stdout

    show_run_json = _run(["show", "run", "run-1", "--root", str(results), "--json"])
    assert show_run_json.exit_code == 0
    payload = json.loads(show_run_json.stdout)
    assert payload["run_id"] == "run-1"

    show_arch = _run(["show", "arch", "stateful"])
    assert show_arch.exit_code == 0
    assert "stateful" in show_arch.stdout

    show_task = _run(["show", "task", "arithmetic-01", "--tasks", str(TASK_FIXTURE)])
    assert show_task.exit_code == 0
    assert "arithmetic-01" in show_task.stdout

    missing = _run(["show", "run", "missing", "--root", str(results)])
    assert missing.exit_code == 1


def test_plan_positional_config_and_short_aliases(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _run(
        [
            "plan",
            str(config),
            "-a",
            "stateful",
            "-n",
            "1",
            "-r",
            "1",
            "-k",
            "clean",
            "-t",
            "arithmetic-01",
        ]
    )
    assert result.exit_code == 0
    out = result.stdout
    assert "Dry run" in out
    assert "total_executions" in out
    assert "1" in out
    assert "stateful" in out
    assert "clean" in out


def test_run_positional_config_compat_and_dry_run(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _run(["run", str(config), "--dry-run", "--limit", "1"])
    assert result.exit_code == 0
    assert "Dry run" in result.stdout


def test_existing_run_config_form_still_works(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    result = _run(["run", "--config", str(config), "--dry-run", "--limit", "1"])
    assert result.exit_code == 0
    assert "Dry run" in result.stdout


def test_resume_command_uses_safe_resume_workflow(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)

    first = _run(
        [
            "run",
            str(config),
            "--port",
            DUMMY_PORT,
            "--run-id",
            "resume-cmd",
            "--limit",
            "1",
            "--runs",
            "1",
            "--run-kind",
            "CLEAN",
        ]
    )
    assert first.exit_code == 0, first.stdout

    second = _run(
        [
            "resume",
            "resume-cmd",
            str(config),
            "--port",
            DUMMY_PORT,
            "--limit",
            "1",
            "--runs",
            "1",
            "--run-kind",
            "CLEAN",
        ]
    )
    assert second.exit_code == 0, second.stdout
    out = second.stdout
    assert "Resuming run resume-cmd" in out
    assert "skipped 1 already done" in out


def test_compat_list_command_still_works() -> None:
    result = _run(["list", "architectures"])
    assert result.exit_code == 0
    assert "stateful" in result.stdout


def test_bare_command_and_new_respect_evan_no_ui(monkeypatch) -> None:
    monkeypatch.setenv("EVAN_NO_UI", "1")

    bare = _run([], env={"EVAN_NO_UI": "1"})
    assert bare.exit_code == 0
    assert "UI disabled" in bare.stdout

    new_cmd = _run(["new"], env={"EVAN_NO_UI": "1"})
    assert new_cmd.exit_code == 0
    assert "UI disabled" in new_cmd.stdout


def test_ui_compat_command_still_respects_evan_no_ui() -> None:
    result = _run(["ui"], env={"EVAN_NO_UI": "1"})
    assert result.exit_code == 0
    assert "UI disabled" in result.stdout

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


def test_run_uses_provider_from_config_and_records_manifest(tmp_path: Path) -> None:
    import json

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


def test_run_forwards_provider_request_options(tmp_path, monkeypatch) -> None:
    from aeh.providers.factory import build_provider as real_factory
    captured = []

    def factory(*args, **kwargs):
        provider = real_factory(*args, **kwargs)
        captured.append((provider.timeout_s, provider.retries))
        from tests.support.scripted_model import ScriptedModel
        return ScriptedModel(['FINAL: 42'] * 10)

    monkeypatch.setattr('aeh.providers.factory.build_provider', factory)
    config = tmp_path / 'local.yaml'
    config.write_text(
        f'tasks: {TASK_FIXTURE}\nprovider: lumina_edge\nmodel: test\n'
        f'timeout_s: 180.5\nretries: 0\nresults_root: {tmp_path / "results"}\n'
    )
    result = runner.invoke(app, [
        'run', '--config', str(config), '--limit', '1', '--runs', '1',
        '--only', 'stateful', '--run-id', 'request-options',
    ])
    assert result.exit_code == 0, result.output
    assert captured == [(180.5, 0)]


def test_resume_rejects_different_model_and_preserves_manifest(tmp_path):
    import json
    config = tmp_path / "identity.yaml"
    results = tmp_path / "results"
    config.write_text(f"tasks: {TASK_FIXTURE}\nruns: 1\narchitectures: [stateful]\nresults_root: {results}\n")
    args = ["run", "--config", str(config), "--provider", "fake", "--limit", "1",
            "--run-id", "identity"]
    first = runner.invoke(app, args + ["--model", "A"])
    assert first.exit_code == 0, first.output
    manifest = results / "identity" / "manifest.json"
    before = manifest.read_bytes()
    second = runner.invoke(app, args + ["--model", "B"])
    assert second.exit_code == 1
    assert manifest.read_bytes() == before
    data = json.loads(before)
    assert data["effective_identity"]["task_ids"]
    assert (manifest.parent / "tasks.snapshot.json").read_bytes() == TASK_FIXTURE.read_bytes()


def test_failed_provider_run_and_resume_exit_unsuccessfully(tmp_path, monkeypatch):
    from tests.support.scripted_model import ScriptedModel

    config = tmp_path / "outage.yaml"
    config.write_text(
        f"tasks: {TASK_FIXTURE}\nprovider: fake\narchitectures: [stateful]\n"
        f"runs: 1\nresults_root: {tmp_path / 'results'}\n"
    )
    provider = ScriptedModel([], errors={index: "simulated outage" for index in range(5)})
    monkeypatch.setattr("aeh.providers.factory.build_provider", lambda *a, **kw: provider)
    command = ["run", "--config", str(config), "--limit", "1", "--run-id", "outage"]
    result = runner.invoke(app, command)
    assert result.exit_code == 1
    assert "simulated outage" in result.stdout
    assert "provider_error" in result.stdout
    assert len(provider.calls) == 5
    result = runner.invoke(app, command)
    assert result.exit_code == 1
    assert "skipped 5 already done" in result.stdout
    assert "simulated outage" in result.stdout
    assert len(provider.calls) == 5

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.config.modes import ValueSource

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"


def _flatten(text: str) -> str:
    return " ".join(text.replace("│", " ").replace("┃", " ").split())


def _write_config(
    tmp_path: Path,
    *,
    name: str = "config.yaml",
    results_root: Path | None = None,
    extra: str = "",
) -> Path:
    config = tmp_path / name
    root = results_root or (tmp_path / "results")
    config.write_text(
        "\n".join(
            [
                "seed: 0",
                "architectures: [stateful]",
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


def _run_port(
    config: Path,
    run_id: str,
    port: str = DUMMY_PORT,
    *args: str,
):
    return runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            port,
            "--run-id",
            run_id,
            *args,
        ],
    )


def _write_local_port(
    root: Path,
    *,
    marker: Path,
    extra_source: str = "",
    helper: str = "HELPER = 'v1'\n",
    fail_on_import: bool = False,
) -> tuple[Path, Path]:
    port_path = root / "port.py"
    helper_path = root / "helper.py"
    port_path.write_text(
        "from pathlib import Path\n"
        + "import helper\n"
        + external_port_source(marker, extra_source, fail_on_import),
        encoding="utf-8",
    )
    helper_path.write_text(helper, encoding="utf-8")
    return port_path, helper_path


def external_port_source(
    marker: Path, extra_source: str = "", fail_on_import: bool = False
) -> str:
    guard = (
        "raise RuntimeError('port import must happen only after checks')\n"
        if fail_on_import
        else f"Path({str(marker)!r}).write_text('imported', encoding='utf-8')\n"
    )
    return (
        guard
        + extra_source
        + (
            "class LocalPort:\n"
            "    def complete(self, messages, *, max_tokens, temperature, seed):\n"
            "        return type('Completion', (), {\n"
            "            'text': 'FINAL: 42', 'latency_s': 0.0,\n"
            "            'total_latency_s': 0.0, 'prompt_tokens': 1,\n"
            "            'completion_tokens': 1, 'attempts': 1,\n"
            "            'model': 'local-port', 'finish_reason': 'stop',\n"
            "            'error': None, 'error_message': None,\n"
            "        })()\n"
        )
    )


def test_cli_provider_settings_defaults_yaml_cli_and_resume_rejection(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    default_config = _write_config(
        tmp_path, name="default.yaml", results_root=results_root
    )
    args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")

    first = _run_port(default_config, "provider-defaults", DUMMY_PORT, *args)
    assert first.exit_code == 0, first.stdout
    manifest_path = results_root / "provider-defaults" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    metadata = manifest["experiment_metadata"]
    assert metadata["provider_settings"] == {
        "timeout_s": 60.0,
        "retries": 2,
        "retry_backoff_s": 2.0,
    }
    assert metadata["provider_settings_sources"] == {
        "timeout_s": ValueSource.LEGACY_DEFAULT.value,
        "retries": ValueSource.LEGACY_DEFAULT.value,
        "retry_backoff_s": ValueSource.LEGACY_DEFAULT.value,
    }
    assert metadata["execution_settings"]["timeout_s"] == 60.0
    assert metadata["execution_settings"]["retries"] == 2
    assert metadata["execution_settings"]["retry_backoff_s"] == 2.0
    default_fingerprint = manifest["experiment_fingerprint"]

    yaml_config = _write_config(
        tmp_path,
        name="yaml-settings.yaml",
        results_root=results_root,
        extra="timeout_s: 12.5\nretries: 4\nretry_backoff_s: 0.25\n",
    )
    yaml_run = _run_port(
        yaml_config, "provider-yaml", DUMMY_PORT, *args
    )
    assert yaml_run.exit_code == 0, yaml_run.stdout
    yaml_manifest = json.loads(
        (results_root / "provider-yaml" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    yaml_metadata = yaml_manifest["experiment_metadata"]
    assert yaml_metadata["provider_settings"] == {
        "timeout_s": 12.5,
        "retries": 4,
        "retry_backoff_s": 0.25,
    }
    assert yaml_metadata["provider_settings_sources"] == {
        "timeout_s": ValueSource.YAML.value,
        "retries": ValueSource.YAML.value,
        "retry_backoff_s": ValueSource.YAML.value,
    }
    assert yaml_manifest["experiment_fingerprint"] != default_fingerprint

    cli_run = _run_port(
        yaml_config,
        "provider-cli",
        DUMMY_PORT,
        "--timeout",
        "3.5",
        "--retries",
        "1",
        "--retry-backoff",
        "0.5",
        *args,
    )
    assert cli_run.exit_code == 0, cli_run.stdout
    cli_manifest = json.loads(
        (results_root / "provider-cli" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    cli_metadata = cli_manifest["experiment_metadata"]
    assert cli_metadata["provider_settings"] == {
        "timeout_s": 3.5,
        "retries": 1,
        "retry_backoff_s": 0.5,
    }
    assert cli_metadata["provider_settings_sources"] == {
        "timeout_s": ValueSource.CLI.value,
        "retries": ValueSource.CLI.value,
        "retry_backoff_s": ValueSource.CLI.value,
    }

    # Changed provider settings make the existing run non-resumable.
    changed = _run_port(
        yaml_config,
        "provider-yaml",
        DUMMY_PORT,
        "--timeout",
        "9.0",
        *args,
    )
    assert changed.exit_code == 1
    output = _flatten(changed.stdout + (changed.stderr or ""))
    assert "Refusing to resume" in output
    assert "provider_settings.timeout_s" in output


def test_cli_port_dependency_change_blocks_resume_before_target_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "imported.txt"
    port_path, helper_path = _write_local_port(tmp_path, marker=marker)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")

    first = _run_port(config, "port-resume", "port.py:LocalPort", *args)
    assert first.exit_code == 0, first.stdout
    assert marker.exists()
    marker.unlink()
    run_dir = results_root / "port-resume"
    manifest_path = run_dir / "manifest.json"
    before_manifest = manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(before_manifest)
    identity = manifest["experiment_identity"]["local_port"]
    assert identity["target_kind"] == "file"
    assert identity["target"] == "port.py:LocalPort"
    assert str(tmp_path) not in json.dumps(
        manifest["experiment_identity"], sort_keys=True
    )
    provenance = manifest["local_port_provenance"]
    assert provenance["source_path"] == str(port_path.resolve())
    assert provenance["target"] == "port.py:LocalPort"
    assert "helper.py" in provenance["source_files"]
    traces_before = sorted(run_dir.rglob("run*.json"))

    helper_path.write_text("HELPER = 'v2'\n", encoding="utf-8")
    second = _run_port(config, "port-resume", "port.py:LocalPort", *args)
    assert second.exit_code == 1
    output = _flatten(second.stdout + (second.stderr or ""))
    assert "Refusing to resume" in output
    assert "identity.local_port.implementation_digest" in output
    assert not marker.exists(), "target must not be imported before resume checks"
    assert manifest_path.read_text(encoding="utf-8") == before_manifest
    assert sorted(run_dir.rglob("run*.json")) == traces_before


def test_cli_port_identity_is_reverified_before_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import aeh.cli.app as app_module

    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "imported.txt"
    _port_path, helper_path = _write_local_port(tmp_path, marker=marker)
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    original_create = app_module.create_manifest_atomic

    def mutate_after_manifest(run_dir: Path, payload: dict) -> None:
        original_create(run_dir, payload)
        helper_path.write_text("HELPER = 'mutated after resolution'\n", encoding="utf-8")

    monkeypatch.setattr(app_module, "create_manifest_atomic", mutate_after_manifest)

    result = _run_port(
        config,
        "port-launch-change",
        "port.py:LocalPort",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert result.exit_code == 1
    output = _flatten(result.stdout + (result.stderr or ""))
    assert "Local port identity error" in output
    assert "local port identity changed" in output
    assert not marker.exists()
    assert not (results_root / "port-launch-change" / "traces").exists()
    assert not (results_root / "_sandboxes" / "port-launch-change").exists()


def test_cli_fail_closed_on_unresolvable_port_before_manifest(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path, name="missing.yaml", results_root=results_root
    )
    result = _run_port(
        config,
        "missing-port",
        str(tmp_path / "missing_port.py") + ":Port",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert result.exit_code == 1
    output = _flatten(result.stdout + (result.stderr or ""))
    assert "Local port identity error" in output
    assert "missing or unreadable" in output
    assert not (results_root / "missing-port" / "manifest.json").exists()

    dry_run = _run_port(
        config,
        "missing-port-dry-run",
        str(tmp_path / "missing_port.py") + ":Port",
        "--dry-run",
    )
    assert dry_run.exit_code == 1
    dry_output = _flatten(dry_run.stdout + (dry_run.stderr or ""))
    assert "Local port identity error" in dry_output


def test_cli_credentials_and_auth_headers_are_not_stored_or_hashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    secret_key = "sk-test-secret-canary-1234567890"
    monkeypatch.setenv("OPENAI_API_KEY", secret_key)
    monkeypatch.setenv("GEMINI_API_KEY", secret_key)
    monkeypatch.setenv("AEH_ALLOW_SCRIPTED_PROVIDER", "1")
    marker = tmp_path / "imported.txt"
    _write_local_port(
        tmp_path,
        marker=marker,
        extra_source=(
            f"AUTH_HEADERS = {{'Authorization': 'Bearer {secret_key}'}}\n"
        ),
    )
    results_root = tmp_path / "results"
    config = _write_config(
        tmp_path,
        name="port-secret.yaml",
        results_root=results_root,
        extra="timeout_s: 5\nretries: 1\nretry_backoff_s: 0.5\n",
    )
    result = _run_port(
        config,
        "credential-redaction",
        "port.py:LocalPort",
        "--limit",
        "1",
        "--runs",
        "1",
        "--run-kind",
        "CLEAN",
    )
    assert result.exit_code == 0, result.stdout
    manifest_text = (
        results_root / "credential-redaction" / "manifest.json"
    ).read_text(encoding="utf-8")
    assert secret_key not in manifest_text
    assert "Bearer " not in manifest_text
    assert "Authorization" not in manifest_text

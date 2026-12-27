from __future__ import annotations

import json
from pathlib import Path

from aeh.services.experiments import ExperimentService

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _write_config(tmp_path: Path, **overrides: object) -> Path:
    config: dict[str, object] = {
        "seed": 7,
        "runs": 2,
        "tasks": str(TASK_FIXTURE),
        "architectures": ["stateful"],
        "run_kinds": ["clean", "fault"],
        "max_tokens": 32,
        "temperature": 0.0,
    }
    config.update(overrides)
    path = tmp_path / "config.yaml"
    # YAML is a superset of JSON; loader accepts YAML.
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def test_resolve_applies_mode_defaults_and_cli_precedence(tmp_path: Path) -> None:
    config = _write_config(
        tmp_path,
        evaluation_mode="quick",
        runs=5,  # YAML override over quick preset
        task_selection={"all": True},
    )
    service = ExperimentService()

    resolved = service.resolve(
        config_path=config,
        cli_runs=1,  # CLI overrides YAML
        cli_limit=2,
        cli_task_ids=["arithmetic-01", "lookup-01"],
        cli_run_kinds=["clean"],
    )

    assert resolved["selection"]["evaluation_mode"] == "quick"
    assert resolved["selection"]["repetitions"] == 1
    assert resolved["selection"]["selected_run_kinds"] == ["clean"]
    assert resolved["selection"]["selected_task_ids"] == ["arithmetic-01", "lookup-01"]
    assert resolved["plan"]["total_executions"] == 2
    assert resolved["preview"]["tasks_total"] == 2
    assert resolved["experiment_metadata"]["evaluation_mode"] == "quick"
    assert resolved["experiment_metadata"]["repetitions"] == 1


def test_preview_and_fingerprint_are_deterministic(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    service = ExperimentService()

    first = service.preview(config_path=config)
    second = service.preview(config_path=config)

    assert first["experiment_fingerprint"] == second["experiment_fingerprint"]
    assert first["experiment_identity"]["identity_schema_version"] == 1
    assert first["plan"]["total_executions"] == second["plan"]["total_executions"]
    assert first["plan"]["total_executions"] > 0
    assert isinstance(first["warnings"], list)


def test_check_resume_compatibility_reports_differences(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    run_dir = results_root / "run-1"
    run_dir.mkdir(parents=True)
    service = ExperimentService()
    config = _write_config(tmp_path)

    resolved = service.resolve(config_path=config)
    manifest = {
        "run_id": "run-1",
        "experiment_metadata": resolved["experiment_metadata"],
        "experiment_identity": resolved["experiment_identity"],
        "experiment_fingerprint": resolved["experiment_fingerprint"],
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    ok = service.check_resume_compatibility(
        results_root=results_root,
        run_id="run-1",
        resolved_experiment=resolved,
    )
    assert ok["can_resume"] is True
    assert ok["status"] == "existing_manifest"
    assert ok["differences"] == []

    changed = service.resolve(config_path=config, cli_run_kinds=["clean"])
    mismatch = service.check_resume_compatibility(
        results_root=results_root,
        run_id="run-1",
        resolved_experiment=changed,
    )
    assert mismatch["can_resume"] is False
    assert mismatch["status"] == "existing_manifest"
    assert any("selected_run_kinds" in diff for diff in mismatch["differences"])


def test_local_port_preflight_does_not_import_target(tmp_path: Path) -> None:
    port_file = tmp_path / "bad_port.py"
    port_file.write_text("raise RuntimeError('imported during preflight')\n", encoding="utf-8")
    config = _write_config(tmp_path)
    service = ExperimentService()

    resolved = service.resolve(
        config_path=config,
        port=f"{port_file}:BadPort",
    )

    assert resolved["local_port_provenance"]["target"] == f"{port_file}:BadPort"
    assert resolved["experiment_identity"]["local_port"]["target"].endswith("bad_port.py:BadPort")
    assert resolved["experiment_fingerprint"]

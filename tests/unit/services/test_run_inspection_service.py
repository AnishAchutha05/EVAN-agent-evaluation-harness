from __future__ import annotations

import json
from pathlib import Path

import pytest

from aeh.core.errors import RunError
from aeh.services.inspection import RunInspectionService


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_list_runs_and_get_run_detail(tmp_path: Path) -> None:
    results = tmp_path / "results"
    run_dir = results / "run-1"
    _write_json(
        run_dir / "manifest.json",
        {
            "run_id": "run-1",
            "seed": 7,
            "provider": "fake",
            "model": "fake-model",
            "experiment_metadata": {
                "metadata_available": True,
                "evaluation_mode": "quick",
                "selected_task_count": 2,
                "execution_settings": {"provider": "fake", "model": "fake-model"},
            },
            "experiment_fingerprint": "abc123",
        },
    )
    _write_json(
        run_dir / "run_state.json",
        {
            "status": "partial",
            "planned": 4,
            "completed": 2,
            "failed": 0,
            "remaining": 2,
            "stop_reason": "max_executions",
        },
    )
    _write_json(run_dir / "traces" / "stateful" / "t1" / "run0.clean.json", {"trace": True})
    _write_json(run_dir / "detections" / "det-1.json", {"det": True})
    _write_json(run_dir / "attribution" / "attr-1.json", {"attr": True})
    _write_json(run_dir / "recovery" / "rec-1.json", {"rec": True})
    (run_dir / "metrics.json").write_text("{}", encoding="utf-8")
    (run_dir / "metrics.csv").write_text("name\nTSR\n", encoding="utf-8")
    _write_json(run_dir / "evidence_bundle.json", {"schema_version": 1})

    service = RunInspectionService(results)
    runs = service.list_runs()

    assert len(runs) == 1
    item = runs[0]
    assert item["run_id"] == "run-1"
    assert item["status"] == "partial"
    assert item["has_manifest"] is True
    assert item["has_run_state"] is True
    assert item["planned"] == 4
    assert item["completed"] == 2
    assert item["remaining"] == 2
    assert item["provider"] == "fake"
    assert item["model"] == "fake-model"
    assert item["evaluation_mode"] == "quick"

    detail = service.get_run_detail("run-1")
    assert detail["run_id"] == "run-1"
    assert detail["status"] == "partial"
    assert detail["manifest"]["run_id"] == "run-1"
    assert detail["run_state"]["stop_reason"] == "max_executions"
    assert detail["experiment_metadata"]["evaluation_mode"] == "quick"
    assert detail["artifacts"]["trace_count"] == 1
    assert detail["artifacts"]["detection_count"] == 1
    assert detail["artifacts"]["attribution_count"] == 1
    assert detail["artifacts"]["recovery_count"] == 1
    assert detail["artifacts"]["metrics_json"] is True
    assert detail["artifacts"]["metrics_csv"] is True
    assert detail["artifacts"]["evidence_bundle"] is True


def test_legacy_manifest_without_metadata_is_reported_gracefully(tmp_path: Path) -> None:
    results = tmp_path / "results"
    run_dir = results / "legacy-run"
    _write_json(
        run_dir / "manifest.json",
        {"run_id": "legacy-run", "seed": 1, "config": {"tasks": "tasks.json"}},
    )
    _write_json(run_dir / "traces" / "stateful" / "t1" / "run0.clean.json", {"trace": True})

    service = RunInspectionService(results)
    runs = service.list_runs()
    assert runs[0]["run_id"] == "legacy-run"
    assert runs[0]["evaluation_mode"] == "unclassified"
    assert runs[0]["status"] in {"unknown", "partial", "complete"}

    detail = service.get_run_detail("legacy-run")
    assert detail["experiment_metadata"]["metadata_available"] is False
    assert detail["experiment_metadata"]["evaluation_mode"] == "unclassified"
    assert detail["manifest"]["run_id"] == "legacy-run"
    assert detail["warnings"]  # derived state warning


def test_incomplete_run_without_run_state_is_handled(tmp_path: Path) -> None:
    results = tmp_path / "results"
    run_dir = results / "incomplete-run"
    _write_json(
        run_dir / "manifest.json",
        {
            "run_id": "incomplete-run",
            "experiment_metadata": {
                "metadata_available": True,
                "evaluation_mode": "quick",
                "selected_task_count": 1,
                "planned_executions": 3,
            },
        },
    )
    _write_json(run_dir / "traces" / "stateful" / "t1" / "run0.clean.json", {"trace": True})

    detail = RunInspectionService(results).get_run_detail("incomplete-run")
    assert detail["status"] == "partial"
    assert detail["run_state"] is None
    assert any("run_state.json is missing" in warning for warning in detail["warnings"])


def test_orphan_run_directory_is_listed_gracefully(tmp_path: Path) -> None:
    results = tmp_path / "results"
    orphan = results / "orphan-run"
    _write_json(orphan / "traces" / "stateful" / "t1" / "run0.clean.json", {"trace": True})

    runs = RunInspectionService(results).list_runs()
    assert len(runs) == 1
    assert runs[0]["run_id"] == "orphan-run"
    assert runs[0]["has_manifest"] is False
    assert runs[0]["status"] in {"orphan", "unknown", "partial", "complete"}

    detail = RunInspectionService(results).get_run_detail("orphan-run")
    assert detail["manifest"] is None
    assert any("untracked/orphan" in warning.lower() for warning in detail["warnings"])


def test_invalid_run_id_and_path_traversal_are_rejected(tmp_path: Path) -> None:
    service = RunInspectionService(tmp_path / "results")

    with pytest.raises(RunError):
        service.get_run_detail("../outside")

    with pytest.raises(RunError):
        service.get_run_detail("..")

    with pytest.raises(RunError):
        service.get_run_detail("a/b")

    with pytest.raises(RunError):
        service.get_run_detail("")

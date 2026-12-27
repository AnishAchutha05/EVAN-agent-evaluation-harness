from __future__ import annotations

import json
from pathlib import Path

import pytest

from aeh.core.errors import RunError
from aeh.services.reports import ReportService

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"


def _make_run(tmp_path: Path, run_id: str = "svc-run") -> Path:
    from aeh.core.models import RunKind
    from aeh.runner.executor import Executor
    from aeh.runner.orchestrator import run_plan
    from aeh.runner.plan import build_plan
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore
    from tests.support.dummy_port import DummyPort

    tasks, _ = load_tasks(TASK_FIXTURE)
    plan = build_plan(tasks[:1], runs=1, architectures=["stateful"], kinds=[RunKind.CLEAN])
    executor = Executor(DummyPort(), trace_store=TraceStore(tmp_path / "results"))
    run_plan(plan, executor, run_id=run_id)
    return tmp_path / "results" / run_id


def test_generate_and_get_report(tmp_path: Path) -> None:
    _make_run(tmp_path, "svc-run")
    service = ReportService(tmp_path / "results")

    generated = service.generate_report("svc-run")
    assert generated["run_id"] == "svc-run"
    assert generated["architectures"] == ["stateful"]
    assert "stateful" in generated["results_by_architecture"]
    assert len(generated["results_by_architecture"]["stateful"]) == 14
    assert Path(generated["json_path"]).is_file()
    assert Path(generated["csv_path"]).is_file()
    assert isinstance(generated["fpd_status_counts"], dict)
    assert generated["run_state"]["status"] in {"complete", "partial", "unknown"}
    assert "experiment_metadata" in generated

    loaded = service.get_report("svc-run")
    assert loaded is not None
    assert loaded["run_id"] == "svc-run"
    assert isinstance(loaded["report"], dict)
    assert loaded["report"]["schema_version"] == "1.0"
    assert Path(loaded["json_path"]).is_file()
    assert Path(loaded["csv_path"]).is_file()


def test_export_and_get_evidence_bundle(tmp_path: Path) -> None:
    _make_run(tmp_path, "bundle-run")
    service = ReportService(tmp_path / "results")

    exported = service.export_evidence_bundle("bundle-run")
    assert exported["run_id"] == "bundle-run"
    assert Path(exported["bundle_path"]).is_file()
    assert exported["counts"]["executions"] == 1
    assert exported["counts"]["detector_findings"] >= 0
    assert exported["bundle"]["schema_version"] == 1
    assert exported["bundle"]["run_id"] == "bundle-run"
    assert len(exported["bundle"]["executions"]) == 1

    loaded = service.get_evidence_bundle("bundle-run")
    assert loaded is not None
    assert loaded["bundle"]["run_id"] == "bundle-run"
    assert loaded["bundle"]["schema_version"] == 1


def test_legacy_run_report_and_bundle_remain_readable(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path, "legacy-run")
    manifest_path = run_dir / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {"run_id": "legacy-run", "seed": 0, "config": {"tasks": str(TASK_FIXTURE)}}
    manifest.pop("experiment_metadata", None)
    manifest.pop("experiment_fingerprint", None)
    manifest.pop("experiment_identity", None)
    manifest.pop("model_revision_provenance", None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    service = ReportService(tmp_path / "results")
    generated = service.generate_report("legacy-run")
    assert generated["experiment_metadata"]["metadata_available"] is False
    assert generated["experiment_metadata"]["evaluation_mode"] == "unclassified"

    bundle = service.export_evidence_bundle("legacy-run")["bundle"]
    assert bundle["experiment_metadata"]["metadata_available"] is False
    assert bundle["experiment_metadata"]["evaluation_mode"] == "unclassified"


def test_missing_artifacts_handled_gracefully(tmp_path: Path) -> None:
    results = tmp_path / "results"
    run_dir = results / "empty-run"
    run_dir.mkdir(parents=True)
    service = ReportService(results)

    assert service.get_report("empty-run") is None
    assert service.get_evidence_bundle("empty-run") is None

    with pytest.raises(RunError):
        service.generate_report("empty-run")

    with pytest.raises(RunError):
        service.get_report("missing-run")

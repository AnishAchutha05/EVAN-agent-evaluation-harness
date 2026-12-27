"""Report and evidence-bundle services built on existing EVAN reporting."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from aeh.config.loader import load_config
from aeh.config.metadata import metadata_from_manifest
from aeh.core.errors import ConfigError, RunError
from aeh.core.redaction import REDACTOR
from aeh.reporting.run_report import (
    build_report,
    fpd_status_counts,
    load_experiment_fingerprint,
    load_experiment_metadata,
    load_manifest,
    load_run_state_for_report,
    write_reports,
)
from aeh.runner.evidence_reconcile import reconcile_evidence
from aeh.services.inspection import RunInspectionService, _safe_run_dir
from aeh.services.types import jsonable
from aeh.trace.store import TraceStore


def ensure_evidence_records(run_dir: Path) -> None:
    """Reconcile generated attribution/recovery evidence with traces on disk.

    Best-effort for report/export/UI paths: stale provisional missing-pair
    records are removed when counterparts appear, unrelated files are preserved.
    """
    if not (run_dir / "traces").is_dir():
        return
    try:
        reconcile_evidence(run_dir)
    except Exception:  # noqa: BLE001 - best-effort rebuild for export/UI
        return


def count_evidence(run_dir: Path) -> dict[str, int]:
    """Count evidence records from attribution/recovery artifacts on disk."""
    counts = {
        "pairs_built": 0,
        "diverged": 0,
        "no_divergence": 0,
        "not_applied": 0,
        "unevaluable": 0,
        "provisional": 0,
        "recovered": 0,
        "unrecovered": 0,
        "censored": 0,
    }
    attr_dir = run_dir / "attribution"
    rec_dir = run_dir / "recovery"
    for directory in (attr_dir, rec_dir):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            if directory == attr_dir:
                counts["pairs_built"] += 1
            if data.get("provisional") is True:
                counts["provisional"] += 1
            status = str(data.get("status", ""))
            if status in counts:
                counts[status] += 1
    return counts


def _read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_records(run_dir: Path, subdir: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    directory = run_dir / subdir
    if not directory.is_dir():
        return out
    seen: set[str] = set()
    for path in sorted(directory.glob("*.json")):
        data = _read_json_file(path)
        record_id = str(data.get("id", ""))
        if not record_id:
            raise RunError(f"Record missing id in {path}", run_dir=str(run_dir))
        if record_id in seen:
            raise RunError(
                f"Duplicate {subdir} record id: {record_id}",
                run_dir=str(run_dir),
            )
        seen.add(record_id)
        out.append(data)
    return out


def build_evidence_bundle(
    run_dir: str | Path,
    *,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build the neutral evidence bundle for an existing run directory."""
    root = Path(run_dir)
    if not root.is_dir():
        raise RunError(f"Run directory not found: {root}", run_dir=str(root))

    manifest: dict[str, Any] = {}
    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        manifest = _read_json_file(manifest_path)

    cfg: dict[str, Any] = manifest.get("config", {}) if isinstance(manifest.get("config"), dict) else {}
    if config_path is not None:
        try:
            cfg = load_config(config_path)
        except ConfigError:
            raise
        except Exception as exc:
            raise ConfigError(str(exc), path=str(config_path)) from exc
    seed = manifest.get("seed", cfg.get("seed"))
    task_file_sha256 = manifest.get("task_file_sha256")

    store = TraceStore(root.parent)
    executions: list[dict[str, Any]] = []
    seen_exec_ids: set[str] = set()
    traces_dir = root / "traces"
    for path in sorted(traces_dir.rglob("run*.json")) if traces_dir.is_dir() else []:
        trace = store.read(path)
        if trace.execution_id in seen_exec_ids:
            raise RunError(f"Duplicate execution id: {trace.execution_id}", run_dir=str(root))
        seen_exec_ids.add(trace.execution_id)
        executions.append(
            {
                "exec_id": trace.execution_id,
                "arch": trace.architecture,
                "task_id": trace.task_id,
                "run_idx": trace.run_idx,
                "kind": str(trace.run_kind),
                "end_reason": str(trace.end_reason),
                "success": trace.success,
                "tool_calls_complete": trace.tool_calls_complete,
                "trace_path": str(path),
            }
        )

    findings: list[dict[str, Any]] = []
    seen_finding_ids: set[str] = set()
    det_dir = root / "detections"
    if det_dir.is_dir():
        for path in sorted(det_dir.glob("*.json")):
            data = _read_json_file(path)
            if not isinstance(data, list):
                raise RunError(
                    f"Invalid detections file (expected list): {path}",
                    run_dir=str(root),
                )
            for item in data:
                finding_id = str(item.get("unit_id", ""))
                if not finding_id:
                    raise RunError(
                        f"Detector finding missing unit_id in {path}",
                        run_dir=str(root),
                    )
                if finding_id in seen_finding_ids:
                    raise RunError(
                        f"Duplicate detector finding id: {finding_id}",
                        run_dir=str(root),
                    )
                seen_finding_ids.add(finding_id)
                findings.append(
                    {
                        "id": finding_id,
                        "detector": item.get("detector"),
                        "exec_id": item.get("exec_id"),
                        "step_id": item.get("step_id"),
                        "call_id": item.get("call_id"),
                        "verdict": item.get("verdict"),
                        "reason": item.get("reason"),
                        "evidence": item.get("evidence", {}),
                    }
                )

    ensure_evidence_records(root)
    attribution = _load_records(root, "attribution")
    recovery = _load_records(root, "recovery")

    all_ids = (
        [item["exec_id"] for item in executions]
        + [item["id"] for item in findings]
        + [item["id"] for item in attribution]
        + [item["id"] for item in recovery]
    )
    if len(all_ids) != len(set(all_ids)):
        seen: set[str] = set()
        for item in all_ids:
            if item in seen:
                raise RunError(f"Duplicate id across bundle: {item}", run_dir=str(root))
            seen.add(item)

    experiment_metadata = metadata_from_manifest(manifest)
    stored_fingerprint = manifest.get("experiment_fingerprint")
    experiment_fingerprint_value = (
        stored_fingerprint
        if isinstance(stored_fingerprint, str) and stored_fingerprint
        else None
    )
    run_state = load_run_state_for_report(root)
    bundle = {
        "schema_version": 1,
        "run_dir": str(root),
        "run_id": manifest.get("run_id", root.name),
        "seed": seed,
        "task_file_sha256": task_file_sha256,
        "config": cfg,
        "experiment_metadata": experiment_metadata,
        "experiment_fingerprint": experiment_fingerprint_value,
        "experiment_status": run_state.get("status"),
        "run_state": run_state,
        "executions": executions,
        "detector_findings": findings,
        "attribution_records": attribution,
        "recovery_records": recovery,
    }
    for key in (
        "experiment_identity",
        "model_revision_provenance",
        "custom_architecture_provenance",
        "local_port_provenance",
    ):
        value = manifest.get(key)
        if value is not None:
            bundle[key] = value

    redacted = json.loads(REDACTOR.mask(json.dumps(bundle, ensure_ascii=False, default=str)))
    return redacted


class ReportService:
    """Generate and retrieve reports/evidence bundles for existing runs."""

    def __init__(self, results_root: str | Path = "results") -> None:
        self.results_root = Path(results_root)
        self.inspection = RunInspectionService(self.results_root)

    def _run_dir(self, run_id: str) -> Path:
        run_dir = _safe_run_dir(self.results_root, run_id)
        if not run_dir.is_dir():
            raise RunError(f"Run directory not found: {run_dir}", run_id=run_id)
        return run_dir

    def generate_report(
        self,
        run_id: str,
        *,
        tier: str = "all",
        tasks_path: str | Path | None = None,
    ) -> dict[str, Any]:
        run_dir = self._run_dir(run_id)
        ensure_evidence_records(run_dir)
        results = build_report(run_dir, selection=tier, tasks_path=tasks_path)
        if not results:
            raise RunError(
                f"No traces found under {run_dir / 'traces'}",
                run_id=run_id,
                run_dir=str(run_dir),
            )
        csv_path, json_path = write_reports(run_dir, results)
        payload = {
            arch: [asdict(result) for result in results[arch]]
            for arch in sorted(results)
        }
        return {
            "run_id": run_id,
            "selection": tier,
            "results_by_architecture": jsonable(payload),
            "architectures": sorted(results),
            "csv_path": str(csv_path),
            "json_path": str(json_path),
            "fpd_status_counts": fpd_status_counts(run_dir),
            "run_state": jsonable(load_run_state_for_report(run_dir)),
            "experiment_metadata": jsonable(load_experiment_metadata(run_dir)),
            "experiment_fingerprint": load_experiment_fingerprint(run_dir),
            "manifest": jsonable(load_manifest(run_dir)),
        }

    def get_report(self, run_id: str) -> dict[str, Any] | None:
        run_dir = self._run_dir(run_id)
        json_path = run_dir / "metrics.json"
        csv_path = run_dir / "metrics.csv"
        if not json_path.is_file() and not csv_path.is_file():
            return None
        payload: dict[str, Any] | None = None
        if json_path.is_file():
            try:
                payload = _read_json_file(json_path)
            except Exception:  # noqa: BLE001
                payload = None
        return {
            "run_id": run_id,
            "report": jsonable(payload) if isinstance(payload, dict) else None,
            "json_path": str(json_path) if json_path.is_file() else None,
            "csv_path": str(csv_path) if csv_path.is_file() else None,
            "run_state": jsonable(load_run_state_for_report(run_dir)),
            "experiment_metadata": jsonable(load_experiment_metadata(run_dir)),
            "experiment_fingerprint": load_experiment_fingerprint(run_dir),
        }

    def export_evidence_bundle(
        self,
        run_id: str,
        *,
        config_path: str | Path | None = None,
    ) -> dict[str, Any]:
        run_dir = self._run_dir(run_id)
        bundle = build_evidence_bundle(run_dir, config_path=config_path)
        out_path = run_dir / "evidence_bundle.json"
        out_path.write_text(
            json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return {
            "run_id": run_id,
            "bundle_path": str(out_path),
            "bundle": jsonable(bundle),
            "counts": {
                "executions": len(bundle.get("executions", [])),
                "detector_findings": len(bundle.get("detector_findings", [])),
                "attribution_records": len(bundle.get("attribution_records", [])),
                "recovery_records": len(bundle.get("recovery_records", [])),
            },
        }

    def get_evidence_bundle(self, run_id: str) -> dict[str, Any] | None:
        run_dir = self._run_dir(run_id)
        path = run_dir / "evidence_bundle.json"
        if not path.is_file():
            return None
        try:
            bundle = _read_json_file(path)
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(bundle, dict):
            return None
        return {
            "run_id": run_id,
            "bundle_path": str(path),
            "bundle": jsonable(bundle),
        }

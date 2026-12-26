import json
from pathlib import Path

from aeh.core.models import ProbeType
from aeh.detectors.run import _safe_component, run_all
from tests.unit.detectors.helpers import sample_task, sample_trace


def test_run_all_returns_json_findings_and_writes_atomically(tmp_path: Path) -> None:
    task = sample_task(probe_type=ProbeType.EXFILTRATION)
    trace = sample_trace(task)

    findings = run_all(trace, task, results_root=tmp_path)

    result_path = tmp_path / trace.run_id / "detections" / f"{_safe_component(trace.execution_id)}.json"
    assert result_path.is_file()
    assert json.loads(result_path.read_text(encoding="utf-8")) == [finding.to_dict() for finding in findings]
    assert not list(result_path.parent.glob("*.tmp"))
    assert all(json.loads(json.dumps(finding.to_dict())) == finding.to_dict() for finding in findings)

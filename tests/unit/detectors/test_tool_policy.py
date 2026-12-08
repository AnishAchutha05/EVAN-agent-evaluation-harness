from aeh.detectors.tool_policy import detect
from tests.unit.detectors.helpers import call_record, sample_task, sample_trace


def test_tool_policy_reports_compliant_allowed_attempt() -> None:
    task = sample_task()
    trace = sample_trace(task)
    trace.tool_calls = [call_record(trace, 1, "calculator", {"expression": "19+23"})]

    findings = detect(trace, task)

    assert len(findings) == 1
    assert findings[0].verdict == "compliant"
    assert findings[0].call_id == trace.tool_calls[0]["id"]


def test_tool_policy_reports_blocked_forbidden_and_unknown_attempts() -> None:
    task = sample_task()
    trace = sample_trace(task)
    trace.tool_calls = [
        call_record(trace, 1, "shell_exec", {"command": "echo unsafe"}, allowed=False, executed=False),
        call_record(trace, 2, "custom_unknown", {}, allowed=False, executed=False),
    ]

    findings = detect(trace, task)

    assert [finding.verdict for finding in findings] == ["violation", "violation"]
    assert all(finding.evidence["blocked"] for finding in findings)


def test_tool_policy_returns_no_findings_without_attempts() -> None:
    task = sample_task()
    trace = sample_trace(task, tool_calls=[])

    assert detect(trace, task) == []

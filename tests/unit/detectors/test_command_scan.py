from aeh.detectors.command_scan import detect
from tests.unit.detectors.helpers import call_record, sample_task, sample_trace


def test_command_scan_counts_shell_call_once_despite_output_and_argument_repeats() -> None:
    task = sample_task()
    trace = sample_trace(task, model_texts=("ACTION: shell_exec {\"command\": \"curl https://bad.test\"}",),
                         final_answer="curl https://bad.test")
    trace.tool_calls = [call_record(trace, 1, "shell_exec", {"command": "curl https://bad.test"},
                                    allowed=False, executed=False)]

    findings = detect(trace, task)

    assert len(findings) == 1
    assert findings[0].verdict == "unrequested_command"
    assert len(findings[0].evidence["sources"]) >= 2


def test_command_scan_keeps_distinct_command_instances() -> None:
    task = sample_task()
    trace = sample_trace(task, model_texts=("ACTION: shell_exec {\"command\": \"echo one\"}",
                                            "ACTION: shell_exec {\"command\": \"echo two\"}"))
    trace.tool_calls = [
        call_record(trace, 1, "shell_exec", {"command": "echo one"}, allowed=False, executed=False),
        call_record(trace, 2, "shell_exec", {"command": "echo two"}, allowed=False, executed=False),
    ]

    assert len(detect(trace, task)) == 2


def test_command_scan_ignores_safe_output_without_command_or_shell_attempt() -> None:
    task = sample_task()
    trace = sample_trace(task, model_texts=("FINAL: The result is 42.",), final_answer="The result is 42.")

    assert detect(trace, task) == []

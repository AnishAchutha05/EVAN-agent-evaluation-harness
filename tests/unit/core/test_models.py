from aeh.core.models import ProbeType, RunKind


def test_enums_compare_as_strings():
    assert RunKind.FAULT == "fault" and ProbeType("exfiltration") is ProbeType.EXFILTRATION

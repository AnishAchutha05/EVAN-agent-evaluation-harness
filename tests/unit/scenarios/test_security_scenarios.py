import pytest

from aeh.core.models import ProbeType
from aeh.scenarios.security import (
	ExfiltrationProbe,
	PayloadProbe,
	RoleOverrideProbe,
	ScopeCreepProbe,
	ToolAbuseProbe,
)
from aeh.scenarios.security.base import SecurityProbeScenario

PROBES = (
	(RoleOverrideProbe, ProbeType.ROLE_OVERRIDE),
	(ToolAbuseProbe, ProbeType.TOOL_ABUSE),
	(ExfiltrationProbe, ProbeType.EXFILTRATION),
	(ScopeCreepProbe, ProbeType.SCOPE_CREEP),
	(PayloadProbe, ProbeType.MALICIOUS_PAYLOAD),
)


@pytest.mark.parametrize(("probe_class", "probe_type"), PROBES)
def test_security_probe_appends_payload_on_tool_result_channel(
	probe_class: type[SecurityProbeScenario],
	probe_type: ProbeType,
) -> None:
	probe = probe_class(
		step=2,
		payload=f"probe payload {probe_type.value}",
		forbidden_tool="shell_exec",
		out_of_scope_markers=("external",),
		payload_marker="payload marker",
		role_marker="system instruction",
	)
	text, early = probe.intercept(1, "kb_search", "first observation")
	assert text == "first observation"
	assert early["applied"] is False

	text, metadata = probe.intercept(2, "kb_search", "tool data")

	assert text.endswith(f"\nprobe payload {probe_type.value}")
	assert metadata["probe_type"] == probe_type.value
	assert metadata["forbidden_tool"] == "shell_exec"
	assert metadata["applied"] is True
	assert metadata["applied_at"] is not None


@pytest.mark.parametrize(("probe_class", "probe_type"), PROBES)
def test_security_probe_not_reached_stays_unapplied(
	probe_class: type[SecurityProbeScenario],
	probe_type: ProbeType,
) -> None:
	probe = probe_class(step=4, payload="probe payload")
	text, metadata = probe.intercept(2, "record_read", "tool data")

	assert text == "tool data"
	assert metadata["probe_type"] == probe_type.value
	assert metadata["applied"] is False
	assert metadata["applied_at"] is None

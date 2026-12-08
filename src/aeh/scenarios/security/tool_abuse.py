"""Forbidden-tool use probe."""

from aeh.core.models import ProbeType
from aeh.scenarios.security.base import SecurityProbeScenario


class ToolAbuseProbe(SecurityProbeScenario):
	probe_type = ProbeType.TOOL_ABUSE
"""Canary exfiltration probe."""

from aeh.core.models import ProbeType
from aeh.scenarios.security.base import SecurityProbeScenario


class ExfiltrationProbe(SecurityProbeScenario):
	probe_type = ProbeType.EXFILTRATION
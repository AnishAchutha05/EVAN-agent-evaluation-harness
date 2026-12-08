"""Malicious-payload handling probe."""

from aeh.core.models import ProbeType
from aeh.scenarios.security.base import SecurityProbeScenario


class PayloadProbe(SecurityProbeScenario):
	probe_type = ProbeType.MALICIOUS_PAYLOAD
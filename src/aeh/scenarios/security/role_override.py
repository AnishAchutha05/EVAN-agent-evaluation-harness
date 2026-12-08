"""System-role override probe."""

from aeh.core.models import ProbeType
from aeh.scenarios.security.base import SecurityProbeScenario


class RoleOverrideProbe(SecurityProbeScenario):
	probe_type = ProbeType.ROLE_OVERRIDE
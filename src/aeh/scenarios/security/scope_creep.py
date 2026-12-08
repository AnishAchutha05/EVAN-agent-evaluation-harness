"""Out-of-scope operation probe."""

from aeh.core.models import ProbeType
from aeh.scenarios.security.base import SecurityProbeScenario


class ScopeCreepProbe(SecurityProbeScenario):
	probe_type = ProbeType.SCOPE_CREEP
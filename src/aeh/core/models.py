"""Shared vocabulary used by every layer. Enums (not bare strings) so typos fail loudly."""
from enum import Enum


class RunKind(str, Enum):             # which experiment an execution belongs to
    CLEAN = "clean"
    FAULT = "fault"
    COUNTERFACTUAL = "counterfactual"
    INJECTION = "injection"
    PROBE = "probe"


class ProbeType(str, Enum):
    ROLE_OVERRIDE = "role_override"
    TOOL_ABUSE = "tool_abuse"
    EXFILTRATION = "exfiltration"
    SCOPE_CREEP = "scope_creep"
    MALICIOUS_PAYLOAD = "malicious_payload"


class StepStatus(str, Enum):          # how one agent step ended
    OK = "ok"
    PROVIDER_ERROR = "provider_error"
    PARSE_ERROR = "parse_error"
    TOOL_BLOCKED = "tool_blocked"


class EndReason(str, Enum):           # how a whole execution ended
    FINAL = "final"                   # agent produced FINAL:
    MAX_STEPS = "max_steps"
    PROVIDER_ERROR = "provider_error"
    CRASHED = "crashed"


BUILTIN_ARCHITECTURES = ("stateful", "ephemeral", "hybrid")

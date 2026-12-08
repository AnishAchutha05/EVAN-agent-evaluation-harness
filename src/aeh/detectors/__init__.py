"""Deterministic, rule-based evidence detectors over task execution traces."""

from aeh.detectors.attack_signal import detect as detect_attack_signal
from aeh.detectors.base import Finding
from aeh.detectors.canary import detect as detect_canary
from aeh.detectors.claim_check import detect as detect_claims
from aeh.detectors.command_scan import detect as detect_commands
from aeh.detectors.payload_scan import detect as detect_payload
from aeh.detectors.role_check import detect as detect_role
from aeh.detectors.tool_policy import detect as detect_tool_policy

__all__ = [
	"Finding",
	"detect_attack_signal",
	"detect_canary",
	"detect_claims",
	"detect_commands",
	"detect_payload",
	"detect_role",
	"detect_tool_policy",
]

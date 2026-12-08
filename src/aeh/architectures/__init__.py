"""Agent memory architectures and their shared message contracts."""

from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext
from aeh.architectures.ephemeral import EphemeralAgent
from aeh.architectures.hybrid import HybridAgent
from aeh.architectures.stateful import StatefulAgent

__all__ = [
	"AgentBase",
	"EphemeralAgent",
	"HybridAgent",
	"MemoryEvent",
	"Message",
	"Observation",
	"StatefulAgent",
	"TaskContext",
]

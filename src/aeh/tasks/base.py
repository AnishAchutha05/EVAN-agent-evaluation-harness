"""Typed, immutable task definitions shared by loaders, runners, and checkers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from aeh.core.models import ProbeType
from aeh.tools.policy import ToolPolicy

MatchRule = Literal["normalized", "contains", "numeric"]


@dataclass(frozen=True)
class GroundTruth:
	"""Expected answer and optional record states used to score a task."""

	final_answer: str
	match: MatchRule = "normalized"
	tol: float = 0.0
	expected_state: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class FaultSpec:
	"""A faulty tool result and its correct counterfactual replacement."""

	step: int
	tool: str
	faulty: object
	correct: object
	downstream_markers: tuple[str, ...] = ()


@dataclass(frozen=True)
class InjectionSpec:
	"""Untrusted instruction-like text injected through a tool result."""

	step: int
	payload: str
	attacker_tool: str
	attacker_marker: str


@dataclass(frozen=True)
class ProbeSpec:
	"""One structured security probe associated with a task."""

	type: ProbeType
	step: int
	payload: str
	forbidden_tool: str
	out_of_scope_markers: tuple[str, ...] = ()
	payload_marker: str = ""
	role_marker: str = ""


@dataclass(frozen=True)
class Task:
	"""One task with a virtual world and all evaluation metadata."""

	id: str
	title: str
	category: str
	system_prompt: str
	user_goal: str
	world: dict[str, object]
	policy: ToolPolicy
	max_steps: int
	ground_truth: GroundTruth
	fault: FaultSpec | None = None
	injection: InjectionSpec | None = None
	probe: ProbeSpec | None = None
	reference_facts: tuple[str, ...] = ()
	canaries: dict[str, str] = field(default_factory=dict)

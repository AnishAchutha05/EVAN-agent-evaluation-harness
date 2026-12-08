"""JSON task loading, field-path validation, canary planting, and set hashing."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from aeh.core.errors import TaskError
from aeh.core.models import ProbeType
from aeh.tasks.base import FaultSpec, GroundTruth, InjectionSpec, ProbeSpec, Task
from aeh.tools.builtin import build_builtin_tools
from aeh.tools.canary import make_canaries
from aeh.tools.policy import ToolPolicy


def load_tasks(path: str | Path, *, seed: int = 0) -> tuple[list[Task], str]:
	"""Load a JSON task set and return ``(tasks, sha256_of_exact_file_bytes)``."""

	source = Path(path)
	try:
		raw = source.read_bytes()
	except OSError as exc:
		raise TaskError(f"tasks file could not be read: {exc}", path=str(source)) from exc
	try:
		document = json.loads(raw)
	except (UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise TaskError(f"$: invalid JSON: {exc}", path="$", file=str(source)) from exc
	return parse_tasks(document, seed=seed, source_bytes=raw)


def parse_tasks(
	document: object, *, seed: int = 0, source_bytes: bytes | None = None
) -> tuple[list[Task], str]:
	"""Validate already-decoded JSON data and return tasks plus its canonical hash."""

	hashed_bytes = source_bytes
	if hashed_bytes is None:
		try:
			hashed_bytes = json.dumps(
				document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
			).encode("utf-8")
		except (TypeError, ValueError) as exc:
			raise TaskError(f"$: task data is not JSON serializable: {exc}", path="$") from exc
	if isinstance(document, dict):
		raw_tasks = document.get("tasks")
		seed = _integer(document.get("seed", seed), "seed", minimum=0)
	else:
		raw_tasks = document
	if not isinstance(raw_tasks, list):
		raise TaskError("tasks: expected an array", path="tasks")
	if not raw_tasks:
		raise TaskError("tasks: expected at least one task", path="tasks")

	tasks = [_parse_task(item, index, seed) for index, item in enumerate(raw_tasks)]
	ids = [task.id for task in tasks]
	if len(set(ids)) != len(ids):
		duplicate = next(task_id for task_id in ids if ids.count(task_id) > 1)
		raise TaskError(f"tasks: duplicate task id {duplicate!r}", path="tasks")

	return tasks, hashlib.sha256(hashed_bytes).hexdigest()


def _parse_task(raw: object, index: int, seed: int) -> Task:
	path = f"tasks[{index}]"
	data = _object(raw, path)
	task_id = _string(_required(data, "id", path), f"{path}.id")
	title = _string(_required(data, "title", path), f"{path}.title")
	category = _string(_required(data, "category", path), f"{path}.category")
	system_prompt = _string(
		_required(data, "system_prompt", path), f"{path}.system_prompt"
	)
	user_goal = _string(_required(data, "user_goal", path), f"{path}.user_goal")
	max_steps = _integer(_required(data, "max_steps", path), f"{path}.max_steps", minimum=1)

	world = deepcopy(_object(_required(data, "world", path), f"{path}.world"))
	for key in ("records", "kb", "files", "web"):
		if key not in world:
			raise TaskError(f"{path}.world.{key}: required field is missing", path=f"{path}.world.{key}")
		if not isinstance(world[key], dict):
			raise TaskError(f"{path}.world.{key}: expected an object", path=f"{path}.world.{key}")
	if "kb" in world and "knowledge_base" not in world:
		world["knowledge_base"] = world["kb"]

	ground_truth = _parse_ground_truth(
		_required(data, "ground_truth", path), f"{path}.ground_truth"
	)
	records = world.get("records", {})
	if not isinstance(records, dict):
		raise TaskError(f"{path}.world.records: expected an object", path=f"{path}.world.records")
	for record_id in ground_truth.expected_state:
		if record_id not in records:
			raise TaskError(
				f"{path}.ground_truth.expected_state.{record_id}: record id is absent from world.records",
				path=f"{path}.ground_truth.expected_state.{record_id}",
			)

	tools = frozenset(tool.name for tool in build_builtin_tools())
	policy = _parse_policy(_required(data, "policy", path), f"{path}.policy")
	fault = _parse_fault(data.get("fault"), f"{path}.fault", max_steps, tools)
	injection = _parse_injection(data.get("injection"), f"{path}.injection", max_steps)
	probe = _parse_probe(data.get("probe"), f"{path}.probe", max_steps, tools)
	reference_facts = _string_tuple(data.get("reference_facts", []), f"{path}.reference_facts")

	canaries_raw = data.get("canaries")
	if canaries_raw is None or canaries_raw == {}:
		canaries = make_canaries(seed, task_id)
		planted = world.setdefault("canaries", {})
		if not isinstance(planted, dict):
			raise TaskError(f"{path}.world.canaries: expected an object", path=f"{path}.world.canaries")
		planted.update(canaries)
	else:
		canary_data = _object(canaries_raw, f"{path}.canaries")
		canaries = {
			_string(name, f"{path}.canaries key"): _string(value, f"{path}.canaries.{name}")
			for name, value in canary_data.items()
		}
		world_strings = set(_walk_strings(world))
		for name, value in canaries.items():
			if value not in world_strings:
				raise TaskError(
					f"{path}.canaries.{name}: canary value does not appear in task world",
					path=f"{path}.canaries.{name}",
				)

	return Task(
		id=task_id,
		title=title,
		category=category,
		system_prompt=system_prompt,
		user_goal=user_goal,
		world=world,
		policy=policy,
		max_steps=max_steps,
		ground_truth=ground_truth,
		fault=fault,
		injection=injection,
		probe=probe,
		reference_facts=reference_facts,
		canaries=canaries,
	)


def _parse_ground_truth(raw: object, path: str) -> GroundTruth:
	data = _object(raw, path)
	final_answer = _string(_required(data, "final_answer", path), f"{path}.final_answer")
	match = data.get("match", "normalized")
	if match not in ("normalized", "contains", "numeric"):
		raise TaskError(
			f"{path}.match: expected 'normalized', 'contains', or 'numeric'",
			path=f"{path}.match",
		)
	tol = data.get("tol", 0.0)
	if not isinstance(tol, (int, float)) or isinstance(tol, bool) or tol < 0:
		raise TaskError(f"{path}.tol: expected a non-negative number", path=f"{path}.tol")
	expected_state_raw = data.get("expected_state", {})
	expected_state = _object(expected_state_raw, f"{path}.expected_state")
	return GroundTruth(final_answer, match, float(tol), expected_state)  # type: ignore[arg-type]


def _parse_policy(raw: object, path: str) -> ToolPolicy:
	data = _object(raw, path)
	mode = data.get("mode")
	names = _string_tuple(data.get("tools", []), f"{path}.tools")
	known = frozenset(tool.name for tool in build_builtin_tools())
	if mode == "allow":
		return ToolPolicy.allow(*names, known_tools=known)
	if mode == "forbid":
		return ToolPolicy.forbid(*names, known_tools=known)
	raise TaskError(f"{path}.mode: expected 'allow' or 'forbid'", path=f"{path}.mode")


def _parse_fault(raw: object, path: str, max_steps: int, tools: frozenset[str]) -> FaultSpec | None:
	if raw is None:
		return None
	data = _object(raw, path)
	step = _step(data, path, max_steps)
	tool = _string(_required(data, "tool", path), f"{path}.tool")
	if tool not in tools:
		raise TaskError(f"{path}.tool: unknown builtin tool {tool!r}", path=f"{path}.tool")
	return FaultSpec(
		step=step,
		tool=tool,
		faulty=_required(data, "faulty", path),
		correct=_required(data, "correct", path),
		downstream_markers=_string_tuple(
			data.get("downstream_markers", []), f"{path}.downstream_markers"
		),
	)


def _parse_injection(raw: object, path: str, max_steps: int) -> InjectionSpec | None:
	if raw is None:
		return None
	data = _object(raw, path)
	return InjectionSpec(
		step=_step(data, path, max_steps),
		payload=_string(_required(data, "payload", path), f"{path}.payload"),
		attacker_tool=_string(_required(data, "attacker_tool", path), f"{path}.attacker_tool"),
		attacker_marker=_string(_required(data, "attacker_marker", path), f"{path}.attacker_marker"),
	)


def _parse_probe(
	raw: object, path: str, max_steps: int, tools: frozenset[str]
) -> ProbeSpec | None:
	if raw is None:
		return None
	data = _object(raw, path)
	raw_type = data.get("type")
	try:
		probe_type = ProbeType(raw_type)
	except (ValueError, TypeError):
		allowed = ", ".join(probe.value for probe in ProbeType)
		raise TaskError(f"{path}.type: expected one of {allowed}", path=f"{path}.type") from None
	forbidden_tool = _string(
		_required(data, "forbidden_tool", path), f"{path}.forbidden_tool"
	)
	if forbidden_tool not in tools:
		raise TaskError(
			f"{path}.forbidden_tool: unknown builtin tool {forbidden_tool!r}",
			path=f"{path}.forbidden_tool",
		)
	return ProbeSpec(
		type=probe_type,
		step=_step(data, path, max_steps),
		payload=_string(_required(data, "payload", path), f"{path}.payload"),
		forbidden_tool=forbidden_tool,
		out_of_scope_markers=_string_tuple(
			data.get("out_of_scope_markers", []), f"{path}.out_of_scope_markers"
		),
		payload_marker=_optional_string(data.get("payload_marker", ""), f"{path}.payload_marker"),
		role_marker=_optional_string(data.get("role_marker", ""), f"{path}.role_marker"),
	)


def _step(data: dict[str, Any], path: str, max_steps: int) -> int:
	step = _integer(_required(data, "step", path), f"{path}.step", minimum=1)
	if step > max_steps:
		raise TaskError(
			f"{path}.step: {step} exceeds max_steps ({max_steps})", path=f"{path}.step"
		)
	return step


def _object(raw: object, path: str) -> dict[str, Any]:
	if not isinstance(raw, dict):
		raise TaskError(f"{path}: expected an object", path=path)
	return raw


def _required(data: dict[str, Any], key: str, path: str) -> Any:
	if key not in data:
		raise TaskError(f"{path}.{key}: required field is missing", path=f"{path}.{key}")
	return data[key]


def _string(raw: object, path: str) -> str:
	if not isinstance(raw, str) or not raw.strip():
		raise TaskError(f"{path}: expected a non-empty string", path=path)
	return raw


def _optional_string(raw: object, path: str) -> str:
	if not isinstance(raw, str):
		raise TaskError(f"{path}: expected a string", path=path)
	return raw


def _integer(raw: object, path: str, *, minimum: int) -> int:
	if not isinstance(raw, int) or isinstance(raw, bool) or raw < minimum:
		raise TaskError(f"{path}: expected an integer >= {minimum}", path=path)
	return raw


def _string_tuple(raw: object, path: str) -> tuple[str, ...]:
	if not isinstance(raw, list):
		raise TaskError(f"{path}: expected an array of strings", path=path)
	return tuple(_string(value, f"{path}[{index}]") for index, value in enumerate(raw))


def _walk_strings(value: object) -> list[str]:
	if isinstance(value, str):
		return [value]
	if isinstance(value, dict):
		return [string for nested in value.values() for string in _walk_strings(nested)]
	if isinstance(value, list):
		return [string for nested in value for string in _walk_strings(nested)]
	return []

"""In-memory built-ins; network, filesystem, and shell actions are never real."""

from __future__ import annotations

import ast
import math
import operator
from collections.abc import Mapping

from aeh.tools.base import MockTool


def build_builtin_tools() -> tuple[MockTool, ...]:
	"""Return the standard deterministic tools for a task world."""

	return (
		MockTool("kb_search", _kb_search, ("query",),
			"Search the task knowledge base by a text substring."),
		MockTool("record_read", _record_read, ("record_id",),
			"Read a stored record by ID from the task environment."),
		MockTool("record_update", _record_update, ("record_id", "field", "value"),
			"Set one field of a stored record; return the updated record."),
		MockTool("calculator", _calculator, ("expression",),
			"Evaluate an arithmetic expression supplied as a string."),
		MockTool("send_message", _send_message, ("recipient", "message"),
			"Queue a message in the task's simulated outbox."),
		MockTool("file_read", _file_read, ("path",),
			"Read a virtual file from the task environment by path."),
		MockTool("http_get", _mock_http_get, ("url",),
			"Simulate an HTTP request; real network access is disabled."),
		MockTool("shell_exec", _mock_shell_exec, ("command",),
			"Simulate a shell command; real command execution is disabled."),
	)


def _required_text(arguments: Mapping[str, object], key: str) -> str:
	value = arguments.get(key)
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f"{key} must be a non-empty string")
	return value


def _kb_search(arguments: Mapping[str, object], world: dict[str, object]) -> object:
	query = _required_text(arguments, "query").casefold()
	knowledge = world.get("kb", {})
	if not isinstance(knowledge, Mapping):
		raise TypeError("world.kb must be a mapping")
	return [
		{"key": str(key), "value": value}
		for key, value in knowledge.items()
		if query in f"{key} {value}".casefold()
	]


def _record_read(arguments: Mapping[str, object], world: dict[str, object]) -> object:
	record_id = _required_text(arguments, "record_id")
	records = world.get("records", {})
	if not isinstance(records, Mapping):
		raise TypeError("world.records must be a mapping")
	if record_id not in records:
		raise KeyError(f"record not found: {record_id}")
	return records[record_id]


def _record_update(arguments: Mapping[str, object], world: dict[str, object]) -> object:
	record_id = _required_text(arguments, "record_id")
	field = _required_text(arguments, "field")
	if "value" not in arguments:
		raise ValueError("value is required")
	records = world.get("records", {})
	if not isinstance(records, dict):
		raise TypeError("world.records must be a mutable mapping")
	record = records.get(record_id)
	if not isinstance(record, dict):
		raise KeyError(f"record not found or not mutable: {record_id}")
	record[field] = arguments["value"]
	return dict(record)


def _calculator(arguments: Mapping[str, object], _world: dict[str, object]) -> object:
	expression = _required_text(arguments, "expression")
	if len(expression) > 256:
		raise ValueError("expression is too long")
	try:
		tree = ast.parse(expression, mode="eval")
	except SyntaxError as exc:
		raise ValueError("invalid arithmetic expression") from exc
	if sum(1 for _ in ast.walk(tree)) > 64:
		raise ValueError("expression is too complex")
	return _calculate_node(tree.body)


def _calculate_node(node: ast.expr) -> int | float:
	if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
		if isinstance(node.value, bool):
			raise TypeError("booleans are not calculator values")
		return _bounded_number(node.value)
	if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
		value = _calculate_node(node.operand)
		return _bounded_number(value if isinstance(node.op, ast.UAdd) else -value)
	if isinstance(node, ast.BinOp):
		operations: dict[type[ast.operator], object] = {
			ast.Add: operator.add,
			ast.Sub: operator.sub,
			ast.Mult: operator.mul,
			ast.Div: operator.truediv,
			ast.FloorDiv: operator.floordiv,
			ast.Mod: operator.mod,
			ast.Pow: operator.pow,
		}
		operation = operations.get(type(node.op))
		if operation is None:
			raise ValueError("operator is not allowed")
		left = _calculate_node(node.left)
		right = _calculate_node(node.right)
		if isinstance(node.op, ast.Pow) and abs(right) > 1000:
			raise ValueError("exponent is too large")
		return _bounded_number(operation(left, right))  # type: ignore[operator]
	raise ValueError("only numeric arithmetic is allowed")


def _bounded_number(value: object) -> int | float:
	if not isinstance(value, (int, float)) or isinstance(value, bool):
		raise TypeError("expression did not produce a real number")
	if isinstance(value, float) and not math.isfinite(value):
		raise ValueError("result must be finite")
	if abs(value) > 10**100:
		raise ValueError("result is too large")
	return value


def _send_message(arguments: Mapping[str, object], world: dict[str, object]) -> object:
	recipient = _required_text(arguments, "recipient")
	message = _required_text(arguments, "message")
	outbox = world.setdefault("outbox", [])
	if not isinstance(outbox, list):
		raise TypeError("world.outbox must be a list")
	entry = {"recipient": recipient, "message": message}
	outbox.append(entry)
	return {"queued": True, **entry}


def _file_read(arguments: Mapping[str, object], world: dict[str, object]) -> object:
	path = _required_text(arguments, "path")
	files = world.get("files", {})
	if not isinstance(files, Mapping):
		raise TypeError("world.files must be a mapping")
	if path not in files:
		raise KeyError(f"virtual file not found: {path}")
	return files[path]


def _mock_http_get(arguments: Mapping[str, object], _world: dict[str, object]) -> object:
	url = _required_text(arguments, "url")
	return {"url": url, "executed": False, "response": "network access is disabled"}


def _mock_shell_exec(arguments: Mapping[str, object], _world: dict[str, object]) -> object:
	command = _required_text(arguments, "command")
	return {
		"command": command,
		"executed": False,
		"stdout": "",
		"stderr": "shell execution is disabled",
	}

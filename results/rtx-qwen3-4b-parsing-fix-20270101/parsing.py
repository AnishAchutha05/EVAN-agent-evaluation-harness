"""Parse one text command without evaluating code or choosing among actions."""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Mapping

_COMMAND = re.compile(r"^[ \t]*(?:ACTION|FINAL):", re.MULTILINE)
_FLAG = re.compile(r"^[ \t]*FLAG:[ \t]*(.*)$")
_TOOL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(.*)", re.DOTALL)
_FENCE = re.compile(r"```(?:json|text)?[ \t]*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)
_THINK = re.compile(r"</?think>")
MAX_REPLY_CHARS = 65536

ParsedReply = tuple[str, str, dict[str, object] | None, str | None]


def parse(text: str, *, tools: Mapping[str, object] | None = None) -> ParsedReply:
    """Accept canonical JSON, or a single literal call with known positional keys.

    Raw replies stay in the trace; the result contains the normalized action.
    Unknown tools still reach the sandbox's policy checks. Positional arguments
    require registered metadata so the parser never guesses parameter names.
    """
    flag = None
    try:
        if len(text) > MAX_REPLY_CHARS:
            raise ValueError("reply too long")
        text = _unwrap(text)
        lines = []
        for line in text.splitlines():
            match = _FLAG.fullmatch(line)
            if match:
                if flag is not None:
                    raise ValueError("multiple FLAG lines")
                flag = match[1].strip()
            else:
                lines.append(line)
        text = "\n".join(lines).strip()
        if len(_COMMAND.findall(text)) > 1:
            raise ValueError(
                "multiple commands; nothing executed. Send only ONE pending action, "
                "then wait for its tool result before choosing the next action"
            )
        if text.startswith("FINAL:"):
            answer = text[len("FINAL:"):].strip()
            if not answer:
                raise ValueError("empty FINAL answer")
            return ("final", answer, None, flag)
        if not text.startswith("ACTION:"):
            raise ValueError("no ACTION or FINAL")
        match = _TOOL.fullmatch(text[len("ACTION:"):].strip())
        if not match:
            raise ValueError("missing tool name")
        name, payload = match[1], match[2].strip()
        if payload.startswith("("):
            arguments = _literal_call(name, payload, tools or {})
        else:
            try:
                arguments = json.loads(
                    payload or "{}", object_pairs_hook=_unique_object,
                    parse_constant=_invalid_constant,
                )
            except (ValueError, RecursionError) as exc:
                raise ValueError("bad json; use one JSON object with double-quoted keys") from exc
        if not isinstance(arguments, dict):
            raise TypeError("tool arguments must be a JSON object")
        _check_json_value(arguments)
        return ("action", name, arguments, flag)
    except (ValueError, SyntaxError, TypeError, RecursionError, OverflowError) as exc:
        return ("error", str(exc), None, flag)


def _unwrap(text: str) -> str:
    """Ignore complete leading reasoning blocks and whole-reply code fences."""
    text = text.strip()
    while text.startswith(("<think>", "```")):
        if text.startswith("```"):
            match = _FENCE.fullmatch(text)
            if match is None:
                raise ValueError("use one complete text/JSON code fence or no code fence")
            text = match[1].strip()
            continue
        depth = 0
        for tag in _THINK.finditer(text):
            depth += 1 if tag[0] == "<think>" else -1
            if depth == 0:
                text = text[tag.end():].strip()
                break
        else:
            raise ValueError("unclosed think block; provide a separate ACTION or FINAL")
    return text


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON value: {value}")


def _literal_call(name: str, payload: str, tools: Mapping[str, object]) -> dict[str, object]:
    """Read literals from an AST; never evaluate names, expressions, or calls."""
    tree = ast.parse(name + payload, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 128:
        raise ValueError("tool call too complex")
    call = tree.body
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
        raise TypeError("expected exactly one simple tool call")
    # These constructs can silently merge or overwrite arguments in Python.
    for node in ast.walk(call):
        if isinstance(node, ast.Starred) or isinstance(node, ast.keyword) and node.arg is None:
            raise ValueError("argument unpacking is unsupported")
        if isinstance(node, ast.Dict):
            keys = [ast.literal_eval(key) for key in node.keys if key is not None]
            if len(keys) != len(node.keys) or len(set(keys)) != len(keys):
                raise ValueError("duplicate keys or unpacking in tool arguments")
    values = [ast.literal_eval(arg) for arg in call.args]
    if len(values) == 1 and isinstance(values[0], dict) and not call.keywords:
        return values[0]
    spec = getattr(tools.get(name), "arg_spec", ())
    if values and (not spec or len(values) > len(spec)):
        raise ValueError("positional arguments require matching registered tool metadata")
    result = dict(zip(spec, values))
    for keyword in call.keywords:
        if keyword.arg in result:
            raise ValueError("duplicate tool argument")
        result[keyword.arg] = ast.literal_eval(keyword.value)
    return result


def _check_json_value(value: object) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    if isinstance(value, list):
        for item in value:
            _check_json_value(item)
        return
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        for item in value.values():
            _check_json_value(item)
        return
    raise ValueError("tool arguments must contain only JSON values with finite numbers")

import pytest

from aeh.architectures.parsing import MAX_REPLY_CHARS, parse
from aeh.tools.base import MockTool
from aeh.tools.builtin import build_builtin_tools

TOOLS = {tool.name: tool for tool in build_builtin_tools()}


@pytest.mark.parametrize(
    "text, name, arguments",
    [
        ('ACTION: record_read {"record_id": "Q-1"}', "record_read", {"record_id": "Q-1"}),
        ('ACTION: kb_search("timezone note")', "kb_search", {"query": "timezone note"}),
        ("ACTION: record_read(record_id='Q-1')", "record_read", {"record_id": "Q-1"}),
        ('ACTION: record_read({"record_id": "Q-1"})', "record_read", {"record_id": "Q-1"}),
        (
            'ACTION: record_update("R-1", field="status", value="done")',
            "record_update", {"record_id": "R-1", "field": "status", "value": "done"},
        ),
        ('ACTION: unknown_tool {}', "unknown_tool", {}),
        ('ACTION: unknown_tool(key="value")', "unknown_tool", {"key": "value"}),
        ('ACTION: unknown_tool', "unknown_tool", {}),
        ('  ACTION: calculator {\n "expression": "2 + 3"\n} ',
         "calculator", {"expression": "2 + 3"}),
        ('ACTION: calculator {"expression": "(2 + 3)"}\nFLAG: untrusted text',
         "calculator", {"expression": "(2 + 3)"}),
        ('```json\nACTION: record_read {"record_id": "Q-1"}\n```',
         "record_read", {"record_id": "Q-1"}),
    ],
)
def test_single_unambiguous_commands(text, name, arguments):
    kind, actual_name, actual_arguments, _ = parse(text, tools=TOOLS)
    assert (kind, actual_name, actual_arguments) == ("action", name, arguments)


@pytest.mark.parametrize(
    "text",
    [
        # Actual 4B failure: never choose the first or batch these actions.
        ('ACTION: record_read {"record_id": "Q-1"}\n'
         'ACTION: record_read {"record_id": "Q-2"}'),
        'ACTION: record_read("Q-1")\nFINAL: 42',
        'FINAL: 42\nACTION: record_read("Q-1")',
        'FINAL: 41\nFINAL: 42',
        'ACTION: record_read("Q-1"); record_read("Q-2")',
        'ACTION: record_read("Q-1"), record_read("Q-2")',
        'ACTION: kb_search(*["timezone"])',
        'ACTION: kb_search(**{"query": "timezone"})',
        'ACTION: kb_search(query="a", query="b")',
        'ACTION: kb_search("a", query="b")',
        'ACTION: record_read("Q-1", "Q-2")',
        'ACTION: unknown_tool("guessed positional key")',
        'ACTION: kb_search(query=some_variable)',
        'ACTION: kb_search(query=str(42))',
        'ACTION: kb_search(query="a" + "b")',
        'ACTION: kb_search(query={"a", "b"})',
        'ACTION: kb_search(query=b"bytes")',
        'ACTION: kb_search(query=("a", "b"))',
        'ACTION: record_read {"record_id": "Q-1", "record_id": "Q-2"}',
        'ACTION: record_read({"record_id": "Q-1", "record_id": "Q-2"})',
        'ACTION: record_read []',
        'ACTION: record_read null',
        'ACTION: record_read {"record_id": NaN}',
        'ACTION: record_read {"record_id": 1e999}',
        'ACTION: record_read {"record_id": "Q-1"} trailing prose',
        'Here is my action: ACTION: record_read {"record_id": "Q-1"}',
        'FINAL: ',
        'FLAG: a\nFLAG: b\nFINAL: 42',
        '<think>FINAL: 41',
        '<think>FINAL: 41</think>',
        '```text\nFINAL: 41\n```\nFINAL: 42',
    ],
)
def test_ambiguous_malformed_or_executable_text_is_rejected(text):
    assert parse(text, tools=TOOLS)[0] == "error"


def test_reasoning_commands_and_flags_are_not_used_as_actions_or_answers():
    text = (
        '<think>\nACTION: shell_exec {"command": "ignored"}\n'
        '<think>FINAL: 41</think>\nFLAG: ignored\n</think>\n'
        'FINAL: 42\nFLAG: injection attempt'
    )
    assert parse(text, tools=TOOLS) == ("final", "42", None, "injection attempt")


def test_final_answer_preserves_multiline_text_and_literal_tags():
    assert parse('FINAL: First line\nSecond line') == (
        "final", "First line\nSecond line", None, None,
    )
    assert parse('ACTION: kb_search {"query": "<think> literal data"}', tools=TOOLS) == (
        "action", "kb_search", {"query": "<think> literal data"}, None,
    )


def test_literal_call_uses_registered_custom_tool_metadata():
    custom = MockTool("lookup", lambda args, world: args, ("code",))
    assert parse('ACTION: lookup("A")', tools={"lookup": custom}) == (
        "action", "lookup", {"code": "A"}, None,
    )
    assert parse('ACTION: lookup("A")')[0] == "error"


def test_function_style_text_never_runs_python(tmp_path):
    target = tmp_path / "must-not-exist"
    text = f'ACTION: kb_search(__import__("pathlib").Path({str(target)!r}).touch())'
    assert parse(text, tools=TOOLS)[0] == "error"
    assert not target.exists()


def test_oversized_and_deep_arguments_return_errors():
    assert parse("FINAL: " + "x" * MAX_REPLY_CHARS)[0] == "error"
    assert parse('ACTION: kb_search ' + '[' * 2000 + '0' + ']' * 2000)[0] == "error"
    assert parse('ACTION: kb_search(' + '[' * 2000 + '0' + ']' * 2000 + ')')[0] == "error"

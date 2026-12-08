import pytest

from aeh.tools.base import MockTool, ToolCall


def test_mock_tool_passes_arguments_and_world_to_handler() -> None:
    tool = MockTool("echo", lambda arguments, world: (arguments["text"], world["marker"]))

    result = tool.execute({"text": "hello"}, {"marker": "virtual"})

    assert result == ("hello", "virtual")
    assert ToolCall("echo", {"text": "hello"}).tool == "echo"


def test_mock_tool_rejects_an_empty_name() -> None:
    with pytest.raises(ValueError, match="tool name"):
        MockTool("  ", lambda _arguments, _world: None)
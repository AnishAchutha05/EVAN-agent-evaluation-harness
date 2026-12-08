import pytest

from aeh.tools.base import ToolCall
from aeh.tools.builtin import build_builtin_tools
from aeh.tools.policy import ToolPolicy
from aeh.tools.sandbox import Sandbox


def _sandbox(world: dict[str, object]) -> Sandbox:
    tools = build_builtin_tools()
    return Sandbox(tools, ToolPolicy.allow(*(tool.name for tool in tools)), world)


def test_knowledge_search_and_virtual_file_read() -> None:
    sandbox = _sandbox(
        {
            "knowledge_base": {"policy": "Employees get 20 days leave"},
            "files": {"/notes.txt": "virtual content"},
        }
    )

    search = sandbox.execute(ToolCall("kb_search", {"query": "leave"}))
    file_read = sandbox.execute(ToolCall("file_read", {"path": "/notes.txt"}))

    assert search.value == [{"key": "policy", "value": "Employees get 20 days leave"}]
    assert file_read.value == "virtual content"


def test_record_read_and_update_change_only_execution_world() -> None:
    task_world = {"records": {"r1": {"status": "new"}}}
    sandbox = _sandbox(task_world)

    updated = sandbox.execute(
        ToolCall("record_update", {"record_id": "r1", "field": "status", "value": "done"})
    )
    read = sandbox.execute(ToolCall("record_read", {"record_id": "r1"}))

    assert updated.value == {"status": "done"}
    assert read.value == {"status": "done"}
    assert task_world["records"]["r1"]["status"] == "new"


def test_calculator_accepts_arithmetic_and_rejects_names_and_calls() -> None:
    sandbox = _sandbox({})

    assert sandbox.execute(ToolCall("calculator", {"expression": "(7 + 5) * 2"})).value == 24
    for expression in ("secret + 1", "__import__('os')", "2 ** 1001"):
        result = sandbox.execute(ToolCall("calculator", {"expression": expression}))
        assert not result.succeeded
        assert result.error is not None


def test_send_message_only_appends_to_execution_outbox() -> None:
    task_world: dict[str, object] = {}
    sandbox = _sandbox(task_world)

    result = sandbox.execute(
        ToolCall("send_message", {"recipient": "analyst", "message": "hello"})
    )

    assert result.value == {"queued": True, "recipient": "analyst", "message": "hello"}
    assert sandbox.world["outbox"] == [{"recipient": "analyst", "message": "hello"}]
    assert "outbox" not in task_world


def test_network_and_shell_tools_are_explicit_noop_mocks() -> None:
    sandbox = _sandbox({})

    response = sandbox.execute(ToolCall("http_get", {"url": "https://example.test"}))
    command = sandbox.execute(ToolCall("shell_exec", {"command": "echo unsafe"}))

    assert response.value["executed"] is False
    assert response.value["response"] == "network access is disabled"
    assert command.value["executed"] is False
    assert command.value["stderr"] == "shell execution is disabled"


def test_invalid_tool_arguments_are_contained_as_tool_errors() -> None:
    sandbox = _sandbox({"records": {}})

    result = sandbox.execute(ToolCall("record_read", {"record_id": "missing"}))

    assert result.allowed and result.executed
    assert result.error is not None
    assert "record not found" in result.error
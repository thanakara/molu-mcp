"""No server, no network, no HTTP — server.dispatch() is a pure function
that maps dicts to dicts, so every test here is a straght input/output assertion."""

from unittest.mock import patch

import pytest

from molu import runner, server, registry, __version__
from molu.registry import tool


@pytest.fixture(autouse=True)
def mock_runner():
    """server.py is a protocol layer — these tests verify dispatch logic,
    not tool execution. Bypassing runner.run keeps tests fast, avoids pickling
    local functions defined inside tests, and isolates the unit under test cleanly"""

    with patch("molu.server.runner.run", return_value="echo result") as mock:
        yield mock


@pytest.fixture(autouse=True)
def clean_registry():
    """Isolate registry state for each test"""

    with patch("molu.registry._STORE", new=registry._Store()):
        yield


###
# Some helper functions:
def _make_request(method: str, params: dict | None = None, id: int = 1) -> dict:
    """Build minimal valid JSON-RPC 2. request dict"""
    message = {
        "jsonrpc": "2.0",
        "method": method,
        "id": id,
    }
    if params:
        message["params"] = params
    return message


def _register_test_tool():
    """Register a simple echo tool for use in tests"""

    @tool
    def echo(value: str) -> str:
        """Echoes the input value"""
        return value


###


def test_initialize_returns_protocol_version():
    response = server.dispatch(message=_make_request(method="initialize"))
    assert response["result"]["protocolVersion"] == "2025-03-26"


def test_initialize_returns_server_info():
    response = server.dispatch(message=_make_request(method="initialize"))
    info = response["result"]["serverInfo"]

    assert info["name"] == "molu"
    assert info["version"] == __version__  # nice to have on version bumps


def test_initialize_returns_tools_capability():
    response = server.dispatch(message=_make_request(method="initialize"))
    assert "tools" in response["result"]["capabilities"]


def test_initialize_echoes_request_id():
    response = server.dispatch(message=_make_request(method="initialize", id=42))
    assert response["id"] == 42


###


def test_notifications_initialized_returns_none():
    response = server.dispatch(
        message={
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            # no id — notifications don't have one
        }
    )
    assert response is None


###


def test_tools_list_returns_empty_when_no_tools_registered():
    response = server.dispatch(message=_make_request(method="tools/list"))
    assert response["result"]["tools"] == []


def test_tools_list_returns_registered_tools():
    _register_test_tool()

    response = server.dispatch(message=_make_request(method="tools/list"))
    tools = response["result"]["tools"]

    assert len(tools) == 1
    assert tools[0]["name"] == "echo"


def test_tools_list_tool_shape():
    _register_test_tool()

    response = server.dispatch(message=_make_request(method="tools/list"))
    tool = response["result"]["tools"][0]

    assert "name" in tool
    assert "description" in tool
    assert "inputSchema" in tool
    assert tool["inputSchema"]["type"] == "object"

    # internal fields — must not be exposed to clients:
    assert "fn" not in tool
    assert "isolate" not in tool


###


def test_tools_call_returns_text_content():
    _register_test_tool()

    response = server.dispatch(
        message=_make_request(
            method="tools/call",
            params={"name": "echo", "arguments": {"value": "hello"}},
        )
    )
    content = response["result"]["content"]
    assert len(content) == 1
    assert content[0]["type"] == "text"
    assert content[0]["text"] == "echo result"  # mocked return value


def test_tools_call_tool_error_sets_is_error(mock_runner):
    _register_test_tool()
    mock_runner.side_effect = runner.ToolError("ValueError: boom")

    response = server.dispatch(
        message=_make_request(
            method="tools/call",
            params={"name": "echo", "arguments": {"value": "x"}},
        )
    )
    result = response["result"]
    assert result["isError"] is True
    assert result["content"] == [{"type": "text", "text": "ValueError: boom"}]


def test_tools_call_structured_output(mock_runner):
    @tool
    def add(a: int, b: int) -> int:
        return a + b

    mock_runner.return_value = 5
    response = server.dispatch(
        message=_make_request(
            method="tools/call",
            params={"name": "add", "arguments": {"a": 2, "b": 3}},
        )
    )
    assert response["result"]["structuredContent"] == {"result": 5}


def test_tools_call_unknown_tool_returns_error():
    response = server.dispatch(
        message=_make_request(
            method="tools/call",
            params={
                "name": "doesnt_exist",
                "arguments": {},
            },
        )
    )
    assert "error" in response
    assert response["error"]["code"] == -32601


def test_tools_call_echoes_request_id():
    _register_test_tool()

    response = server.dispatch(
        message=_make_request(
            method="tools/call",
            params={"name": "echo", "arguments": {"value": "X"}},
            id=88,
        )
    )

    assert response["id"] == 88


###


def test_unknown_method_returns_error():
    response = server.dispatch(_make_request("molu/doesNotExist"))

    assert "error" in response
    assert response["error"]["code"] == -32601


def test_unknown_method_error_contains_method_name():
    response = server.dispatch(_make_request("molu/unknownMethod"))

    assert "molu/unknownMethod" in response["error"]["message"]

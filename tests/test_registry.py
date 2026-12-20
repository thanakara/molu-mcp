"""No server, no network, no fixtures -- these tests exercise the @tool
decorator and the registry's lookup and listing functions in isolation."""

from unittest import mock

import pytest

from molu import registry
from molu.registry import ToolEntry, tool


@pytest.fixture(autouse=True)
def clean_registry():
    """Patch _registry to an empty dict for each test"""
    with mock.patch("molu.registry._TOOL_REGISTRY", new={}):
        yield


def test_tool_isolate_default_and_enablable():
    """The same test can be applied to check if it can be enabled — I will skip it"""

    @tool(
        description="A plain tool",
        input_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        # default
    )
    def plain_tool() -> str:
        return "plain"

    @tool(
        description="An isolated tool",
        input_schema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        isolate=True,
    )
    def isolated_tool() -> str:
        return "isolated"

    entry_plain_tool = registry.get("plain_tool")
    entry_isolated_tool = registry.get("isolated_tool")

    assert entry_plain_tool is not None
    assert entry_isolated_tool is not None
    assert entry_plain_tool.isolate is False
    assert entry_isolated_tool.isolate is True


def test_to_mcp_dict_shape():
    """`to_mcp_dict()` returns only the 3 mcp-facing fields.

    `fn` & `isolate` must not apper — they are internal server details
    which MCP clients should never see"""

    @tool(
        description="Dict shape",
        input_schema={
            "type": "object",
            "properties": {"X": {"type": "string"}},
            "required": ["X"],
        },
        isolate=True,  # internal — must not appear
    )
    def shape_tool(X: str) -> str:
        return X

    entry = registry.get("shape_tool")
    assert entry is not None

    mcp_dict = entry.to_mcp_dict()

    assert set(mcp_dict.keys()) == {"name", "description", "inputSchema"}
    assert mcp_dict["name"] == "shape_tool"
    assert mcp_dict["description"] == "Dict shape"
    assert mcp_dict["inputSchema"]["type"] == "object"
    assert "fn" not in mcp_dict
    assert "isolate" not in mcp_dict


def test_tool_registers_by_function_name():
    @tool(
        description="A test tool",
        input_schema={
            "type": "object",
            "properties": {"x": {"type": "string"}},
            "required": ["x"],
        },
    )
    def test_tool(x: str) -> str:
        return x

    entry = registry.get("test_tool")
    assert entry is not None
    assert entry.name == "test_tool"


def test_tool_entry_has_correct_metadata():
    @tool(
        description="Echoes input",
        input_schema={
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
        },
    )
    def echo_tool(value: str) -> str:
        return value

    entry = registry.get("echo_tool")
    assert isinstance(entry, ToolEntry)
    assert entry.description == "Echoes input"
    assert entry.input_schema["properties"]["value"]["type"] == "string"


def test_get_returns_none_for_unknown_tool():
    entry = registry.get("this_tool_doesnt_exist")
    assert entry is None


def test_list_tools_returns_all_registered():
    """list_tools() returns exactly the tools registered in this test"""

    @tool(
        description="First tool.",
        input_schema={"type": "object", "properties": {}, "required": []},
    )
    def tool_a() -> str:
        return "a"

    @tool(
        description="Second tool.",
        input_schema={"type": "object", "properties": {}, "required": []},
    )
    def tool_b() -> str:
        return "b"

    names = [entry.name for entry in registry.list_tools()]
    assert names == ["tool_a", "tool_b"]
    assert "shell" not in names  # just ensure that _registry is patched


def test_registered_function_still_callable():
    """runner.py calls entry.fn(**kwargs) directly.
    If the decorator changed the function's signature or return value,
    runner.py would break silently"""

    @tool(
        description="Direct call test",
        input_schema={
            "type": "object",
            "properties": {"n": {"type": "integer"}},
            "required": ["n"],
        },
    )
    def double(n: int) -> int:
        return n * 2

    entry = registry.get("double")
    assert entry is not None
    assert entry.fn(n=4) == 8

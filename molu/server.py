from typing import Any
from collections.abc import Mapping

from molu import runner, content, registry, __version__

type JsonRpcId = str | int | None


### Message builders
def _success(id: JsonRpcId, result: Mapping[str, Any]) -> dict[str, Any]:

    return {
        "jsonrpc": "2.0",
        "id": id,
        "result": result,
    }


def _error(id: JsonRpcId, code: int, message: str) -> dict[str, Any]:

    return {
        "jsonrpc": "2.0",
        "id": id,
        "error": {
            "code": code,
            "message": message,
        },
    }


### Method handlers
def _handle_initialize(id: JsonRpcId) -> dict[str, Any]:

    return _success(
        id=id,
        result={
            "protocolVersion": "2025-03-26",  # NOTE: Streamable HTTP
            "serverInfo": {"name": "molu", "version": __version__},
            "capabilities": {"tools": {}},
        },
    )


def _handle_tools_list(id: JsonRpcId) -> dict[str, Any]:
    tools = [entry.to_mcp_dict() for entry in registry.list_tools()]

    return _success(
        id=id,
        result={"tools": tools},
    )


def _handle_tools_call(id: JsonRpcId, params: Mapping[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if name is None:
        return _error(
            id=id,
            code=-32600,
            message="Invalid request: Missing tool name",
        )

    kwargs = params.get("arguments", {})

    entry = registry.get_tool(name)
    if entry is None:
        return _error(
            id=id,
            code=-32601,
            message=f"Tool `{name}` not found",
        )

    try:
        value = runner.run(entry=entry, kwargs=kwargs)
    except runner.ToolError as e:
        return _success(id=id, result=content.error_result(str(e)))

    return _success(id=id, result=entry.to_result(value))


def dispatch(message: Mapping[str, Any]) -> dict[str, Any] | None:
    """Receives a parsed JSON-RPC message and returns a response dict.
    Returns None for notifications (no response expected)"""

    id = message.get("id")
    method = message.get("method")
    params = message.get("params", {})

    match method:
        case "initialize":
            return _handle_initialize(id)
        case "notifications/initialized":
            return None
        case "tools/list":
            return _handle_tools_list(id)
        case "tools/call":
            return _handle_tools_call(id, params)
        case _:
            return _error(
                id=id,
                code=-32601,
                message=f"Method `{method}` not found",
            )

"""Tests for the HTTP transport (streamable_http).

Uses Starlette's TestClient — no subprocess, no real server, no socket fixtures.
TestClient talks to the ASGI app directly in-process via httpx, so these tests
run at unit speed while still exercising the full HTTP transport stack.

NOTE: tools/call tests that exercise the multiprocessing sandbox belong in
`test_subprocess.py`, since TestClient cannot fully isolate subprocess behavior."""

import pytest

from starlette import status
from starlette.testclient import TestClient

from molu.app import app

client = TestClient(app)


###
# Helpers:
def _url() -> str:
    return "/mcp"


def _request(method: str, params: dict = None, id: int = 1) -> dict:
    msg = {
        "jsonrpc": "2.0",
        "method": method,
        "id": id,
    }
    if params:
        msg["params"] = params
    return msg


###


@pytest.mark.enable_socket
def test_initialize():
    """POST /mcp initialize must return HTTP_200_Ok and correct protocolVersion"""

    response = client.post(_url(), json=_request("initialize"))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["result"]["protocolVersion"] == "2025-03-26"
    assert response.json()["result"]["serverInfo"]["name"] == "molu"


@pytest.mark.enable_socket
def test_initialize_echoes_id():
    response = client.post(_url(), json=_request("initialize", id=42))

    assert response.json()["id"] == 42


###


@pytest.mark.enable_socket
def test_notifications_initialized():
    """notifications/initialized should return HTTP_202_ACCEPTED and empty body"""

    response = client.post(
        _url(),
        json={
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        },
    )

    assert response.status_code == status.HTTP_202_ACCEPTED


###


@pytest.mark.enable_socket
def test_tools_list_contains_builtin_tools():
    """tools/list exposes all built-in molu tools"""

    response = client.post(_url(), json=_request("tools/list"))

    assert response.status_code == status.HTTP_200_OK
    names = [t["name"] for t in response.json()["result"]["tools"]]
    assert "shell" in names
    assert "readfile" in names
    assert "writefile" in names
    assert "fetch" in names


@pytest.mark.enable_socket
def test_tools_list_tool_shape():
    """Each tool has the three MCP-required fields, no internal fields leaked"""

    response = client.post(_url(), json=_request("tools/list"))

    tool = response.json()["result"]["tools"][0]
    assert "name" in tool
    assert "description" in tool
    assert "inputSchema" in tool
    assert tool["inputSchema"]["type"] == "object"

    # internal fields; clients should not see these
    assert "fn" not in tool
    assert "isolate" not in tool


###


@pytest.mark.enable_socket
def test_unknown_method_returns_error():
    """Unknown method returns HTTP_200_OK with JSON-RPC error -32601"""

    response = client.post(_url(), json=_request("molu/doesNotExist"))

    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32601


@pytest.mark.enable_socket
def test_unknown_method_error_contains_method_name():
    response = client.post(_url(), json=_request("molu/doesNotExist"))

    assert "molu/doesNotExist" in response.json()["error"]["message"]


###


@pytest.mark.enable_socket
def test_malformed_body_returns_400():
    """A non-JSON body returns HTTP-400 with parse error"""

    response = client.post(
        _url(),
        content=b"NOT JSON",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["error"]["code"] == -32700

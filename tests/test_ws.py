"""WebSocket transport tests:

Uses Starlette's TestClient.websocket_connect() — no subprocess, no real
server, no socket fixtures needed. The TestClient handles the WebSocket
handshake in-process via httpx, so tests run at unit speed."""

import json

from starlette.testclient import TestClient

from molu.app import app

client = TestClient(app)


def _request(method: str, params: dict = None, id: int = 1) -> str:
    msg = {
        "jsonrpc": "2.0",
        "method": method,
        "id": id,
    }
    if params:
        msg["params"] = params
    return json.dumps(msg)


def _notification(method: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method})


# Applying the `socket_temp_enable` fixture —
###


def test_ws_initialize(socket_temp_enable):
    """WebSocket handshake + MCP 'initialize' returns correct protocolVersion"""

    with client.websocket_connect("/ws") as ws:
        ws.send_text(_request("initialize"))
        response = ws.receive_json()

        assert response["result"]["protocolVersion"] == "2025-03-26"
        assert response["result"]["serverInfo"]["name"] == "molu"


def test_ws_initialize_echoes_id(socket_temp_enable):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(_request("initialize", id=42))
        response = ws.receive_json()

        assert response["id"] == 42


###


def test_ws_notification_sends_no_response(socket_temp_enable):
    """notifications/initialized produces no response — connection stays open.

    Verified by sending a real request immediately after and confirming
    the response belongs to that request, not the notification"""

    with client.websocket_connect("/ws") as ws:
        ws.send_text(_notification("notifications/initialized"))
        ws.send_text(_request("tools/list", id=2))
        response = ws.receive_json()

        assert response["id"] == 2
        assert "tools" in response["result"]


###


def test_ws_tools_list_contains_builtin_tools(socket_temp_enable):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(_request("tools/list"))
        response = ws.receive_json()

        names = [t["name"] for t in response["result"]["tools"]]
        assert "shell" in names
        assert "readfile" in names
        assert "writefile" in names
        assert "fetch" in names


def test_ws_tools_list_tool_shape(socket_temp_enable):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(_request("tools/list"))
        response = ws.receive_json()

        tool = response["result"]["tools"][0]
        assert "name" in tool
        assert "description" in tool
        assert "inputSchema" in tool
        assert tool["inputSchema"]["type"] == "object"

        # Internal fields
        assert "fn" not in tool
        assert "isolate" not in tool


###


def test_ws_unknown_method_returns_error(socket_temp_enable):
    with client.websocket_connect("/ws") as ws:
        ws.send_text(_request("molu/doesNotExist"))
        response = ws.receive_json()

        assert "error" in response
        assert response["error"]["code"] == -32601


###


def test_ws_parse_error(socket_temp_enable):
    """Malformed JSON returns a JSON-RPC parse error over WebSocket"""

    with client.websocket_connect("/ws") as ws:
        ws.send_text("not JSON {{")
        response = ws.receive_json()

        assert response["error"]["code"] == -32700


###


def test_ws_multiple_messages_same_connection(socket_temp_enable):
    """Multiple messages flow correctly over a single WebSocket connection.

    This is the key behavioral difference from HTTP — one connection,
    many request/response pairs, exercising the async for loop in ws.py"""

    with client.websocket_connect("/ws") as ws:
        ws.send_text(_request("initialize", id=1))
        r1 = ws.receive_json()

        ws.send_text(_request("tools/list", id=2))
        r2 = ws.receive_json()

        assert r1["id"] == 1
        assert r2["id"] == 2

"""The Streamable HTTP transport, through Starlette's in-process TestClient.

Protocol details are covered in test_server.py; these tests check what is
specific to HTTP: status codes, content types and empty bodies."""

import pytest

from starlette.testclient import TestClient

from molu.app import app

# On Windows every asyncio event loop wakes itself through a loopback socket
# pair; allow loopback only, so the tests still cannot reach the network.
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]

client = TestClient(app)

MODERN_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _request(method: str, params: dict | None = None, id: int = 1) -> dict:
    message = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def test_legacy_initialize():
    response = client.post(
        "/mcp", json=_request("initialize", {"protocolVersion": "2025-11-25"})
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json()["result"]["protocolVersion"] == "2025-11-25"
    assert response.json()["result"]["serverInfo"]["name"] == "molu"


def test_modern_discover():
    response = client.post(
        "/mcp", json=_request("server/discover", {"_meta": MODERN_META})
    )

    assert response.status_code == 200
    assert response.json()["result"]["resultType"] == "complete"


def test_notification_is_202_with_empty_body():
    response = client.post(
        "/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}
    )

    assert response.status_code == 202
    assert response.content == b""


def test_tools_list_contains_builtin_tools():
    response = client.post("/mcp", json=_request("tools/list"))

    names = {t["name"] for t in response.json()["result"]["tools"]}
    assert {"shell", "readfile", "writefile", "fetch"} <= names


def test_tools_call_returns_json_not_sse(tmp_path):
    path = tmp_path / "hello.txt"
    path.write_text("hello")

    response = client.post(
        "/mcp",
        json=_request(
            "tools/call", {"name": "readfile", "arguments": {"path": str(path)}}
        ),
    )

    assert response.headers["content-type"] == "application/json"
    assert response.json()["result"]["content"][0]["text"] == "hello"


def test_modern_errors_use_http_status():
    unknown = client.post("/mcp", json=_request("nope/nothing", {"_meta": MODERN_META}))
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == -32601

    bad_version = client.post(
        "/mcp",
        json=_request(
            "tools/list",
            {
                "_meta": MODERN_META
                | {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}
            },
        ),
    )
    assert bad_version.status_code == 400
    assert bad_version.json()["error"]["code"] == -32022


def test_legacy_errors_use_200():
    response = client.post("/mcp", json=_request("nope/nothing"))

    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32601


def test_malformed_body_returns_400():
    response = client.post(
        "/mcp", content=b"NOT JSON", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32700


def test_batch_is_rejected():
    response = client.post("/mcp", json=[_request("ping")])

    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32600


def test_get_and_delete_are_405():
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 405

"""The Streamable HTTP transport, through Starlette's in-process TestClient.

Protocol details are covered in test_server.py; these tests check what is
specific to HTTP: status codes, content types and empty bodies."""

import time
import base64
import threading

import anyio
import httpx
import pytest
import uvicorn

from starlette.testclient import TestClient

import molu.tools  # noqa: F401 — trigger @tool

from molu import tool, registry
from molu.app import app

# On Windows every asyncio event loop wakes itself through a loopback socket
# pair; allow loopback only, so the tests still cannot reach the network.
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]

client = TestClient(app)


@pytest.fixture(autouse=True)
def allow_builtin_tools(monkeypatch):
    everything = dict.fromkeys(("shell", "read", "write", "network"))
    monkeypatch.setattr(registry._STORE, "allowed", everything)


MODERN_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _request(method: str, params: dict | None = None, id: int = 1) -> dict:
    message = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def _modern(method: str, params: dict | None = None, version="2026-07-28", **headers):
    """Post a modern request with matching headers. `headers` override them by
    name, with `_` for `-`; None leaves a header out."""

    params = params or {}
    meta = MODERN_META | {"io.modelcontextprotocol/protocolVersion": version}
    sent = {"mcp_protocol_version": version, "mcp_method": method}
    if name := params.get("name") or params.get("uri"):
        sent["mcp_name"] = name
    sent = {k.replace("_", "-"): v for k, v in (sent | headers).items() if v}
    return client.post(
        "/mcp", json=_request(method, params | {"_meta": meta}), headers=sent
    )


def _error(response):
    return response.status_code, response.json()["error"]["code"]


def _b64(value: str) -> str:
    return f"=?base64?{base64.b64encode(value.encode()).decode()}?="


def test_legacy_initialize():
    response = client.post(
        "/mcp", json=_request("initialize", {"protocolVersion": "2025-11-25"})
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json()["result"]["protocolVersion"] == "2025-11-25"
    assert response.json()["result"]["serverInfo"]["name"] == "molu"


def test_modern_discover():
    response = _modern("server/discover")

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
    assert _error(_modern("nope/nothing")) == (404, -32601)
    assert _error(_modern("tools/list", version="1900-01-01")) == (400, -32022)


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


### Headers of modern requests
@pytest.mark.parametrize(
    "headers",
    [
        {"mcp_protocol_version": None},
        {"mcp_protocol_version": "2025-11-25"},
        {"mcp_protocol_version": "1900-01-01"},
        {"mcp_method": None},
        {"mcp_method": "tools/list"},
        {"mcp_method": "Tools/Call"},
        {"mcp_name": None},
        {"mcp_name": "shell"},
        {"mcp_name": _b64("shell")},
        {"mcp_name": "=?base64?not base64!?="},
        {"mcp_name": "=?base64?/w==?="},  # not UTF-8
        {"mcp_name": "=?BASE64?cmVhZGZpbGU=?="},  # the markers are case-sensitive
    ],
    ids=str,
)
def test_modern_header_mismatch(headers, tmp_path):
    params = {"name": "readfile", "arguments": {"path": str(tmp_path)}}
    response = _modern("tools/call", params, **headers)

    assert _error(response) == (400, -32020)
    assert response.json()["id"] == 1


def test_modern_call_with_plain_or_encoded_name(tmp_path):
    path = tmp_path / "hello.txt"
    path.write_text("hello")
    params = {"name": "readfile", "arguments": {"path": str(path)}}

    for name in ("readfile", _b64("readfile")):
        result = _modern("tools/call", params, mcp_name=name).json()["result"]
        assert result["content"][0]["text"] == "hello"


@pytest.mark.parametrize(
    ("method", "key"), [("prompts/get", "name"), ("resources/read", "uri")]
)
def test_name_header_mirrors_name_or_uri(method, key):
    params = {key: "nope://café"}
    raw = "nope://café".encode("latin-1")

    # past the header check, the unknown name is what fails
    assert _error(_modern(method, params, mcp_name=_b64("nope://café")))[1] == -32602
    assert _error(_modern(method, params, mcp_name=_b64("nope://x")))[1] == -32020
    assert _error(_modern(method, params, mcp_name=raw))[1] == -32020
    assert _error(_modern(method, params, mcp_name=None))[1] == -32020


def test_missing_name_param_is_invalid_params():
    assert _error(_modern("tools/call")) == (400, -32602)


def test_repeated_header_is_rejected():
    headers = [
        ("MCP-Protocol-Version", "2026-07-28"),
        ("Mcp-Method", "tools/list"),
        ("Mcp-Method", "tools/call"),
    ]
    message = _request("tools/list", {"_meta": MODERN_META})
    assert _error(client.post("/mcp", json=message, headers=headers)) == (400, -32020)


def test_modern_header_without_meta_is_invalid_params():
    response = client.post(
        "/mcp",
        json=_request("tools/list"),
        headers={"MCP-Protocol-Version": "2026-07-28"},
    )
    assert _error(response) == (400, -32602)


### Headers of legacy messages
@pytest.mark.parametrize("version", ["2025-11-25", "2025-03-26"])
def test_legacy_version_header_is_enough(version):
    response = client.post(
        "/mcp", json=_request("ping"), headers={"MCP-Protocol-Version": version}
    )
    assert (response.status_code, response.json()["result"]) == (200, {})


def test_unknown_version_header_is_400():
    headers = {"MCP-Protocol-Version": "1900-01-01"}
    notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}

    for message in (_request("ping"), notification):
        response = client.post("/mcp", json=message, headers=headers)
        assert _error(response) == (400, -32022)
        assert "2026-07-28" in response.json()["error"]["data"]["supported"]


def test_initialize_ignores_the_version_header():
    """Its version is negotiated in the body."""
    response = client.post(
        "/mcp",
        json=_request("initialize", {"protocolVersion": "2025-11-25"}),
        headers={"MCP-Protocol-Version": "2026-07-28"},
    )
    assert response.json()["result"]["protocolVersion"] == "2025-11-25"


def test_modern_notification_needs_no_other_headers():
    response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"MCP-Protocol-Version": "2026-07-28"},
    )
    assert response.status_code == 202


### Origin
@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost",
        "http://localhost:6274",
        "https://127.0.0.1:8000",
        "http://[::1]:3000",
    ],
)
def test_local_origin_is_allowed(origin):
    response = client.post("/mcp", json=_request("ping"), headers={"Origin": origin})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://localhost.evil.example",
        "http://127.0.0.1.evil.example:8000",
        "http://localhost@evil.example",
        "http://[::1",
        "file://localhost",
        "localhost",
        "null",
        "",
    ],
)
def test_other_origins_are_403(origin):
    headers = {"Origin": origin}
    response = client.post("/mcp", json=_request("ping"), headers=headers)

    assert _error(response) == (403, -32600)
    assert "id" not in response.json()
    assert client.get("/mcp", headers=headers).status_code == 403


### Disconnects
@pytest.fixture
def live_url(server_port, monkeypatch):
    """A real uvicorn in a thread, so the test can see what its tools do."""

    monkeypatch.setattr(registry, "_STORE", registry._Store())
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=server_port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started:
        assert time.monotonic() < deadline
        time.sleep(0.02)

    yield f"http://127.0.0.1:{server_port}/mcp"

    server.should_exit = True
    thread.join(timeout=5)
    assert not thread.is_alive()


@pytest.mark.slow
@pytest.mark.parametrize(
    ("is_modern", "expected"), [(True, "cancelled"), (False, "finished")]
)
def test_disconnect_cancels_only_modern_requests(live_url, is_modern, expected):
    outcome, done = [], threading.Event()

    @tool
    async def slow() -> str:
        try:
            await anyio.sleep(1)
            outcome.append("finished")
        except anyio.get_cancelled_exc_class():
            outcome.append("cancelled")
            raise
        finally:
            done.set()
        return "too late"

    params, headers = {"name": "slow"}, {}
    if is_modern:
        params["_meta"] = MODERN_META
        headers = {
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": "slow",
        }
    with pytest.raises(httpx.ReadTimeout):
        httpx.post(
            live_url,
            json=_request("tools/call", params),
            headers=headers,
            timeout=0.4,
        )

    assert done.wait(5)
    assert outcome == [expected]
    assert httpx.post(live_url, json=_request("ping")).json()["result"] == {}

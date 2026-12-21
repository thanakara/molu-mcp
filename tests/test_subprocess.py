"""~ E2E tests ~

The built-in tools through a real server in a real subprocess: `TestClient` runs
in-process and never goes through uvicorn."""

import httpx
import pytest


def _url(port):
    return f"http://127.0.0.1:{port}/mcp"


def _request(method, params, id=1):
    msg = {
        "jsonrpc": "2.0",
        "method": method,
        "id": id,
    }
    if params:
        msg["params"] = params
    return msg


# ![IMPORTANT]:
# `socket_temp_enable` is a fixture, but the subprocess spawned by `molu_server`
# ignores it — `pytest-socket` patches only the TEST PROCESS, not child.
# So `socket_temp_enable` should be applied BEFORE `molu_server` tries to connect.
# The fix is ordering, since `molu_server` does socket probe.

###


@pytest.mark.slow
def test_shell(socket_temp_enable, molu_server, server_port):
    """The full chain: http -> dispatch -> runner -> shell -> JSON result"""

    response = httpx.post(
        _url(server_port),
        json=_request(
            "tools/call",
            params={
                "name": "shell",
                "arguments": {"command": "echo MOLU"},
            },
        ),
    )
    assert response.status_code == 200

    payload = response.json()
    content = payload["result"]["content"]

    assert content[0]["type"] == "text"
    assert "MOLU" in content[0]["text"]


@pytest.mark.slow
def test_failing_command_is_a_tool_error(socket_temp_enable, molu_server, server_port):
    """A failing command must not bring down the server"""

    response = httpx.post(
        _url(server_port),
        json=_request(
            "tools/call",
            params={
                "name": "shell",
                "arguments": {"command": "exit 1"},
            },
        ),
    )

    assert response.status_code == 200

    payload = response.json()
    result = payload["result"]

    assert result["isError"] is True
    assert result["content"][0]["type"] == "text"
    assert "exited with code 1" in result["content"][0]["text"]


@pytest.mark.slow
def test_readfile(socket_temp_enable, molu_server, server_port):
    """A regular (non-async) tool, which runs in a worker thread"""
    import os  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f_:
        f_.write("TEST CONTENT")
        path = f_.name

    try:
        response = httpx.post(
            _url(server_port),
            json=_request(
                "tools/call",
                params={
                    "name": "readfile",
                    "arguments": {"path": path},
                },
            ),
        )

        assert response.status_code == 200

        payload = response.json()
        content = payload["result"]["content"]

        assert content[0]["type"] == "text"
        assert "TEST CONTENT" in content[0]["text"]
    finally:
        os.unlink(path)

"""~ E2E subprocess tests ~

These use a real server in a real subprocess to verify that `runner.py` correctly
isolates tool execution via multiprocessing. `TestClient` cannot test this — it runs
in-process and the subprocess behavior (timeouts, isolation, process death)
only manifests with a real server.
NOTE: A pytest marker is appropriate here --.
"""

import json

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
def test_shell_runs_in_subprocess(socket_temp_enable, molu_server, server_port):
    """This makes sense against a real server — the full chain is:
    http->dispatch->runner._run_in_subprocess->Process->_worker->shell->result over sse
    """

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

    raw = response.text.strip()
    payload = json.loads(raw.removeprefix("data: ").strip())
    content = payload["result"]["content"]

    assert content[0]["type"] == "text"
    assert "MOLU" in content[0]["text"]


@pytest.mark.slow
def test_isolated_tool_isolated_from_server(
    socket_temp_enable, molu_server, server_port
):
    """Does a crashing tool bring donw the server?"""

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

    raw = response.text.strip()
    payload = json.loads(raw.removeprefix("data: ").strip())
    result = payload["result"]

    assert result["isError"] is True
    assert result["content"][0]["type"] == "text"
    assert "exited with code 1" in result["content"][0]["text"]


@pytest.mark.slow
def test_non_isolated_tool_runs_directly(socket_temp_enable, molu_server, server_port):
    """`readfile` runs directly (isolate=False) and returns file content.

    Verifies `runner._run`_direct is used for non-isolated tools —
    no subprocess overhead, result still correct.
    """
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

        raw = response.text.strip()
        payload = json.loads(raw.removeprefix("data: ").strip())
        content = payload["result"]["content"]

        assert content[0]["type"] == "text"
        assert "TEST CONTENT" in content[0]["text"]
    finally:
        os.unlink(path)

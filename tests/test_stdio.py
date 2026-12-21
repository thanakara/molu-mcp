"""The stdio transport.

The fast tests run `serve()` in-process over OS pipes, with tools defined here.
The slow ones start `serve.py --stdio` for real, to check what only a process
can show: that nothing but the protocol reaches stdout, and that it exits."""

import io
import os
import sys
import json
import time
import threading
import subprocess
import multiprocessing

from pathlib import Path
from contextlib import contextmanager

import anyio
import pytest

from molu import tool, runner, registry
from molu.transport import stdio

ROOT = Path(__file__).parent.parent

# asyncio needs a loopback socket pair on Windows; nothing else is allowed
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]


### Helpers
def request(method, params=None, id=1):
    message = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def call(name, id=1, **arguments):
    return request("tools/call", {"name": name, "arguments": arguments}, id)


def cancel(id):
    return {
        "jsonrpc": "2.0",
        "method": "notifications/cancelled",
        "params": {"requestId": id},
    }


def text(reply):
    return reply["result"]["content"][0]["text"]


class Peer:
    """The client's end of the two pipes."""

    def __init__(self, stdin, stdout):
        self.stdin, self.stdout = stdin, stdout

    def send(self, *messages):
        for message in messages:
            raw = message if isinstance(message, bytes) else json.dumps(message)
            self.stdin.write(raw if isinstance(raw, bytes) else raw.encode())
            self.stdin.write(b"\n")
        self.stdin.flush()

    def receive(self):
        return json.loads(self.stdout.readline())

    def finish(self):
        """Close stdin and return every reply that was not received yet."""
        self.stdin.close()
        return [json.loads(line) for line in self.stdout]


@pytest.fixture
def clean_registry(monkeypatch):
    monkeypatch.setattr(registry, "_STORE", registry._Store())


@pytest.fixture
def peer(clean_registry):
    server_in, client_out = os.pipe()
    client_in, server_out = os.pipe()

    def server():
        with os.fdopen(server_in, "rb") as r, os.fdopen(server_out, "wb") as w:
            anyio.run(stdio.serve, r, w)

    thread = threading.Thread(target=server, daemon=True)
    thread.start()
    with os.fdopen(client_out, "wb") as w, os.fdopen(client_in, "rb") as r:
        yield Peer(w, r)
        w.close()
        thread.join(timeout=5)
        assert not thread.is_alive()


@contextmanager
def process(*argv):
    with subprocess.Popen(
        [sys.executable, *argv],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        try:
            yield proc, Peer(proc.stdin, proc.stdout)
        finally:
            proc.kill()


### Messages
def test_one_reply_per_line(peer):
    @tool
    def lines() -> str:
        return "a\nb\r\nκόσμε\u2028"

    peer.send(call("lines"))
    raw = peer.stdout.readline()

    assert raw.endswith(b"\n")
    assert text(json.loads(raw)) == "a\nb\r\nκόσμε\u2028"
    assert peer.finish() == []


def test_both_eras_share_a_connection(peer):
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    peer.send(request("server/discover", {"_meta": meta}))
    assert peer.receive()["result"]["resultType"] == "complete"

    peer.send(request("initialize", {"protocolVersion": "2025-11-25"}))
    assert peer.receive()["result"]["protocolVersion"] == "2025-11-25"


def test_notifications_and_blank_lines_get_no_reply(peer):
    peer.send({"jsonrpc": "2.0", "method": "notifications/initialized"}, b"", b"\r")
    peer.send(request("ping", id="only"))

    assert [r["id"] for r in peer.finish()] == ["only"]


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (b"NOT JSON", -32700),
        (b"\xff\xfe\xfd", -32700),
        (b"[" * 200_000, -32700),
        (b"[]", -32600),
        (b"1", -32600),
        (b'{"jsonrpc":"2.0","id":[1]}', -32600),
    ],
    ids=["text", "bytes", "nested", "batch", "number", "list-id"],
)
def test_bad_line_is_answered_and_survived(peer, line, code):
    peer.send(line)
    assert peer.receive()["error"]["code"] == code

    peer.send(request("ping", id=2))
    assert peer.receive() == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_result_that_is_not_json_is_an_internal_error(peer):
    @tool
    def ratio() -> float:
        return float("nan")

    peer.send(call("ratio", id=7))
    reply = peer.receive()

    assert (reply["id"], reply["error"]["code"]) == (7, -32603)


### Concurrency and cancellation
def test_slow_request_does_not_block_others(peer):
    release = threading.Event()

    @tool
    def wait() -> str:
        release.wait(5)
        return "waited"

    peer.send(call("wait", id="slow"), request("ping", id="fast"))
    assert peer.receive()["id"] == "fast"

    release.set()
    assert text(peer.receive()) == "waited"


@pytest.mark.parametrize("is_async", [True, False], ids=["async", "thread"])
def test_cancelled_request_is_never_answered(peer, is_async):
    started, release = threading.Event(), threading.Event()

    if is_async:

        @tool
        async def hang() -> str:
            started.set()
            await anyio.sleep(30)
            return "too late"
    else:

        @tool
        def hang() -> str:
            started.set()
            release.wait(5)
            return "too late"

    peer.send(call("hang", id=1))
    assert started.wait(5)
    peer.send(cancel(1), request("ping", id=2))
    assert peer.receive()["id"] == 2

    release.set()
    # the id is free again once its request is gone
    peer.send(request("ping", id=1))
    assert peer.receive() == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert peer.finish() == []


def test_cancel_right_behind_its_request(peer):
    @tool
    async def hang() -> str:
        await anyio.sleep(30)
        return "too late"

    peer.send(call("hang", id=1), cancel(1), request("ping", id=2))
    assert [r["id"] for r in peer.finish()] == [2]


def test_invalid_cancellations_are_ignored(peer):
    no_params = {"jsonrpc": "2.0", "method": "notifications/cancelled"}
    peer.send(
        cancel(99), cancel(None), cancel([1]), no_params, no_params | {"params": [1]}
    )
    peer.send(request("ping"))

    assert [r["id"] for r in peer.finish()] == [1]


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


@pytest.mark.slow
def test_cancelling_an_isolated_tool_kills_its_process(clean_registry):
    tool(isolate=True)(_sleep)
    entry = registry.get_tool("_sleep")

    async def main():
        with anyio.move_on_after(1) as scope:
            await runner.run(entry, {"seconds": 30})
        return scope.cancelled_caught

    start = time.monotonic()
    assert anyio.run(main)
    assert time.monotonic() - start < 10
    assert multiprocessing.active_children() == []


@pytest.mark.slow
def test_isolated_tool_still_times_out(clean_registry):
    tool(isolate=True)(_sleep)
    entry = registry.get_tool("_sleep")

    with pytest.raises(runner.ToolError, match="timed out after 0.5s"):
        anyio.run(runner.run, entry, {"seconds": 30}, 0.5)
    assert multiprocessing.active_children() == []


### Shutdown
def test_requests_in_progress_finish_after_eof(peer):
    @tool
    async def brief() -> str:
        await anyio.sleep(0.2)
        return "done"

    peer.send(call("brief"))
    assert [text(r) for r in peer.finish()] == ["done"]


def test_hanging_request_is_dropped_after_eof(peer):
    @tool
    async def hang() -> str:
        await anyio.sleep(30)
        return "too late"

    peer.send(call("hang"))
    assert peer.finish() == []


def test_closed_stdout_shuts_down(clean_registry):
    class Closed(io.RawIOBase):
        def write(self, data):
            raise BrokenPipeError

    server_in, client_out = os.pipe()  # never reaches end-of-file by itself
    with os.fdopen(server_in, "rb") as r, os.fdopen(client_out, "wb") as w:
        w.write(json.dumps(request("ping")).encode() + b"\n")
        w.flush()
        # the abandoned reader thread only ends with the pipe, so close it late
        threading.Timer(1, w.close).start()

        async def main():
            with anyio.fail_after(5):
                await stdio.serve(r, Closed())

        anyio.run(main)


### The real process
@pytest.mark.slow
def test_serve_script_end_to_end():
    with process("serve.py", "--stdio", "--allow", "shell") as (proc, peer):
        peer.send(request("initialize", {"protocolVersion": "2025-11-25"}))
        assert peer.receive()["result"]["serverInfo"]["name"] == "molu"

        peer.send(request("tools/list"))
        names = [t["name"] for t in peer.receive()["result"]["tools"]]
        assert names == ["shell"]

        peer.send(call("shell", command="echo MOLU"))
        assert text(peer.receive()) == "MOLU"

        assert peer.finish() == []
        assert proc.wait(timeout=5) == 0
        log = proc.stderr.read().decode("utf-8")
    assert "tools/call" in log
    assert "tool on:  shell (needs shell)" in log
    assert "tool off: writefile (needs write)" in log


@pytest.mark.slow
@pytest.mark.parametrize("transport", [["--stdio"], []], ids=["stdio", "http"])
def test_serve_script_refuses_an_unknown_permission(transport):
    with process("serve.py", *transport, "--allow", "shel") as (proc, peer):
        assert proc.wait(timeout=10) == 2
        assert peer.stdout.read() == b""
        assert "unknown permission: shel" in proc.stderr.read().decode("utf-8")


NOISY = """
import os, sys, subprocess
from molu import tool
from molu.transport import stdio

@tool
def noisy() -> str:
    print("from print")
    os.write(1, b"from descriptor 1\\n")
    code = "import sys; print('from child'); print('stdin', repr(sys.stdin.read()))"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=10)
    return repr(sys.stdin.read())

stdio.run()
"""


@pytest.mark.slow
def test_tools_cannot_touch_the_protocol_streams():
    """Neither the tool nor a process it starts can print into the replies or
    read the client's next message."""

    with process("-c", NOISY) as (proc, peer):
        peer.send(call("noisy", id=1))
        reply = peer.receive()
        assert (reply["id"], text(reply)) == (1, "''")

        peer.send(request("ping", id=2))
        assert [r["id"] for r in peer.finish()] == [2]

        assert proc.wait(timeout=5) == 0
        log = proc.stderr.read().decode("utf-8")
    for expected in ("from print", "from descriptor 1", "from child", "stdin ''"):
        assert expected in log


STUCK = """
import time
from molu import tool
from molu.transport import stdio

@tool
def stuck() -> str:
    time.sleep(60)
    return ""

stdio.run()
"""


@pytest.mark.slow
def test_exits_even_if_a_tool_is_stuck_in_a_thread():
    with process("-c", STUCK) as (proc, peer):
        peer.send(call("stuck", id=1), request("ping", id=2))
        assert peer.receive()["id"] == 2

        assert peer.finish() == []
        assert proc.wait(timeout=10) == 0

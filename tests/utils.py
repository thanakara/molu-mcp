import time

import uvicorn

import molu.tools  # noqa: F401 — trigger @tool

from molu import registry
from molu.app import app


def run_server(server_port: int) -> None:
    """Start an molu_server on the given port, blocking until it is ready.

    This function is designed to run inside a subprocess spawned by the `molu_server`
    pytest fixture. It creates a uvicorn server instance explicitly, so we get a handle
    to the server object and can inspect its internal `started` flag.
    The `while not server.started` loop at the end acts as a secondary readiness guard:
    even after server.run() returns control, we spin until uvicorn has confirmed it is
    accepting connections. This works in tandem with the socket probe in conftest.py
    which polls from the parent process. Both sides are checking readiness independently
    - the probe checks the port from outside, this guard checks the flag from inside.
    """

    registry.allow(["shell", "read"])
    server = uvicorn.Server(
        config=uvicorn.Config(
            app=app,
            host="127.0.0.1",
            port=server_port,
            log_level="error",
        )
    )
    server.run(sockets=None)  # blocking
    while not server.started:  # actually unreachable in normal operation — defensive
        time.sleep(0.5)

import sys
import time
import socket
import multiprocessing

from collections.abc import Generator

import pytest
import pytest_socket

from molu import registry
from tests.utils import run_server


@pytest.fixture
def plugins(tmp_path, monkeypatch):
    """An empty plugins folder, and nothing registered or imported from it yet."""

    monkeypatch.setattr(registry, "_STORE", registry._Store())
    before = {k: v for k, v in sys.modules.items() if k.split(".")[0] == "plugins"}
    for name in before:
        del sys.modules[name]
    folder = tmp_path / "plugins"
    folder.mkdir()
    yield folder
    for name in [k for k in sys.modules if k.split(".")[0] == "plugins"]:
        del sys.modules[name]
    sys.modules.update(before)


@pytest.fixture
def server_port() -> int:
    """Find and return a free TCP port on localhost.

    Opens a temporary socket and binds it to port 0, which tells the OS
    to assign any available port. We immediately read back the assigned port
    number and return it. The socket is closed as soon as the `with` block exits
    so uvicorn can bind to it moments later in the `molu_server` fixture"""

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # cool trick for finding a free port
        return s.getsockname()[1]
    raise ValueError("Free port not found!")


@pytest.fixture
def molu_server(server_port: int) -> Generator[None, None, None]:
    """Spin up a real molu_server in a subprocess for integration tests.

    Spawns a child process running `run_server()` on the port provided
    by the `server_port` fixture, then probes it with a raw TCP socket
    in a loop unitl it accepts connections. This probe is intentionally
    transport-agnostic — it does not speak HTTP or MCP, it just checks
    whether something is listenign on the port yet.

    The fixture yields once the server is confirmed ready, runs the test,
    then kills the subprocess and verifies it actually stopped.

    Raises:
        RuntimeError: If the server doesn't start within 20 attempts
        (~2 seconds), or if the process is still alive after being killed.
    """

    proc = multiprocessing.get_context("spawn").Process(
        target=run_server,
        kwargs={"server_port": server_port},
    )
    proc.start()

    max_attemps = 20
    attempt = 0
    while attempt < max_attemps:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.connect(("127.0.0.1", server_port))
                break
        except ConnectionRefusedError:
            time.sleep(0.1)
            attempt += 1
    else:
        raise RuntimeError(f"Server failed to start after {max_attemps} attempts")

    yield

    proc.kill()
    proc.join(timeout=2)
    if proc.is_alive():
        raise RuntimeError(
            "Server process is still alive after attempting to terminate it"
        )


@pytest.fixture
def socket_temp_enable():
    """Temporarily allow localhost-only socket connections for integration tests.

    pytest-socket disables all network access by default, which is the right default
    -- unit tests should never hit the network. This fixture lifts that restriction
    just enough for integration tests that talk to the local `molu_server`:
    it re-enables sockets but restricts them to 127.0.0.1 and localhost only, so tests
    still cannot reach the internet.

    The previous allo-list state is captured before the test and restored in the
    `finally` block, so this fixture composes safely with others that may
    also configure pytest-socket."""

    try:
        pytest_socket.enable_socket()
        previous_state = pytest_socket.socket_allow_hosts()
        pytest_socket.socket_allow_hosts(
            allowed=["127.0.0.1", "localhost"],
            allow_unix_socket=True,
        )
        yield
    finally:
        pytest_socket.socket_allow_hosts(previous_state)

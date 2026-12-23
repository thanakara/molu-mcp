"""Timeouts and cancellation: runner.run(), and the built-in tools that wait."""

import sys
import time
import threading

from http.server import HTTPServer, BaseHTTPRequestHandler

import anyio
import pytest

from molu import tool, runner, registry
from molu.tools.fetch import fetch
from molu.tools.shell import shell

# asyncio needs a loopback socket pair on Windows; nothing else is allowed
pytestmark = [pytest.mark.enable_socket, pytest.mark.allow_hosts(["127.0.0.1"])]

SHELL = registry._STORE.tools["shell"]  # as clients see it, see clean_registry


@pytest.fixture(autouse=True)
def clean_registry(monkeypatch):
    monkeypatch.setattr(registry, "_STORE", registry._Store())


def run(name, **kwargs):
    return anyio.run(runner.run, registry.get_tool(name), kwargs)


### Timeouts
def test_async_tool_is_stopped_at_its_timeout():
    outcome = []

    @tool(timeout=0.1)
    async def slow() -> str:
        try:
            await anyio.sleep(5)
        except anyio.get_cancelled_exc_class():
            outcome.append("stopped")
            raise
        return "too late"

    with pytest.raises(runner.ToolError, match=r"^tool `slow` timed out after 0.1s$"):
        run("slow")
    assert outcome == ["stopped"]


def test_regular_tool_times_out_without_waiting_for_it():
    release = threading.Event()

    @tool(timeout=0.1)
    def slow() -> str:
        release.wait(5)
        return "too late"

    async def main():
        try:
            with pytest.raises(runner.ToolError, match="timed out after 0.1s"):
                await runner.run(registry.get_tool("slow"), {})
            assert not release.is_set()
        finally:
            release.set()

    start = time.monotonic()
    anyio.run(main)
    assert time.monotonic() - start < 3


@pytest.mark.parametrize("timeout", [5, None])
def test_tool_within_its_timeout(timeout):
    @tool(timeout=timeout)
    async def quick() -> str:
        await anyio.sleep(0.01)
        return "done"

    assert run("quick") == "done"


def test_a_tools_own_timeout_error_is_reported_as_such():
    @tool
    def inner() -> str:
        raise TimeoutError("the database is slow")

    with pytest.raises(runner.ToolError, match="TimeoutError: the database is slow"):
        run("inner")


### shell
def python(code):
    return f'"{sys.executable}" -c "{code}"'


def shell_tool(**options):
    tool(**options)(shell)


def test_shell_output_and_errors():
    shell_tool()
    code = "import sys; print('a'); print('b'); print('oops', file=sys.stderr)"

    assert run("shell", command=python(code)) == "a\nb"
    with pytest.raises(runner.ToolError, match=r"exited with code 3\noops"):
        run("shell", command=python(code + "; sys.exit(3)"))


def test_shell_says_which_shell_it_is():
    shell_tool()
    if sys.platform == "win32":
        name, ask = "cmd.exe", "echo %CMDCMDLINE%"
    else:
        name, ask = "/bin/sh", "echo $0"
    assert name in run("shell", command=ask).lower()
    assert f"Run a command in {name}" in SHELL.to_mcp_dict()["description"]


def test_shell_reads_no_input():
    shell_tool()
    code = "import sys; print(repr(sys.stdin.read()))"
    assert run("shell", command=python(code)) == "''"


@pytest.mark.slow
@pytest.mark.parametrize("how", ["timeout", "cancel"])
def test_shell_stops_everything_it_started(tmp_path, how):
    """The command itself is a child of the shell; it starts one more."""

    shell_tool(timeout=1.0 if how == "timeout" else None)
    script = tmp_path / "tree.py"
    script.write_text(
        "import sys, time, subprocess, pathlib\n"
        "here = pathlib.Path(__file__).parent\n"
        "if len(sys.argv) == 1:\n"
        "    subprocess.Popen([sys.executable, __file__, 'child'])\n"
        "name = sys.argv[-1] if len(sys.argv) > 1 else 'parent'\n"
        "(here / f'{name}.started').touch()\n"
        "time.sleep(2)\n"
        "(here / f'{name}.finished').touch()\n"
    )
    command = f'"{sys.executable}" "{script}"'

    async def main():
        entry = registry.get_tool("shell")
        if how == "timeout":
            with pytest.raises(runner.ToolError, match="timed out after 1s"):
                await runner.run(entry, {"command": command})
        else:
            with anyio.move_on_after(1) as scope:
                await runner.run(entry, {"command": command})
            assert scope.cancelled_caught

    anyio.run(main)
    time.sleep(2)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "child.started",
        "parent.started",
        "tree.py",
    ]


### fetch
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/ok" else 404)
        self.end_headers()
        self.wfile.write(b"hello")

    def log_message(self, *args):
        pass


def test_fetch():
    tool(fetch)
    with HTTPServer(("127.0.0.1", 0), Handler) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_port}"

        assert run("fetch", url=f"{url}/ok") == "hello"
        with pytest.raises(runner.ToolError, match="404"):
            run("fetch", url=f"{url}/missing")
        httpd.shutdown()

"""stdio transport: the client starts molu as a child process and exchanges
newline-delimited JSON-RPC messages with it over stdin and stdout.

Requests run concurrently, so replies may come back out of order; the client
matches them by id. `notifications/cancelled` stops a request in progress, and
end-of-file on stdin shuts the server down."""

import io
import os
import sys
import json
import logging
import threading

from typing import Any, Final, BinaryIO
from pathlib import Path
from collections.abc import Iterable

import anyio
import anyio.to_thread

from anyio.abc import TaskGroup

from molu import loader, server, registry

logger = logging.getLogger(__name__)

# Clients commonly kill a server that is still running 2 seconds after they
# close its stdin, so both steps together must stay below that.
SHUTDOWN_GRACE: Final = 1.0  # for requests in progress to finish
EXIT_GRACE: Final = 0.5  # for the interpreter to exit


def _encode(reply: server.Reply) -> bytes:
    """One message on one line. `json.dumps` escapes newlines in strings."""

    try:
        text = json.dumps(reply.body, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as e:
        logger.exception("reply is not valid JSON")
        error = server.McpError(server.INTERNAL_ERROR, f"Invalid result: {e}")
        text = json.dumps(server.error_reply(reply.body["id"], error).body)
    return text.encode() + b"\n"


class _Connection:
    def __init__(self, stdout: BinaryIO, tasks: TaskGroup) -> None:
        self._stdout = stdout
        self._tasks = tasks
        self._in_progress: dict[str | int, anyio.CancelScope] = {}
        # its own limiter: one write at a time, even if tools use up all threads
        self._writer = anyio.CapacityLimiter(1)

    async def receive(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            logger.warning("stdio parse error")
            await self._send(server.parse_error())
            return

        method = message.get("method") if isinstance(message, dict) else None
        logger.info("stdio ← %s", method)
        if method == "notifications/cancelled":
            self._cancel(message)
            return

        # Track the request before its task starts, so a cancellation on the
        # very next line finds it.
        id = message.get("id") if isinstance(message, dict) else None
        scope = anyio.CancelScope()
        if isinstance(id, str | int):
            self._in_progress[id] = scope
        self._tasks.start_soon(self._answer, message, id, scope)

    def _cancel(self, message: dict[str, Any]) -> None:
        """Unknown, finished and malformed ids are ignored, as the spec asks."""

        params = message.get("params")
        id = params.get("requestId") if isinstance(params, dict) else None
        if isinstance(id, str | int) and id in self._in_progress:
            logger.info("stdio cancelled %r", id)
            self._in_progress[id].cancel()

    async def _answer(self, message: Any, id: Any, scope: anyio.CancelScope) -> None:
        try:
            with scope:
                reply = await server.dispatch(message)
                # The cancellation may not have been raised yet at this point,
                # but a cancelled request must never be answered.
                if reply is not None and not scope.cancel_called:
                    await self._send(reply)
        finally:
            if isinstance(id, str | int) and self._in_progress.get(id) is scope:
                del self._in_progress[id]

    async def _send(self, reply: server.Reply) -> None:
        line = _encode(reply)
        try:
            await anyio.to_thread.run_sync(self._write, line, limiter=self._writer)
        except OSError:
            logger.warning("stdout is closed, shutting down")
            self._tasks.cancel_scope.cancel()

    def _write(self, line: bytes) -> None:
        self._stdout.write(line)
        self._stdout.flush()


async def serve(stdin: BinaryIO, stdout: BinaryIO) -> None:
    """Serve one client until `stdin` reaches end-of-file."""

    reader = anyio.CapacityLimiter(1)
    async with anyio.create_task_group() as tasks:
        connection = _Connection(stdout, tasks)
        while line := await anyio.to_thread.run_sync(
            stdin.readline, abandon_on_cancel=True, limiter=reader
        ):
            if line.strip():
                await connection.receive(line)

        logger.info("stdin closed, shutting down")
        tasks.cancel_scope.deadline = anyio.current_time() + SHUTDOWN_GRACE


def _claim_stdio() -> tuple[BinaryIO, BinaryIO]:
    """Take stdin and stdout for the protocol and keep everything else off them.

    The streams move to private file descriptors, then 0 is pointed at the null
    device and 1 at stderr. Doing this to the descriptors, not just `sys.stdout`,
    also covers the processes tools start: those inherit 0 and 1, and could
    otherwise read the client's messages or print into the replies."""

    stdin = os.fdopen(os.dup(0), "rb")
    stdout = os.fdopen(os.dup(1), "wb")

    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, 0)
    os.close(devnull)
    os.dup2(2, 1)

    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stdout = sys.stderr
    return stdin, stdout


def run(plugins: Path = loader.PLUGINS, allow: Iterable[str] = ()) -> None:
    """Serve on this process's stdin and stdout, with the plugins in that folder and
    the tools that `allow` turns on. Returns when the client is done."""

    stdin, stdout = _claim_stdio()

    loader.load(plugins)  # after claiming stdout: plugins may print while they load
    registry.allow(allow)

    try:
        anyio.run(serve, stdin, stdout)
    except KeyboardInterrupt:
        pass
    finally:
        # A tool stuck in a thread can't be stopped and would keep the
        # interpreter from exiting.
        force_exit = threading.Timer(EXIT_GRACE, os._exit, args=(0,))
        force_exit.daemon = True
        force_exit.start()

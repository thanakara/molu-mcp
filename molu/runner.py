"""Execute user functions without blocking the server.

`async def` functions are awaited; regular functions run in a worker thread.
Tools registered with `isolate=True` run in a fresh subprocess with a timeout."""

from __future__ import annotations

import sys
import inspect
import functools
import multiprocessing

from typing import Any
from collections.abc import Mapping, Callable

import anyio.to_thread

from molu.registry import ToolEntry

type WorkerPayload = dict[str, Any]

# Always spawn a fresh interpreter: forking a server process that runs threads
# is unsafe, and "spawn" behaves the same on Linux, macOS and Windows.
_MP = multiprocessing.get_context("spawn")


class ToolError(Exception):
    """A tool failed. The message is reported to the model as a tool error."""


def describe_error(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def check_arguments(fn: Callable[..., Any], kwargs: Mapping[str, Any]) -> None:
    """Raise TypeError if `kwargs` do not fit the signature of `fn`."""

    inspect.signature(fn).bind(**kwargs)


async def call(fn: Callable[..., Any], kwargs: Mapping[str, Any]) -> Any:
    """Await `fn(**kwargs)` if it is async, otherwise run it in a worker thread."""

    if inspect.iscoroutinefunction(fn):
        return await fn(**kwargs)
    return await anyio.to_thread.run_sync(functools.partial(fn, **kwargs))


def _worker(
    fn: Callable[..., Any],
    kwargs: Mapping[str, Any],
    result_queue: multiprocessing.Queue[WorkerPayload],
) -> None:
    """Runs inside the subprocess. Puts result or error into the queue"""

    # stdout may be the stdio transport's channel: keep stray prints off it
    sys.stdout = sys.stderr
    try:
        result = fn(**kwargs)
        result_queue.put({"ok": True, "result": result})
    except Exception as e:
        result_queue.put({"ok": False, "error": describe_error(e)})


def _run_in_subprocess(
    entry: ToolEntry,
    kwargs: Mapping[str, Any],
    timeout: float,
) -> Any:
    """Spawns an isolated subprocess to run the tool.

    Used only when entry.isolate is True. Protects the main server
    from hangs, crashes, or resource exhaustion in the tool function"""

    result_queue: multiprocessing.Queue[WorkerPayload] = _MP.Queue()
    proc = _MP.Process(
        target=_worker,
        args=(entry.fn, kwargs, result_queue),
    )

    proc.start()

    try:
        payload = result_queue.get(timeout=timeout)
    except Exception:
        proc.terminate()
        proc.join()
        raise ToolError(f"tool `{entry.name}` timed out after {timeout}s") from None

    proc.join(timeout=5)

    if not payload["ok"]:
        raise ToolError(payload["error"])
    return payload["result"]


async def run(entry: ToolEntry, kwargs: Mapping[str, Any], timeout: float = 30) -> Any:
    """Execute a tool and return its raw value. Raises ToolError on failure.

    isolate=True  → fresh subprocess with a timeout (waited on in a thread)
    isolate=False → awaited, or run in a worker thread if not async
    """

    try:
        check_arguments(entry.fn, kwargs)
    except TypeError as e:
        raise ToolError(f"invalid arguments: {e}") from None

    if entry.isolate:
        return await anyio.to_thread.run_sync(
            _run_in_subprocess, entry, kwargs, timeout
        )
    try:
        return await call(entry.fn, kwargs)
    except Exception as e:
        raise ToolError(describe_error(e)) from e

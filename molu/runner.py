from __future__ import annotations

import inspect
import multiprocessing

from typing import Any
from collections.abc import Mapping, Callable

from molu.registry import ToolEntry

type WorkerPayload = dict[str, Any]

# Always spawn a fresh interpreter: forking a server process that runs threads
# is unsafe, and "spawn" behaves the same on Linux, macOS and Windows.
_MP = multiprocessing.get_context("spawn")


class ToolError(Exception):
    """A tool failed. The message is reported to the model as a tool error."""


def _describe_error(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def _worker(
    fn: Callable[..., Any],
    kwargs: Mapping[str, Any],
    result_queue: multiprocessing.Queue[WorkerPayload],
) -> None:
    """Runs inside the subprocess. Puts result or error into the queue"""

    try:
        result = fn(**kwargs)
        result_queue.put({"ok": True, "result": result})
    except Exception as e:
        result_queue.put({"ok": False, "error": _describe_error(e)})


def _run_in_subprocess(
    entry: ToolEntry,
    kwargs: Mapping[str, Any],
    timeout: int,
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


def _run_direct(entry: ToolEntry, kwargs: Mapping[str, Any]) -> Any:
    """Calls the tool function directly in the main process.

    Used when entry.isolate is False. No subprocess overhead —
    suitable for trusted, well-behaved tools."""

    try:
        return entry.fn(**kwargs)
    except Exception as e:
        raise ToolError(_describe_error(e)) from e


def run(entry: ToolEntry, kwargs: Mapping[str, Any], timeout: int = 30) -> Any:
    """Execute a tool and return its raw value. Raises ToolError on failure.

    isolate=True  → isolated subprocess with timeout
    isolate=False → direct call in the main process
    """

    try:
        inspect.signature(entry.fn).bind(**kwargs)
    except TypeError as e:
        raise ToolError(f"invalid arguments: {e}") from None

    if entry.isolate:
        return _run_in_subprocess(entry, kwargs, timeout)
    return _run_direct(entry, kwargs)

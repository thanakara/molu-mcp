from __future__ import annotations

import multiprocessing

from typing import Any
from collections.abc import Mapping

from molu.registry import ToolFn, ToolEntry

type WorkerPayload = dict[str, Any]


def _worker(
    fn: ToolFn,
    kwargs: Mapping[str, Any],
    result_queue: multiprocessing.Queue[WorkerPayload],
) -> None:
    """Runs inside the subprocess. Puts result or error into the queue"""

    try:
        result = fn(**kwargs)
        result_queue.put({"ok": True, "result": result})
    except Exception as e:
        result_queue.put({"ok": False, "error": str(e)})


def _run_in_subprocess(
    entry: ToolEntry,
    kwargs: Mapping[str, Any],
    timeout: int,
) -> str:
    """Spawns an isolated subprocess to run the tool.

    Used only when entry.isolate is True. Protects the main server
    from hangs, crashes, or resource exhaustion in the tool function"""

    result_queue: multiprocessing.Queue[WorkerPayload] = multiprocessing.Queue()
    proc = multiprocessing.Process(
        target=_worker,
        args=(entry.fn, kwargs, result_queue),
    )

    proc.start()

    try:
        payload = result_queue.get(timeout=timeout)
    except Exception:
        proc.terminate()
        proc.join()
        return f"Error: tool `{entry.name}` timed out after {timeout}s"

    proc.join(timeout=5)

    if not payload["ok"]:
        return f"Error: {payload['error']}"
    return str(payload["result"])


def _run_direct(entry: ToolEntry, kwargs: Mapping[str, Any]) -> str:
    """Calls the tool function directly in the main process.

    Used when entry.isolate is False. No subprocess overhead —
    suitable for trusted, well-behaved tools."""

    try:
        return entry.fn(**kwargs)
    except Exception as e:
        return f"Error: {str(e)}"


def run(entry: ToolEntry, kwargs: Mapping[str, Any], timeout: int = 30) -> str:
    """Dispatch tool execution based on the entry's isolate flag.

    isolate=True  → isolated subprocess with timeout
    isolate=False → direct call in the main process
    """
    if entry.isolate:
        return _run_in_subprocess(entry, kwargs, timeout)
    return _run_direct(entry, kwargs)
